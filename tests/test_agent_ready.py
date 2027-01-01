"""Agent-Ready Standard v1.0 regression tests for Townlight Planning."""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any
from urllib import robotparser

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from source_fixtures import bundle
from townlight_core import __version__ as CORE_VERSION
from townlight_core.agent_ready import load_policy_from_env

from townlight_planning import __version__
from townlight_planning.agent_ready import (
    _DENIED_PREFIXES,
    ENV_PREFIX,
    PUBLIC_ROUTES,
    mount_planning_agent_ready,
    require_agent_operator,
    resolve_agent_access_path,
)
from townlight_planning.main import app
from townlight_planning.migrations import source_engine, upgrade
from townlight_planning.source_bundle import PlanBundle
from townlight_planning.source_schema import events, revisions
from townlight_planning.source_store import PlanSourceRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
STAFF_HEADERS = {
    "X-Townlight-Planning-Staff-Key": "test-only-key",
    "X-Townlight-Planning-Role": "staff",
}
PUBLIC_POST_ROUTES = {
    "/api/v1/townlight_planning/policies/lookup": {"topic": "housing"},
    "/api/v1/townlight_planning/questions/answer": {"question": "housing"},
    "/api/v1/townlight_planning/plans/synthesis": {"topic": "housing"},
    "/api/v1/townlight_planning/context/townlight_meetings": {
        "agenda_item": "Housing item",
        "topic": "housing",
    },
    "/api/v1/townlight_planning/context/zoning": {"topic": "housing"},
    "/api/v1/townlight_planning/consistency/check": {
        "proposal": "housing",
        "policy_id": "H-1",
    },
    "/api/v1/townlight_planning/integrations/mock": {
        "provider": "townlight_zoning_policy_context",
        "payload": {"zone_code": "R-2"},
    },
    "/api/v1/townlight_planning/policies/search": {"query": "housing"},
}
PUBLIC_GET_ROUTES = (
    "/health",
    "/",
    "/townlight_planning",
    "/api/v1/townlight_planning/public/plan-explore",
    "/api/v1/townlight_planning/public/policy/{revision_id}/{policy_id}",
    "/api/v1/townlight_planning/plans/navigator",
    "/api/v1/townlight_planning/policy-sources/{revision_id}/documents/{document_id}",
)
EXCLUDED_ROUTES = (
    ("POST", "/api/v1/townlight_planning/policies/ingest", {}),
    ("POST", "/api/v1/townlight_planning/staff-analysis/draft", {}),
    ("GET", "/api/v1/townlight_planning/staff-analysis/example", None),
    ("POST", "/api/v1/townlight_planning/export", {}),
    ("POST", "/api/v1/townlight_planning/analyses", {}),
    ("POST", "/api/v1/townlight_planning/analyses/example/revisions", {}),
    ("GET", "/api/v1/townlight_planning/analyses/example", None),
    ("GET", "/api/v1/townlight_planning/analyses/example/history", None),
    ("POST", "/api/v1/townlight_planning/analyses/example/snapshots", {}),
    ("GET", "/api/v1/townlight_planning/snapshots/example", None),
    ("GET", "/api/v1/townlight_planning/snapshots/example/export", None),
    ("POST", "/api/v1/townlight_planning/snapshots/example/access-advice", {}),
    ("POST", "/api/v1/townlight_planning/connections/search", {}),
    ("POST", "/api/v1/townlight_planning/source-imports", {}),
    ("GET", "/api/v1/townlight_planning/source-plans/example/history", None),
    ("GET", "/api/v1/townlight_planning/source-revisions/example", None),
    ("GET", "/api/v1/townlight_planning/source-revisions/example/documents/plan", None),
    ("POST", "/api/v1/townlight_planning/initiatives", {}),
    ("POST", "/api/v1/townlight_planning/initiatives/example/revisions", {}),
    ("POST", "/api/v1/townlight_planning/amendments", {}),
    ("POST", "/api/v1/townlight_planning/amendments/example/revisions", {}),
    ("GET", "/api/v1/townlight_planning/municipal-work/example/history", None),
    ("GET", "/api/v1/townlight_planning/progress/targets", None),
    ("GET", "/api/v1/townlight_planning/amendments/history", None),
)

ANALYSIS_PAYLOAD = {
    "project_name": "Fictional source-backed review",
    "proposal": "Fictional housing proposal",
    "selected_policies": [],
    "audience": "public",
    "review_state": "reviewed",
    "reviewer_label": "Recorded staff reviewer",
    "reviewed_on": date.today().isoformat(),
    "review_notes": "Sources and applicability reviewed by staff.",
    "analysis_text": "Staff-edited policy analysis with conditional applicability.",
    "public_summary": "Staff-selected public explanation with cited policy context.",
}
INITIATIVE_PAYLOAD = {
    "title": "Housing implementation",
    "policy": {},
    "responsible_staff": "Fixture Planner",
    "target": "100",
    "unit": "homes",
    "due_on": "2027-12-31",
    "note": "Initial baseline",
}


@pytest.fixture(autouse=True)
def _configured_operator_auth(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("TOWNLIGHT_PLANNING_STAFF_API_KEY", "test-only-key")
    monkeypatch.delenv("TOWNLIGHT_PLANNING_POLICY_DB_URL", raising=False)
    monkeypatch.delenv("TOWNLIGHT_PLANNING_DEMO_MODE", raising=False)
    yield


@pytest.fixture(autouse=True)
def _reset_agent_policy() -> Any:
    store = app.state.agent_access_store
    store.update_policy(
        public_agents_enabled=True,
        ai_training_allowed=False,
        delegated_agents_enabled=False,
        rate_limit_per_minute=60,
    )
    yield
    store.update_policy(
        public_agents_enabled=True,
        ai_training_allowed=False,
        delegated_agents_enabled=False,
        rate_limit_per_minute=60,
    )


def _client(ip: str = "198.51.100.20") -> TestClient:
    return TestClient(app, client=(ip, 50000))


def _operator_client() -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000))


