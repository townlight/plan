"""ForkCommons Agent-Ready Standard v1.0 wiring for Townlight Planning."""

from __future__ import annotations

import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.routing import APIRoute, request_response
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import get_route_path
from townlight_core.agent_ready import (
    AgentAccessStore,
    HumanOnlyAccessError,
    SlidingWindowRateLimiter,
    assert_human_only_route,
    load_policy_from_env,
    mount_agent_ready,
)
from townlight_core.agent_ready.openapi import (
    DEFAULT_OPENAPI_EXACT,
    DEFAULT_PRIVATE_PREFIXES,
    DEFAULT_PUBLIC_PREFIXES,
    matches_public_path,
)

ENV_PREFIX = "TOWNLIGHT_PLANNING"
AGENT_ROUTES_PREFIX = "/api/v1/agent"
PUBLIC_ROUTES = (
    "/health",
    "/",
    "/townlight_planning",
    "/api/v1/townlight_planning/public/plan-explore",
    "/api/v1/townlight_planning/public/policy/{revision_id}/{policy_id}",
    "/api/v1/townlight_planning/plans/navigator",
    "/api/v1/townlight_planning/policy-sources/{revision_id}/documents/{document_id}",
    "/api/v1/townlight_planning/policies/lookup",
    "/api/v1/townlight_planning/questions/answer",
    "/api/v1/townlight_planning/plans/synthesis",
    "/api/v1/townlight_planning/context/townlight_meetings",
    "/api/v1/townlight_planning/context/zoning",
    "/api/v1/townlight_planning/consistency/check",
    "/api/v1/townlight_planning/integrations/mock",
    "/api/v1/townlight_planning/policies/search",
)
_PUBLIC_POST_ROUTES = (
    "/api/v1/townlight_planning/policies/lookup",
    "/api/v1/townlight_planning/questions/answer",
    "/api/v1/townlight_planning/plans/synthesis",
    "/api/v1/townlight_planning/context/townlight_meetings",
    "/api/v1/townlight_planning/context/zoning",
    "/api/v1/townlight_planning/consistency/check",
    "/api/v1/townlight_planning/integrations/mock",
    "/api/v1/townlight_planning/policies/search",
)
_EXCLUDED_PREFIXES = (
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
)
_DISCOVERY_EXACT_PATHS = frozenset(
    {
        "/",
        "/health",
        "/robots.txt",
        "/llms.txt",
        "/api/v1/public/openapi.json",
    }
)
_SELF_HANDLED_PATHS = frozenset({"/robots.txt", "/health", "/healthz"})
_RATE_LIMITED_DISCOVERY_PATHS = frozenset({"/llms.txt", "/api/v1/public/openapi.json"})
_ALLOWED_EXACT = tuple(dict.fromkeys([*DEFAULT_OPENAPI_EXACT, *PUBLIC_ROUTES]))
_ALLOWED_PREFIXES = tuple(dict.fromkeys(DEFAULT_PUBLIC_PREFIXES))
_DENIED_PREFIXES = tuple(dict.fromkeys([*DEFAULT_PRIVATE_PREFIXES, *_EXCLUDED_PREFIXES]))
_LLMS_STATUS_SECTION = (
    "\n## Operator Control Surface Status\n"
    "- Agent Access policy, token, and audit controls are API-only on unreleased `main`; "
    "a dedicated Agent Access UI panel or CLI is pending. They require the "
    "`X-Townlight-Planning-Staff-Key` staff key (`TOWNLIGHT_PLANNING_STAFF_API_KEY`) with "
    "`X-Townlight-Planning-Role: staff`.\n"
    "- Turning public agent access off also returns 403 `public_agents_disabled` on the shared "
    "public routes (`/`, `/townlight_planning`, the public plan-explore GET routes, and the "
    "public planning compute POST routes `/api/v1/townlight_planning/policies/lookup`, "
    "`/api/v1/townlight_planning/questions/answer`, `/api/v1/townlight_planning/plans/synthesis`, "
    "`/api/v1/townlight_planning/context/townlight_meetings`, "
    "`/api/v1/townlight_planning/context/zoning`, "
    "`/api/v1/townlight_planning/consistency/check`, "
    "`/api/v1/townlight_planning/integrations/mock`, and "
    "`/api/v1/townlight_planning/policies/search`) for human visitors and for staff-key calls on "
    "those shared public routes until it is turned back on; `/health` and `/robots.txt` remain "
    "available, and the staff-only planning routes keep working.\n"
    "- Public rate limiting uses one shared per-client bucket across discovery (`/llms.txt`, "
    "`/api/v1/public/openapi.json`) and the public routes (`/`, `/townlight_planning`, the "
    "public plan-explore GET routes, and the public planning compute POST routes).\n"
)