def _seed_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, dict[str, str]]:
    db_path = tmp_path / "townlight-planning-agent-ready.db"
    url = f"sqlite:///{db_path.as_posix()}"
    engine = source_engine(url)
    upgrade(engine)
    sources = PlanSourceRepository(engine)
    imported = sources.import_bundle(PlanBundle.model_validate(bundle()), actor_id="fixture-importer")
    engine.dispose()
    monkeypatch.setenv("TOWNLIGHT_PLANNING_POLICY_DB_URL", url)
    monkeypatch.delenv("TOWNLIGHT_PLANNING_DEMO_MODE", raising=False)
    monkeypatch.setenv("TOWNLIGHT_PLANNING_STAFF_API_KEY", "test-only-key")
    ref = {
        "plan_id": "redstone-comprehensive",
        "revision_id": imported["revision_id"],
        "policy_id": "H-1",
    }
    return url, ref


def _count_rows(url: str, table: Any) -> int:
    engine = source_engine(url)
    try:
        with engine.begin() as connection:
            return int(
                connection.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
            )
    finally:
        engine.dispose()


def test_discovery_endpoints_and_public_openapi() -> None:
    client = _client("198.51.100.21")
    health = client.get("/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "townlight_planning"
    assert payload["version"] == __version__
    assert payload["townlight_core_version"] == CORE_VERSION

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    robots_text = robots.text
    assert "# ForkCommons Agent-Ready Standard v1.0" in robots_text
    assert "Content-Signal: search=yes, ai-input=yes, ai-train=no" in robots_text
    assert robots_text.index("Allow:") < robots_text.index("Disallow:")
    for route in PUBLIC_POST_ROUTES:
        assert f"Allow: {route}" in robots_text, route

    parser = robotparser.RobotFileParser()
    parser.parse(robots_text.splitlines())
    assert parser.can_fetch("*", "/health")
    assert parser.can_fetch("*", "/llms.txt")
    assert parser.can_fetch("*", "/townlight_planning")
    assert parser.can_fetch("*", "/api/v1/public/openapi.json")
    assert parser.can_fetch("*", "/api/v1/townlight_planning/public/plan-explore")
    assert parser.can_fetch("*", "/api/v1/townlight_planning/public/policy/rev-1/H-1")
    assert parser.can_fetch("*", "/api/v1/townlight_planning/policy-sources/rev-1/documents/plan")
    assert parser.can_fetch("*", "/api/v1/townlight_planning/plans/navigator")
    for route in PUBLIC_POST_ROUTES:
        assert parser.can_fetch("*", route), route
    for denied in (
        "/api/v1/townlight_planning/policies/ingest",
        "/api/v1/townlight_planning/staff-analysis/draft",
        "/api/v1/townlight_planning/staff-analysis/example",
        "/api/v1/townlight_planning/export",
        "/api/v1/townlight_planning/analyses",
        "/api/v1/townlight_planning/snapshots/example",
        "/api/v1/townlight_planning/connections/search",
        "/api/v1/townlight_planning/source-imports",
        "/api/v1/townlight_planning/source-plans/example/history",
        "/api/v1/townlight_planning/source-revisions/example",
        "/api/v1/townlight_planning/initiatives",
        "/api/v1/townlight_planning/amendments",
        "/api/v1/townlight_planning/municipal-work/example/history",
        "/api/v1/townlight_planning/progress/targets",
        "/api/v1/agent/mcp",
        "/openapi.json",
        "/docs",
        "/redoc",
    ):
        assert not parser.can_fetch("*", denied), denied

    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert "Townlight Planning" in llms.text
    assert __version__ in llms.text
    for route in PUBLIC_ROUTES:
        assert route in llms.text
    for route in PUBLIC_POST_ROUTES:
        assert f"- POST `{route}`\n" in llms.text, route
        assert f"- `{route}`\n" not in llms.text, route
    assert "operator controls are API-only on unreleased `main`, dedicated UI/CLI pending" in llms.text
    assert "Policy changes, source imports, staff analyses, snapshot exports, and token administration" in llms.text
    assert "Municipal publication windows" not in llms.text
    assert "host module supplies operator UI controls" not in llms.text
    assert "## Operator Control Surface Status" in llms.text
    assert "Turning public agent access off also returns 403" in llms.text
    assert "Staff-only planning routes" in llms.text
    assert "API docs (`/openapi.json`, `/docs`, `/redoc`, `/docs/oauth2-redirect`) are blocked for agent Bearer tokens." in llms.text
    assert "TOWNLIGHT_PLANNING_STAFF_API_KEY" in llms.text
    for denied in (
        "/api/v1/townlight_planning/staff-analysis",
        "/api/v1/townlight_planning/analyses",
        "/api/v1/townlight_planning/snapshots",
        "/api/v1/townlight_planning/source-imports",
    ):
        assert f"- `{denied}`\n" not in llms.text, denied

    public_openapi = client.get("/api/v1/public/openapi.json")
    assert public_openapi.status_code == 200
    schema = public_openapi.json()
    assert set(schema["paths"]) == set(PUBLIC_GET_ROUTES)
    assert "securitySchemes" not in schema.get("components", {})
    for item in schema["paths"].values():
        for operation in item.values():
            assert "security" not in operation
    for route in PUBLIC_GET_ROUTES:
        assert route in schema["paths"], route
    for denied in (
        "/api/v1/townlight_planning/policies/ingest",
        "/api/v1/townlight_planning/staff-analysis",
        "/api/v1/townlight_planning/export",
        "/api/v1/townlight_planning/analyses",
        "/api/v1/townlight_planning/snapshots",
        "/api/v1/townlight_planning/connections",
        "/api/v1/townlight_planning/source-imports",
        "/api/v1/townlight_planning/source-plans",
        "/api/v1/townlight_planning/source-revisions",
        "/api/v1/townlight_planning/initiatives",
        "/api/v1/townlight_planning/amendments",
        "/api/v1/townlight_planning/municipal-work",
        "/api/v1/townlight_planning/progress",
    ):
        assert denied in _DENIED_PREFIXES, denied
    for private_path in (
        "/api/v1/townlight_planning/policies/ingest",
        "/api/v1/townlight_planning/staff-analysis/draft",
        "/api/v1/townlight_planning/staff-analysis/{analysis_id}",
        "/api/v1/townlight_planning/export",
        "/api/v1/townlight_planning/analyses",
        "/api/v1/townlight_planning/analyses/{analysis_id}",
        "/api/v1/townlight_planning/analyses/{analysis_id}/history",
        "/api/v1/townlight_planning/analyses/{analysis_id}/snapshots",
        "/api/v1/townlight_planning/snapshots/{snapshot_id}",
        "/api/v1/townlight_planning/snapshots/{snapshot_id}/export",
        "/api/v1/townlight_planning/snapshots/{snapshot_id}/access-advice",
        "/api/v1/townlight_planning/connections/search",
        "/api/v1/townlight_planning/source-imports",
        "/api/v1/townlight_planning/source-plans/{plan_id}/history",
        "/api/v1/townlight_planning/source-revisions/{revision_id}",
        "/api/v1/townlight_planning/source-revisions/{revision_id}/documents/{document_id}",
        "/api/v1/townlight_planning/initiatives",
        "/api/v1/townlight_planning/initiatives/{item_id}/revisions",
        "/api/v1/townlight_planning/amendments",
        "/api/v1/townlight_planning/amendments/{item_id}/revisions",
        "/api/v1/townlight_planning/amendments/history",
        "/api/v1/townlight_planning/municipal-work/{item_id}/history",
        "/api/v1/townlight_planning/progress/targets",
        "/api/v1/agent/policy",
        "/api/v1/agent/tokens",
        "/api/v1/agent/audit",
        "/api/v1/agent/mcp",
    ):
        assert private_path not in schema["paths"], private_path
    for post_only_public in PUBLIC_POST_ROUTES:
        assert post_only_public not in schema["paths"], post_only_public

    full_paths = app.openapi()["paths"]
    for route in PUBLIC_ROUTES:
        assert route in full_paths, f"runtime app missing public route {route}"

    static_llms = (REPO_ROOT / "docs" / "llms.txt").read_text(encoding="utf-8")
    assert llms.text.splitlines() == static_llms.splitlines()
    static_api = (REPO_ROOT / "docs" / "AGENT-API.md").read_text(encoding="utf-8")
    for route in PUBLIC_ROUTES:
        assert route in static_llms
        assert route in static_api
    for route in PUBLIC_POST_ROUTES:
        assert f"- POST `{route}`\n" in static_llms, route
        assert f"- `{route}`\n" not in static_llms, route
    assert "Municipal publication windows" not in static_llms
    assert "Policy changes, source imports, staff analyses, snapshot exports, and token administration" in static_llms
    assert "## Operator Control Surface Status" in static_llms
    assert "townlight_core_version" in static_api
    assert "1.3.0.dev7" in static_api
    assert "TOWNLIGHT_PLANNING_STAFF_API_KEY" in static_api
    assert "townlight-planning.json" in static_api

    manifest = json.loads((REPO_ROOT / "install-manifest.json").read_text(encoding="utf-8"))
    assert manifest["product"] == "Townlight Planning"
    assert manifest["version"] == "1.13.0.3"
    assert manifest["agent_readiness_level"] == 1
    assert manifest["unreleased_main_level"] == 3
    assert manifest["public_endpoints"]["api_base"] == "/api/v1/townlight_planning"
    windows = manifest["platforms"][0]
    assert "townlight-windows-v1.13.0.3" in windows["download_url"]
    assert "townlight-windows-v1.13.0.3" in windows["checksums_url"]
    assert "-PassThru" in windows["headless_bootstrap"]
    assert "exit $p.ExitCode" in windows["headless_bootstrap"]
    assert any(
        "API docs (/openapi.json, /docs, /redoc, /docs/oauth2-redirect)" in gate
        for gate in manifest["human_only_gates"]
    )


def test_public_agents_off_switch_and_staff_routes_still_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, ref = _seed_database(tmp_path, monkeypatch)
    public_client = _client("198.51.100.22")
    operator_client = _operator_client()
    assert public_client.get("/").status_code == 200
    assert public_client.get("/townlight_planning").status_code == 200
    assert public_client.get("/health").status_code == 200
    assert public_client.get("/robots.txt").status_code == 200
    assert public_client.get("/api/v1/townlight_planning/public/plan-explore").status_code == 200

    analysis = operator_client.post(
        "/api/v1/townlight_planning/analyses",
        headers=STAFF_HEADERS,
        json={**ANALYSIS_PAYLOAD, "selected_policies": [ref]},
    )
    assert analysis.status_code == 200, analysis.text
    saved = analysis.json()
    snapshot = operator_client.post(
        f"/api/v1/townlight_planning/analyses/{saved['analysis_id']}/snapshots",
        headers=STAFF_HEADERS,
        json={"expected_revision": saved["revision_id"], "visibility": "public"},
    )
    assert snapshot.status_code == 200, snapshot.text
    snapshot_id = snapshot.json()["version"]

    policy = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert policy.status_code == 200, policy.text
    assert policy.json()["public_agents_enabled"] is False

    robots = public_client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Content-Signal: search=no, ai-input=no, ai-train=no" in robots.text
    assert "Disallow: /" in robots.text

    for path in (
        "/llms.txt",
        "/api/v1/public/openapi.json",
        "/",
        "/townlight_planning",
        "/api/v1/townlight_planning/public/plan-explore",
        f"/api/v1/townlight_planning/public/policy/{ref['revision_id']}/H-1",
        "/api/v1/townlight_planning/plans/navigator",
        f"/api/v1/townlight_planning/policy-sources/{ref['revision_id']}/documents/plan",
    ):
        response = public_client.get(path)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"

    for path, payload in PUBLIC_POST_ROUTES.items():
        response = public_client.post(path, json=payload)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"

    assert public_client.get("/health").status_code == 200
    assert public_client.get("/robots.txt").status_code == 200

    # Staff-only planning routes keep working when public agents are off.
    ingest = operator_client.post(
        "/api/v1/townlight_planning/policies/ingest",
        headers=STAFF_HEADERS,
        json={
            "topic_key": "housing",
            "policy_id": "H-1",
            "plan_type": "comprehensive",
            "title": "Housing",
            "citation": "Fictional Plan, H-1",
            "excerpt": "Excerpt",
            "relevance": "Relevance",
            "source_document": "plan.txt",
        },
    )
    assert ingest.status_code == 409, ingest.text
    draft = operator_client.post(
        "/api/v1/townlight_planning/staff-analysis/draft",
        headers=STAFF_HEADERS,
        json={
            "project_name": "Fictional review",
            "proposal": "Fictional proposal",
            "policy_id": "H-1",
        },
    )
    assert draft.status_code == 200, draft.text
    exported = operator_client.post(
        "/api/v1/townlight_planning/export",
        headers=STAFF_HEADERS,
        json={
            "title": "Fictional export",
            "policy_id": "H-1",
            "snapshot_id": snapshot_id,
        },
    )
    assert exported.status_code == 200, exported.text


def test_public_rate_limit_and_health_exemption() -> None:
    operator_client = _operator_client()
    policy = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"rate_limit_per_minute": 1},
    )
    assert policy.status_code == 200

    client = _client("198.51.100.23")
    first = client.get("/townlight_planning")
    assert first.status_code == 200
    second = client.get("/townlight_planning")
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1
    assert second.json()["error"]["code"] == "public_rate_limited"
    assert client.get("/health").status_code == 200
    assert client.get("/robots.txt").status_code == 200

    for path in (
        "/llms.txt",
        "/api/v1/public/openapi.json",
        "/",
        "/api/v1/townlight_planning/public/plan-explore",
        "/api/v1/townlight_planning/plans/navigator",
    ):
        limited = client.get(path)
        assert limited.status_code == 429, path
        assert int(limited.headers["retry-after"]) >= 1
        assert limited.json()["error"]["code"] == "public_rate_limited"
    for path, payload in PUBLIC_POST_ROUTES.items():
        limited_post = client.post(path, json=payload)
        assert limited_post.status_code == 429, path
        assert int(limited_post.headers["retry-after"]) >= 1
        assert limited_post.json()["error"]["code"] == "public_rate_limited"

    # Excluded staff routes are not subject to the public bucket.
    ingest = client.post(
        "/api/v1/townlight_planning/policies/ingest",
        headers=STAFF_HEADERS,
        json={
            "topic_key": "housing",
            "policy_id": "H-1",
            "plan_type": "comprehensive",
            "title": "Housing",
            "citation": "Fictional Plan, H-1",
            "excerpt": "Excerpt",
            "relevance": "Relevance",
            "source_document": "plan.txt",
        },
    )
    assert ingest.status_code == 409

    other = _client("198.51.100.29")
    assert other.get("/").status_code == 200
    other_limited = other.get("/")
    assert other_limited.status_code == 429
    assert other_limited.json()["error"]["code"] == "public_rate_limited"


def test_delegated_mcp_lifecycle_audit_and_revocation() -> None:
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "planning-test-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    token = minted.json()["bearer_token"]
    token_id = minted.json()["token"]["id"]
    agent_headers = {"Authorization": f"Bearer {token}"}
    agent_client = _client("198.51.100.24")

    disabled = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert disabled.status_code == 403
    assert disabled.json()["error"]["code"] == "delegated_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"delegated_agents_enabled": True},
    )
    assert enabled.status_code == 200

    init = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "Townlight Planning"

    notified = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notified.status_code == 202

    tools = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    tool_names = {tool["name"] for tool in tools.json()["result"]["tools"]}
    assert tool_names == {"planning_health"}

    call_health = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "planning_health", "arguments": {}},
        },
    )
    assert call_health.status_code == 200
    health_payload = json.loads(call_health.json()["result"]["content"][0]["text"])
    assert health_payload["status"] == "ok"
    assert health_payload["service"] == "townlight_planning"
    assert health_payload["version"] == __version__
    assert health_payload["townlight_core_version"] == CORE_VERSION

    for _ in range(5):
        ping = agent_client.post(
            "/api/v1/agent/mcp",
            headers=agent_headers,
            json={"jsonrpc": "2.0", "id": 5, "method": "ping"},
        )
        assert ping.status_code == 200

    audit = operator_client.get("/api/v1/agent/audit", headers=STAFF_HEADERS)
    assert audit.status_code == 200
    audit_payload = audit.json()
    assert audit_payload["ping_count"] >= 5
    entries = audit_payload["entries"]
    assert any(entry["path_or_tool"] == "mcp:tool:planning_health" for entry in entries)
    for entry in entries:
        assert {"token_id", "token_name", "method", "path_or_tool", "outcome", "status_code"} <= set(
            entry
        )

    tokens = operator_client.get("/api/v1/agent/tokens", headers=STAFF_HEADERS)
    assert tokens.status_code == 200
    assert token not in tokens.text

    revoked = operator_client.delete(
        f"/api/v1/agent/tokens/{token_id}",
        headers=STAFF_HEADERS,
    )
    assert revoked.status_code == 200
    after_revoke = agent_client.post(
        "/api/v1/agent/mcp",
        headers=agent_headers,
        json={"jsonrpc": "2.0", "id": 6, "method": "tools/list"},
    )
    assert after_revoke.status_code == 401
    assert after_revoke.json()["error"]["code"] == "agent_token_revoked"