def resolve_agent_access_path() -> Path:
    """Resolve the persistent AgentAccessStore sidecar path for Townlight Planning."""
    override = os.environ.get("TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    profile_root = os.environ.get("TOWNLIGHT_PROFILE_ROOT", "").strip()
    if profile_root:
        return Path(profile_root).expanduser() / "agent-access" / "townlight-planning.json"
    if os.environ.get("TOWNLIGHT_PLANNING_TESTING", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return Path(tempfile.gettempdir()) / "townlight-agent-access" / (
            f"townlight-planning-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
        )
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (
            Path(local_app_data)
            / "CivicSuite"
            / "agent-access"
            / "townlight-planning.json"
        )
    return (
        Path.home()
        / ".local"
        / "state"
        / "townlight"
        / "agent-access"
        / "townlight-planning.json"
    )


def _route_matches_template(route: str, path: str) -> bool:
    route_parts = route.split("/")
    path_parts = path.split("/")
    if len(route_parts) != len(path_parts):
        return False
    for route_part, path_part in zip(route_parts, path_parts, strict=True):
        if route_part.startswith("{") and route_part.endswith("}"):
            if not path_part:
                return False
            continue
        if route_part != path_part:
            return False
    return True


def is_public_agent_read_path(path: str) -> bool:
    """Return True for discovery, public read-only, public compute, and core agent routes."""
    if path in _DISCOVERY_EXACT_PATHS:
        return True
    if path == AGENT_ROUTES_PREFIX or path.startswith(AGENT_ROUTES_PREFIX + "/"):
        return True
    for route in PUBLIC_ROUTES:
        if route == "/":
            if path == "/":
                return True
            continue
        if route.endswith("/"):
            base = route.rstrip("/")
            if path == base or path.startswith(route):
                return True
            continue
        if "{" in route:
            if _route_matches_template(route, path):
                return True
            continue
        if path == route:
            return True
    return False


def require_agent_operator(request: Request) -> str:
    """Operator dependency: authenticated human staff-key session."""
    from townlight_planning.main import _require_staff_key

    principal = _require_staff_key(
        role=request.headers.get("X-Townlight-Planning-Role"),
        staff_key=request.headers.get("X-Townlight-Planning-Staff-Key"),
    )
    return principal.token_fingerprint or "townlight-planning-staff"


def _planning_health() -> dict[str, Any]:
    from townlight_core import __version__ as core_version

    from townlight_planning import __version__

    return {
        "status": "ok",
        "service": "townlight_planning",
        "version": __version__,
        "townlight_core_version": core_version,
    }


class _PublicRateLimiter:
    """Shared public sliding-window limiter with a test-only reset hook."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._limiter = SlidingWindowRateLimiter()

    def check(self, key: str, *, limit_per_minute: int) -> tuple[bool, int]:
        with self._lock:
            return self._limiter.check(key, limit_per_minute=limit_per_minute)

    def reset(self) -> None:
        with self._lock:
            self._limiter = SlidingWindowRateLimiter()


def _make_llms_wrapper(original: Any) -> Any:
    def _llms_with_status(request: Request) -> Response:
        response = original(request)
        if not isinstance(response, PlainTextResponse) or response.status_code != 200:
            return response
        text = response.body.decode("utf-8")
        text = text.replace(
            "host module supplies operator UI controls",
            "operator controls are API-only on unreleased `main`, dedicated UI/CLI pending",
        )
        text = text.replace(
            "- Operator controls (human operator session only): ",
            "- Operator controls (human operator session only; API-only on unreleased `main`, "
            "dedicated UI/CLI pending; requires the `X-Townlight-Planning-Staff-Key` staff key "
            "(`TOWNLIGHT_PLANNING_STAFF_API_KEY`) with `X-Townlight-Planning-Role: staff`): ",
        )
        text = text.replace(
            "Municipal publication windows, policy changes, and token administration",
            "Policy changes, source imports, staff analyses, snapshot exports, and token administration",
        )
        text = text.replace(
            "- Policy changes, source imports, staff analyses, snapshot exports, and token administration require an authenticated human operator session and are blocked for agent Bearer tokens.",
            "- Policy changes, source imports, staff analyses, snapshot exports, and token administration require an authenticated human operator session and are blocked for agent Bearer tokens.\n"
            "- Staff-only planning routes (`POST /api/v1/townlight_planning/policies/ingest`, `POST /api/v1/townlight_planning/staff-analysis/draft`, `GET /api/v1/townlight_planning/staff-analysis/{analysis_id}`, `POST /api/v1/townlight_planning/export`, `POST /api/v1/townlight_planning/analyses`, `POST /api/v1/townlight_planning/analyses/{analysis_id}/revisions`, `GET /api/v1/townlight_planning/analyses/{analysis_id}`, `GET /api/v1/townlight_planning/analyses/{analysis_id}/history`, `POST /api/v1/townlight_planning/analyses/{analysis_id}/snapshots`, `GET /api/v1/townlight_planning/snapshots/{snapshot_id}`, `GET /api/v1/townlight_planning/snapshots/{snapshot_id}/export`, `POST /api/v1/townlight_planning/snapshots/{snapshot_id}/access-advice`, `POST /api/v1/townlight_planning/connections/search`, `POST /api/v1/townlight_planning/source-imports`, `GET /api/v1/townlight_planning/source-plans/{plan_id}/history`, `GET /api/v1/townlight_planning/source-revisions/{revision_id}`, `GET /api/v1/townlight_planning/source-revisions/{revision_id}/documents/{document_id}`, `POST /api/v1/townlight_planning/initiatives`, `POST /api/v1/townlight_planning/initiatives/{item_id}/revisions`, `POST /api/v1/townlight_planning/amendments`, `POST /api/v1/townlight_planning/amendments/{item_id}/revisions`, `GET /api/v1/townlight_planning/municipal-work/{item_id}/history`, `GET /api/v1/townlight_planning/progress/targets`, `GET /api/v1/townlight_planning/amendments/history`): agent tokens are blocked on all of them. The source, analysis, snapshot, connection, and municipal routes require the `X-Townlight-Planning-Staff-Key` staff key (`TOWNLIGHT_PLANNING_STAFF_API_KEY`) with `X-Townlight-Planning-Role: staff` and a configured `TOWNLIGHT_PLANNING_POLICY_DB_URL`; `policies/ingest` always requires the staff key, while `staff-analysis/draft` and `export` require the staff key outside `TOWNLIGHT_PLANNING_DEMO_MODE=1` and `GET staff-analysis/{analysis_id}` requires the staff key and database.\n"
            "- API docs (`/openapi.json`, `/docs`, `/redoc`, `/docs/oauth2-redirect`) are blocked for agent Bearer tokens.",
        )
        for route in _PUBLIC_POST_ROUTES:
            text = text.replace(f"- `{route}`\n", f"- POST `{route}`\n")
        if "## Operator Control Surface Status" not in text:
            status_block = _LLMS_STATUS_SECTION.lstrip("\n")
            if "## References" in text:
                text = text.replace("## References", status_block + "\n## References", 1)
            else:
                text = text.rstrip("\n") + "\n" + _LLMS_STATUS_SECTION
        if "- Agent API guide:" not in text:
            text = text.rstrip("\n") + (
                "\n- Agent API guide: https://github.com/townlight/plan/blob/main/docs/AGENT-API.md\n"
            )
        return PlainTextResponse(
            text,
            status_code=response.status_code,
            media_type=response.media_type,
        )

    _llms_with_status._townlight_planning_llms_wrapped = True  # type: ignore[attr-defined]
    return _llms_with_status


def _wrap_llms_route(app: FastAPI) -> None:
    """Adjust core /llms.txt wording for Townlight Planning's API-only operator surface."""
    for route in app.router.routes:
        if not isinstance(route, APIRoute) or route.path != "/llms.txt":
            continue
        if "GET" not in route.methods:
            continue
        if getattr(route.endpoint, "_townlight_planning_llms_wrapped", False):
            return
        wrapper = _make_llms_wrapper(route.endpoint)
        route.endpoint = wrapper
        route.dependant.call = wrapper
        route.app = request_response(route.get_route_handler())
        return


def _request_app_paths(request: Request) -> tuple[str, str]:
    """Return the router path and normalized public app path for a request."""
    route_path = get_route_path(request.scope)
    if is_public_agent_read_path(route_path):
        return route_path, route_path
    raw_path = route_path.removesuffix("\n")
    app_path = "/" + raw_path.lstrip("/")
    return raw_path, app_path


def mount_planning_agent_ready(app: FastAPI) -> AgentAccessStore:
    """Mount Level 0-3 Agent-Ready discovery, policy, MCP, and audit routes."""
    from townlight_planning import __version__

    store = AgentAccessStore(
        resolve_agent_access_path(),
        valid_scopes=("read",),
        default_policy=load_policy_from_env(ENV_PREFIX),
    )
    app.state.agent_access_store = store
    public_limiter = _PublicRateLimiter()
    app.state.public_rate_limiter = public_limiter

    @app.middleware("http")
    async def _human_only_gate(request: Request, call_next: Any) -> Any:
        _raw_path, app_path = _request_app_paths(request)
        if not is_public_agent_read_path(app_path):
            try:
                assert_human_only_route(request)
            except HumanOnlyAccessError as exc:
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return await call_next(request)

    @app.middleware("http")
    async def _public_policy_and_rate_limit(request: Request, call_next: Any) -> Any:
        raw_path, app_path = _request_app_paths(request)
        if not is_public_agent_read_path(app_path) or app_path in _SELF_HANDLED_PATHS:
            return await call_next(request)
        enforce_policy = app_path in _RATE_LIMITED_DISCOVERY_PATHS or matches_public_path(
            raw_path,
            allowed_exact=_ALLOWED_EXACT,
            allowed_prefixes=_ALLOWED_PREFIXES,
            denied_prefixes=_DENIED_PREFIXES,
        )
        if not enforce_policy:
            return await call_next(request)
        policy = await run_in_threadpool(store.policy)
        if not policy.public_agents_enabled:
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "public_agents_disabled",
                        "message": "Public agent access is disabled by the operator.",
                    }
                },
            )
        client_key = request.client.host if request.client and request.client.host else "unknown"
        allowed, retry_after = public_limiter.check(
            client_key,
            limit_per_minute=policy.rate_limit_per_minute,
        )
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "public_rate_limited",
                        "message": "Too many public agent requests. Please slow down.",
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)

    mount_agent_ready(
        app,
        product_name="Townlight Planning",
        version=__version__,
        summary=(
            "Comprehensive-plan policy lookup and cited planning analysis support for Townlight."
        ),
        store=store,
        require_operator=require_agent_operator,
        public_routes=PUBLIC_ROUTES,
        allow_robot_paths=(
            "/api/v1/public/",
            "/health",
            "/llms.txt",
            "/townlight_planning",
            "/api/v1/townlight_planning/public/",
            "/api/v1/townlight_planning/policy-sources/",
            "/api/v1/townlight_planning/plans/navigator",
            "/api/v1/townlight_planning/policies/lookup",
            "/api/v1/townlight_planning/questions/answer",
            "/api/v1/townlight_planning/plans/synthesis",
            "/api/v1/townlight_planning/context/townlight_meetings",
            "/api/v1/townlight_planning/context/zoning",
            "/api/v1/townlight_planning/consistency/check",
            "/api/v1/townlight_planning/integrations/mock",
            "/api/v1/townlight_planning/policies/search",
        ),
        disallow_robot_paths=(
            "/api/v1/agent/",
            "/openapi.json",
            "/docs",
            "/redoc",
            *_EXCLUDED_PREFIXES,
        ),
        mcp_tools={
            "planning_health": (
                "read",
                "Return Townlight Planning health status and version.",
                _planning_health,
            ),
        },
        enforce_public_policy=False,
        public_rate_limit=False,
        openapi_denied_prefixes=_EXCLUDED_PREFIXES,
        docs_url="https://townlight.github.io/manuals/planning.html",
        repository_url="https://github.com/townlight/plan",
    )
    _wrap_llms_route(app)
    return store