def test_human_only_gate_blocks_agent_tokens_on_staff_and_control_routes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, ref = _seed_database(tmp_path, monkeypatch)
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "human-gate-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201
    agent_headers = {"Authorization": f"Bearer {minted.json()['bearer_token']}"}
    agent_client = _client("198.51.100.25")

    for method, path, payload in EXCLUDED_ROUTES:
        response = agent_client.request(method, path, headers=agent_headers, json=payload)
        assert response.status_code == 403, f"{method} {path} returned {response.status_code}"
        assert response.json()["detail"] == "This operation requires a human operator session."

    for method, path, payload in (
        ("GET", "/api/v1/agent/policy", None),
        ("PUT", "/api/v1/agent/policy", {}),
        ("GET", "/api/v1/agent/tokens", None),
        ("POST", "/api/v1/agent/tokens", {"name": "x", "scopes": ["read"]}),
        ("DELETE", "/api/v1/agent/tokens/tok-001", None),
        ("GET", "/api/v1/agent/audit", None),
        ("GET", "/openapi.json", None),
        ("GET", "/docs", None),
        ("GET", "/redoc", None),
        ("GET", "/docs/oauth2-redirect", None),
    ):
        response = agent_client.request(method, path, headers=agent_headers, json=payload)
        assert response.status_code == 403, f"{method} {path} returned {response.status_code}"
        assert response.json()["detail"] == "This operation requires a human operator session."

    for path in (
        "/health",
        "/robots.txt",
        "/llms.txt",
        "/api/v1/public/openapi.json",
        "/",
        "/townlight_planning",
        "/api/v1/townlight_planning/public/plan-explore",
        f"/api/v1/townlight_planning/public/policy/{ref['revision_id']}/H-1",
        "/api/v1/townlight_planning/plans/navigator",
        f"/api/v1/townlight_planning/policy-sources/{ref['revision_id']}/documents/plan",
    ):
        response = agent_client.get(path, headers=agent_headers)
        assert response.status_code == 200, f"{path}: {response.text}"
    for path, payload in PUBLIC_POST_ROUTES.items():
        response = agent_client.post(path, headers=agent_headers, json=payload)
        assert response.status_code == 200, f"{path} returned {response.status_code}: {response.text}"


def test_staff_routes_are_human_only_with_database_configured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url, ref = _seed_database(tmp_path, monkeypatch)
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "persistence-gate-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    agent_headers = {"Authorization": f"Bearer {minted.json()['bearer_token']}"}
    agent_client = _client("198.51.100.27")

    revisions_before = _count_rows(url, revisions)
    events_before = _count_rows(url, events)

    for method, path, payload in EXCLUDED_ROUTES:
        blocked = agent_client.request(method, path, headers=agent_headers, json=payload)
        assert blocked.status_code == 403, path
        assert blocked.json()["detail"] == (
            "This operation requires a human operator session."
        )
    for path, payload in PUBLIC_POST_ROUTES.items():
        public_response = agent_client.post(path, headers=agent_headers, json=payload)
        assert public_response.status_code == 200, f"{path}: {public_response.text}"
    assert _count_rows(url, revisions) == revisions_before
    assert _count_rows(url, events) == events_before

    # Human staff-key calls work across source, analysis, snapshot, and municipal routes.
    ingest = operator_client.post(
        "/api/v1/townlight_planning/policies/ingest",
        headers=STAFF_HEADERS,
        json={
            "topic_key": "housing",
            "policy_id": "H-1",
            "plan_type": "comprehensive",
            "title": "Housing",
            "citation": "Fictional Plan, H-1",
            "excerpt": "Excerpt",
            "relevance": "Relevance",
            "source_document": "plan.txt",
        },
    )
    assert ingest.status_code == 409
    imported = operator_client.post(
        "/api/v1/townlight_planning/source-imports",
        headers=STAFF_HEADERS,
        json={
            "bundle": bundle(change_note="Second revision"),
            "expected_previous_revision": ref["revision_id"],
        },
    )
    assert imported.status_code == 200, imported.text
    history = operator_client.get(
        f"/api/v1/townlight_planning/source-plans/{ref['plan_id']}/history",
        headers=STAFF_HEADERS,
    )
    assert history.status_code == 200
    revision = operator_client.get(
        f"/api/v1/townlight_planning/source-revisions/{ref['revision_id']}",
        headers=STAFF_HEADERS,
    )
    assert revision.status_code == 200
    document = operator_client.get(
        f"/api/v1/townlight_planning/source-revisions/{ref['revision_id']}/documents/plan",
        headers=STAFF_HEADERS,
    )
    assert document.status_code == 200

    draft = operator_client.post(
        "/api/v1/townlight_planning/staff-analysis/draft",
        headers=STAFF_HEADERS,
        json={
            "project_name": "Fictional review",
            "proposal": "Fictional proposal",
            "policy_id": "H-1",
        },
    )
    assert draft.status_code == 200, draft.text
    analysis_id = draft.json()["analysis_id"]
    assert analysis_id
    fetched = operator_client.get(
        f"/api/v1/townlight_planning/staff-analysis/{analysis_id}",
        headers=STAFF_HEADERS,
    )
    assert fetched.status_code == 200, fetched.text

    saved = operator_client.post(
        "/api/v1/townlight_planning/analyses",
        headers=STAFF_HEADERS,
        json={**ANALYSIS_PAYLOAD, "selected_policies": [ref]},
    )
    assert saved.status_code == 200, saved.text
    saved_payload = saved.json()
    snapshot = operator_client.post(
        f"/api/v1/townlight_planning/analyses/{saved_payload['analysis_id']}/snapshots",
        headers=STAFF_HEADERS,
        json={"expected_revision": saved_payload["revision_id"], "visibility": "public"},
    )
    assert snapshot.status_code == 200, snapshot.text
    snapshot_id = snapshot.json()["version"]
    read_snapshot = operator_client.get(
        f"/api/v1/townlight_planning/snapshots/{snapshot_id}",
        headers=STAFF_HEADERS,
    )
    assert read_snapshot.status_code == 200
    exported = operator_client.get(
        f"/api/v1/townlight_planning/snapshots/{snapshot_id}/export",
        headers=STAFF_HEADERS,
    )
    assert exported.status_code == 200
    exported_post = operator_client.post(
        "/api/v1/townlight_planning/export",
        headers=STAFF_HEADERS,
        json={"title": "Fictional export", "policy_id": "H-1", "snapshot_id": snapshot_id},
    )
    assert exported_post.status_code == 200, exported_post.text

    created = operator_client.post(
        "/api/v1/townlight_planning/initiatives",
        headers=STAFF_HEADERS,
        json={**INITIATIVE_PAYLOAD, "policy": ref},
    )
    assert created.status_code == 201, created.text
    progress = operator_client.get(
        "/api/v1/townlight_planning/progress/targets",
        headers=STAFF_HEADERS,
    )
    assert progress.status_code == 200
    amendments = operator_client.get(
        "/api/v1/townlight_planning/amendments/history",
        headers=STAFF_HEADERS,
    )
    assert amendments.status_code == 200
    connections = operator_client.post(
        "/api/v1/townlight_planning/connections/search",
        headers=STAFF_HEADERS,
        json={"provider": "meetings", "query": "housing"},
    )
    assert connections.status_code != 403

    assert _count_rows(url, revisions) == revisions_before + 1
    assert _count_rows(url, events) == events_before + 1

    # With public agents OFF, a human staff call to a staff route still succeeds.
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200
    still_drafts = operator_client.post(
        "/api/v1/townlight_planning/staff-analysis/draft",
        headers=STAFF_HEADERS,
        json={
            "project_name": "Fictional review",
            "proposal": "Fictional proposal",
            "policy_id": "H-1",
        },
    )
    assert still_drafts.status_code == 200, still_drafts.text


def test_operator_requires_human_staff_session_in_default_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client("198.51.100.26")
    monkeypatch.delenv("TOWNLIGHT_PLANNING_STAFF_API_KEY", raising=False)
    unconfigured = client.get("/api/v1/agent/policy")
    assert unconfigured.status_code == 503
    assert "Staff API key auth is not configured." in unconfigured.text
    assert "TOWNLIGHT_PLANNING_STAFF_API_KEY" in unconfigured.text

    monkeypatch.setenv("TOWNLIGHT_PLANNING_STAFF_API_KEY", "test-only-key")
    missing = client.get("/api/v1/agent/policy")
    assert missing.status_code == 403
    assert missing.json()["detail"]["message"] == "Staff role required."

    wrong_role = client.get(
        "/api/v1/agent/policy",
        headers={
            "X-Townlight-Planning-Staff-Key": "test-only-key",
            "X-Townlight-Planning-Role": "viewer",
        },
    )
    assert wrong_role.status_code == 403
    assert wrong_role.json()["detail"]["message"] == "Staff role required."

    wrong_key = client.get(
        "/api/v1/agent/policy",
        headers={
            "X-Townlight-Planning-Staff-Key": "not-the-key",
            "X-Townlight-Planning-Role": "staff",
        },
    )
    assert wrong_key.status_code == 403
    assert wrong_key.json()["detail"]["message"] == "Staff API key is missing or invalid."

    agent_token_headers = {"Authorization": "Bearer tl_agent_not-a-real-token"}
    agent_policy = client.get("/api/v1/agent/policy", headers=agent_token_headers)
    assert agent_policy.status_code == 403
    assert agent_policy.json()["detail"] == "This operation requires a human operator session."

    allowed = client.get("/api/v1/agent/policy", headers=STAFF_HEADERS)
    assert allowed.status_code == 200
    assert allowed.json()["public_agents_enabled"] is True

    app.dependency_overrides[require_agent_operator] = lambda: "override-operator"
    try:
        overridden = client.get("/api/v1/agent/policy")
        assert overridden.status_code == 200
    finally:
        app.dependency_overrides.pop(require_agent_operator, None)


def test_env_policy_typo_fails_closed_and_sidecar_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    policy = load_policy_from_env("TOWNLIGHT_PLANNING")
    assert policy.public_agents_enabled is True
    assert policy.ai_training_allowed is False
    assert policy.delegated_agents_enabled is False
    assert policy.rate_limit_per_minute == 60

    monkeypatch.setenv("TOWNLIGHT_PLANNING_PUBLIC_AGENTS_ENABLED", "tru")
    typo_policy = load_policy_from_env("TOWNLIGHT_PLANNING")
    assert typo_policy.public_agents_enabled is False

    override = tmp_path / "override.json"
    profile_root = tmp_path / "profile"
    monkeypatch.setenv("TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH", str(override))
    monkeypatch.setenv("TOWNLIGHT_PROFILE_ROOT", str(profile_root))
    assert resolve_agent_access_path() == override

    monkeypatch.delenv("TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH")
    assert (
        resolve_agent_access_path()
        == profile_root / "agent-access" / "townlight-planning.json"
    )

    monkeypatch.delenv("TOWNLIGHT_PROFILE_ROOT")
    monkeypatch.setenv("TOWNLIGHT_PLANNING_TESTING", "1")
    testing_path = resolve_agent_access_path()
    assert testing_path.parent.name == "townlight-agent-access"
    assert testing_path.name.startswith("townlight-planning-")

    monkeypatch.delenv("TOWNLIGHT_PLANNING_TESTING")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    if os.name == "nt":
        assert resolve_agent_access_path().name == "townlight-planning.json"


def test_mount_uses_townlight_planning_env_prefix_for_default_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert ENV_PREFIX == "TOWNLIGHT_PLANNING"
    monkeypatch.setenv(
        "TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH", str(tmp_path / "agent-access.json")
    )
    monkeypatch.setenv("TOWNLIGHT_PLANNING_PUBLIC_AGENTS_ENABLED", "false")
    monkeypatch.setenv("TOWNLIGHT_PLANNING_AI_TRAINING_ALLOWED", "true")
    monkeypatch.setenv("TOWNLIGHT_PLANNING_DELEGATED_AGENTS_ENABLED", "true")
    monkeypatch.setenv("TOWNLIGHT_PLANNING_AGENT_RATE_LIMIT_PER_MINUTE", "17")

    fresh_app = FastAPI()
    store = mount_planning_agent_ready(fresh_app)
    policy = store.policy()
    assert policy.public_agents_enabled is False
    assert policy.ai_training_allowed is True
    assert policy.delegated_agents_enabled is True
    assert policy.rate_limit_per_minute == 17

    other = load_policy_from_env("OTHER_MODULE")
    assert other.public_agents_enabled is True
    assert other.ai_training_allowed is False
    assert other.delegated_agents_enabled is False
    assert other.rate_limit_per_minute == 60


def test_root_path_prefix_enforces_public_policy_and_mcp() -> None:
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "root-path-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    token = minted.json()["bearer_token"]
    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"delegated_agents_enabled": True, "public_agents_enabled": False},
    )
    assert enabled.status_code == 200

    prefixed = TestClient(app, client=("198.51.100.30", 50000), root_path="/planning")
    off_page = prefixed.get("/planning/townlight_planning")
    assert off_page.status_code == 403
    assert off_page.json()["error"]["code"] == "public_agents_disabled"

    mcp = prefixed.post(
        "/planning/api/v1/agent/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp.status_code == 200, mcp.text
    assert {tool["name"] for tool in mcp.json()["result"]["tools"]} == {"planning_health"}


def test_trusted_proxy_isolates_resident_public_rate_limit_buckets() -> None:
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    operator_client = _operator_client()
    policy = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"rate_limit_per_minute": 1},
    )
    assert policy.status_code == 200

    proxied = ProxyHeadersMiddleware(app, trusted_hosts=["172.30.0.1"])
    gateway_client = TestClient(proxied, client=("172.30.0.1", 50000))
    resident_a = gateway_client.get(
        "/townlight_planning",
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert resident_a.status_code == 200
    resident_b = gateway_client.get(
        "/townlight_planning",
        headers={"X-Forwarded-For": "203.0.113.11"},
    )
    assert resident_b.status_code == 200
    resident_a_again = gateway_client.get(
        "/townlight_planning",
        headers={"X-Forwarded-For": "203.0.113.10"},
    )
    assert resident_a_again.status_code == 429
    assert resident_a_again.json()["error"]["code"] == "public_rate_limited"

    untrusted = TestClient(proxied, client=("198.51.100.40", 50000))
    first = untrusted.get(
        "/townlight_planning",
        headers={"X-Forwarded-For": "203.0.113.20"},
    )
    assert first.status_code == 200
    second = untrusted.get(
        "/townlight_planning",
        headers={"X-Forwarded-For": "203.0.113.21"},
    )
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "public_rate_limited"


def test_trailing_newline_path_cannot_bypass_public_policy_or_rate_limit() -> None:
    # Older Starlette releases route ``%0A`` (trailing newline) to the public
    # handler while the middleware sees a different path string. The middleware
    # must normalize the trailing newline so the OFF switch and rate limit still
    # apply on both old and new Starlette.
    operator_client = _operator_client()
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200

    client = _client("198.51.100.41")
    for path in (
        "/townlight_planning%0A",
        "/llms.txt%0A",
        "/api/v1/public/openapi.json%0A",
        "/api/v1/townlight_planning/public/plan-explore%0A",
        "/api/v1/townlight_planning/plans/navigator%0A",
    ):
        response = client.get(path)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"
    for path, payload in PUBLIC_POST_ROUTES.items():
        response = client.post(path + "%0A", json=payload)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "public_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    app.state.public_rate_limiter.reset()

    limited_client = _client("198.51.100.42")
    # First request consumes the single-request bucket (on old Starlette it reaches
    # the handler; on new Starlette the router no longer matches the newline path).
    first = limited_client.post(
        "/api/v1/townlight_planning/policies/lookup%0A",
        json=PUBLIC_POST_ROUTES["/api/v1/townlight_planning/policies/lookup"],
    )
    assert first.status_code != 429, first.text
    for _ in range(2):
        limited = limited_client.post(
            "/api/v1/townlight_planning/policies/lookup%0A",
            json=PUBLIC_POST_ROUTES["/api/v1/townlight_planning/policies/lookup"],
        )
        assert limited.status_code == 429, limited.text
        assert limited.json()["error"]["code"] == "public_rate_limited"

    other = _client("198.51.100.43")
    first_page = other.get("/townlight_planning%0A")
    assert first_page.status_code in {200, 404}, first_page.text
    second_page = other.get("/townlight_planning%0A")
    assert second_page.status_code == 429
    assert second_page.json()["error"]["code"] == "public_rate_limited"


def test_trailing_slash_root_path_enforces_public_policy_rate_limit_and_mcp() -> None:
    # Real uvicorn builds scope['path'] as root_path + request path. With a
    # trailing-slash root_path ("--root-path /planning/") that yields a
    # double slash ("//townlight_planning"), which must still normalize to
    # the public app path so the OFF switch, rate limit, and MCP gate hold.
    operator_client = _operator_client()
    minted = operator_client.post(
        "/api/v1/agent/tokens",
        headers=STAFF_HEADERS,
        json={"name": "trailing-slash-root-agent", "scopes": ["read"]},
    )
    assert minted.status_code == 201, minted.text
    token = minted.json()["bearer_token"]
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"delegated_agents_enabled": True, "public_agents_enabled": False},
    )
    assert off.status_code == 200

    prefixed = TestClient(app, client=("198.51.100.31", 50000), root_path="/planning/")
    for path in (
        "/planning//townlight_planning",
        "/planning//llms.txt",
        "/planning//api/v1/public/openapi.json",
        "/planning//api/v1/townlight_planning/public/plan-explore",
        "/planning//api/v1/townlight_planning/plans/navigator",
    ):
        response = prefixed.get(path)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "public_agents_disabled"
    for path, payload in PUBLIC_POST_ROUTES.items():
        response = prefixed.post("/planning/" + path, json=payload)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "public_agents_disabled"

    mcp = prefixed.post(
        "/planning//api/v1/agent/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert mcp.status_code == 200, mcp.text
    assert {tool["name"] for tool in mcp.json()["result"]["tools"]} == {"planning_health"}

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    app.state.public_rate_limiter.reset()
    limited = TestClient(app, client=("198.51.100.32", 50000), root_path="/planning/")
    first = limited.post(
        "/planning//api/v1/townlight_planning/policies/lookup",
        json=PUBLIC_POST_ROUTES["/api/v1/townlight_planning/policies/lookup"],
    )
    assert first.status_code != 429, first.text
    for _ in range(2):
        blocked = limited.post(
            "/planning//api/v1/townlight_planning/policies/lookup",
            json=PUBLIC_POST_ROUTES["/api/v1/townlight_planning/policies/lookup"],
        )
        assert blocked.status_code == 429, blocked.text
        assert blocked.json()["error"]["code"] == "public_rate_limited"


class _UvicornRootPath:
    """Simulate uvicorn setting scope['path'] = root_path + request path."""

    def __init__(self, app: Any, root_path: str) -> None:
        self.app = app
        self.root_path = root_path

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = dict(scope)
            scope["root_path"] = self.root_path
            scope["path"] = self.root_path + scope["path"]
        await self.app(scope, receive, send)


def test_newline_template_segment_cannot_bypass_public_policy_or_rate_limit() -> None:
    # A newline-only path parameter (``%0A``) still matches the public route
    # template. The middleware must treat it as public so the OFF switch and
    # rate limit apply instead of stripping the newline into a non-public path.
    operator_client = _operator_client()
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200

    client = _client("198.51.100.44")
    for path in (
        "/api/v1/townlight_planning/public/policy/rev/%0A",
        "/api/v1/townlight_planning/policy-sources/rev/documents/%0A",
    ):
        response = client.get(path)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "public_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    app.state.public_rate_limiter.reset()

    limited_client = _client("198.51.100.45")
    first = limited_client.get("/api/v1/townlight_planning/public/policy/rev/%0A")
    assert first.status_code != 429, first.text
    for _ in range(2):
        limited = limited_client.get("/api/v1/townlight_planning/public/policy/rev/%0A")
        assert limited.status_code == 429, limited.text
        assert limited.json()["error"]["code"] == "public_rate_limited"

    other = _client("198.51.100.46")
    first_document = other.get("/api/v1/townlight_planning/policy-sources/rev/documents/%0A")
    assert first_document.status_code != 429, first_document.text
    second_document = other.get("/api/v1/townlight_planning/policy-sources/rev/documents/%0A")
    assert second_document.status_code == 429, second_document.text
    assert second_document.json()["error"]["code"] == "public_rate_limited"


def test_odd_root_path_values_enforce_public_policy_and_rate_limit() -> None:
    operator_client = _operator_client()
    off = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": False},
    )
    assert off.status_code == 200

    for index, root_path in enumerate(("planning", "planning/", "//planning", "/a//b")):
        wrapped = _UvicornRootPath(app, root_path)
        client = TestClient(wrapped, client=(f"198.51.100.{60 + index}", 50000))
        for path in ("/", "/townlight_planning", "/api/v1/townlight_planning/plans/navigator"):
            response = client.get(path)
            assert response.status_code == 403, (root_path, path, response.text)
            assert response.json()["error"]["code"] == "public_agents_disabled"
        post_response = client.post(
            "/api/v1/townlight_planning/policies/lookup",
            json=PUBLIC_POST_ROUTES["/api/v1/townlight_planning/policies/lookup"],
        )
        assert post_response.status_code == 403, (root_path, post_response.text)
        assert post_response.json()["error"]["code"] == "public_agents_disabled"

    enabled = operator_client.put(
        "/api/v1/agent/policy",
        headers=STAFF_HEADERS,
        json={"public_agents_enabled": True, "rate_limit_per_minute": 1},
    )
    assert enabled.status_code == 200
    for index, root_path in enumerate(("planning", "planning/", "//planning", "/a//b")):
        app.state.public_rate_limiter.reset()
        wrapped = _UvicornRootPath(app, root_path)
        client = TestClient(wrapped, client=(f"198.51.100.{70 + index}", 50000))
        first = client.get("/townlight_planning")
        assert first.status_code == 200, (root_path, first.text)
        second = client.get("/townlight_planning")
        assert second.status_code == 429, (root_path, second.text)
        assert second.json()["error"]["code"] == "public_rate_limited"
