# Townlight Planning Agent API & Discovery Guide

Townlight Planning implements the [ForkCommons Agent-Ready Standard v1.0](https://github.com/forkcommons/.github/blob/main/docs/AGENT-READY-STANDARD.md).

- **Tagged Windows release `townlight-windows-v1.13.0.3` (`1.13.0.3`):** Level 1. `install-manifest.json` describes the signed `Townlight-Windows-x64-1.13.0.3.msi`, its `SHA256SUMS-Windows-1.13.0.3.txt`, silent installation, headless bootstrap, and the `/health` probe. The Windows 1.13.0.3 MSI ships Townlight Planning 0.4.0.dev2 with Townlight Core 1.3.0.dev4.
- **Unreleased `main` (Townlight Planning 0.4.0.dev2 + Townlight Core 1.3.0.dev7):** Level 3. Adds runtime discovery endpoints (`/robots.txt`, `/llms.txt`, `/api/v1/public/openapi.json`), operator-managed public-agent policy and rate limits, scoped delegated Bearer tokens, the `POST /api/v1/agent/mcp` JSON-RPC endpoint, and the persisted agent audit log.

> **Operator control surface status on unreleased `main`:** The Level 3 operator controls are exposed as authenticated operator API routes (`/api/v1/agent/policy`, `/api/v1/agent/tokens`, `DELETE /api/v1/agent/tokens/{id}`, `/api/v1/agent/audit`) secured by the staff-key contract (`X-Townlight-Planning-Staff-Key` matching `TOWNLIGHT_PLANNING_STAFF_API_KEY` plus `X-Townlight-Planning-Role: staff`; unconfigured staff key returns `503`, wrong role or missing/invalid staff key returns `403`). A dedicated Agent Access UI panel or CLI command is pending; the API routes are the complete control surface today.

## Default Operator Policy

| Control | Default | Environment Variable | Invalid/Typo Behavior |
| :--- | :--- | :--- | :--- |
| Public live-agent read access (`ai-input`) | **ON** (`true`) | `TOWNLIGHT_PLANNING_PUBLIC_AGENTS_ENABLED` | Fails closed to `false` (warning logged) |
| AI model training crawlers (`ai-train`) | **OFF** (`false`) | `TOWNLIGHT_PLANNING_AI_TRAINING_ALLOWED` | Fails closed to `false` (warning logged) |
| Delegated operator agents (Bearer + MCP) | **OFF** (`false`) | `TOWNLIGHT_PLANNING_DELEGATED_AGENTS_ENABLED` | Fails closed to `false` (warning logged) |
| Public/MCP rate limit (per client IP or token/min) | `60` (`1..=600`) | `TOWNLIGHT_PLANNING_AGENT_RATE_LIMIT_PER_MINUTE` | Falls back to `60` (warning logged) |
| Agent Access sidecar path | Platform default (see below) | `TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH` | Overrides profile/testing defaults |

The sidecar path resolves in this order: `TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH`, `TOWNLIGHT_PROFILE_ROOT/agent-access/townlight-planning.json`, a per-process temporary file when `TOWNLIGHT_PLANNING_TESTING=1`, `%LOCALAPPDATA%\CivicSuite\agent-access\townlight-planning.json` on Windows, and `~/.local/state/townlight/agent-access/townlight-planning.json` on Linux/macOS. Once the sidecar exists, it wins over environment defaults; change policy through `PUT /api/v1/agent/policy`. The directory that holds the sidecar must be writable by the service account; if the sidecar file cannot be created, the application fails to start. A corrupt sidecar is quarantined (`*.corrupt.<timestamp>`) and fails closed (`public_agents_enabled=false`, `delegated_agents_enabled=false`, `ai_training_allowed=false`).

Behind a reverse proxy, start the app with uvicorn `--proxy-headers --forwarded-allow-ips=<gateway IP>` (never `*`) so per-client rate limits use the real client address; an untrusted proxy header is ignored and all visitors share one bucket.

## Runtime Discovery Endpoints (unreleased `main`)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | JSON liveness probe (`{"status":"ok","service":"townlight_planning","version":"0.4.0.dev2","townlight_core_version":"1.3.0.dev7"}`); always available |
| `GET /robots.txt` | Crawler rules with `Content-Signal` matching active policy and `Allow` before `Disallow`; always available |
| `GET /llms.txt` | Plain-Markdown overview, public routes, operator controls, and human-only gates (`403 public_agents_disabled` when off) |
| `GET /api/v1/public/openapi.json` | Filtered OpenAPI 3.1 schema containing only public GET routes, with security schemes and requirements stripped (`403` when off) |

## Public Routes (enforced by public-agent policy and rate limit)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | Dependency/version health JSON (exempt from the public rate limit and OFF switch) |
| `GET /` | Module status and boundaries |
| `GET /townlight_planning` | Public planning page (UI) |
| `GET /api/v1/townlight_planning/public/plan-explore` | Public adopted-plan exploration helper (templated/mounted public GET route; included in the public OpenAPI schema) |
| `GET /api/v1/townlight_planning/public/policy/{revision_id}/{policy_id}` | Public adopted-policy lookup helper (included in the public OpenAPI schema) |
| `GET /api/v1/townlight_planning/plans/navigator` | Plan navigator helper (included in the public OpenAPI schema) |
| `GET /api/v1/townlight_planning/policy-sources/{revision_id}/documents/{document_id}` | Public-permitted original policy document download (included in the public OpenAPI schema) |
| `POST /api/v1/townlight_planning/policies/lookup` | Cited policy lookup helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/questions/answer` | Cited planning-question answer helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/plans/synthesis` | Cross-plan cited synthesis helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/context/townlight_meetings` | Meetings context helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/context/zoning` | Zoning context helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/consistency/check` | Policy consistency check helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/integrations/mock` | Deterministic mock integration helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |
| `POST /api/v1/townlight_planning/policies/search` | Database-backed cited policy search helper (public compute route; excluded from the public OpenAPI schema because it is POST-only) |

The public OpenAPI schema at `/api/v1/public/openapi.json` contains only the public GET routes (`/health`, `/`, `/townlight_planning`, `/api/v1/townlight_planning/public/plan-explore`, `/api/v1/townlight_planning/public/policy/{revision_id}/{policy_id}`, `/api/v1/townlight_planning/plans/navigator`, `/api/v1/townlight_planning/policy-sources/{revision_id}/documents/{document_id}`); the POST-only public compute routes are documented here and in `/llms.txt` instead.

The staff-only planning routes (`POST /api/v1/townlight_planning/policies/ingest`, `POST /api/v1/townlight_planning/staff-analysis/draft`, `GET /api/v1/townlight_planning/staff-analysis/{analysis_id}`, `POST /api/v1/townlight_planning/export`, `POST /api/v1/townlight_planning/analyses`, `POST /api/v1/townlight_planning/analyses/{analysis_id}/revisions`, `GET /api/v1/townlight_planning/analyses/{analysis_id}`, `GET /api/v1/townlight_planning/analyses/{analysis_id}/history`, `POST /api/v1/townlight_planning/analyses/{analysis_id}/snapshots`, `GET /api/v1/townlight_planning/snapshots/{snapshot_id}`, `GET /api/v1/townlight_planning/snapshots/{snapshot_id}/export`, `POST /api/v1/townlight_planning/snapshots/{snapshot_id}/access-advice`, `POST /api/v1/townlight_planning/connections/search`, `POST /api/v1/townlight_planning/source-imports`, `GET /api/v1/townlight_planning/source-plans/{plan_id}/history`, `GET /api/v1/townlight_planning/source-revisions/{revision_id}`, `GET /api/v1/townlight_planning/source-revisions/{revision_id}/documents/{document_id}`, `POST /api/v1/townlight_planning/initiatives`, `POST /api/v1/townlight_planning/initiatives/{item_id}/revisions`, `POST /api/v1/townlight_planning/amendments`, `POST /api/v1/townlight_planning/amendments/{item_id}/revisions`, `GET /api/v1/townlight_planning/municipal-work/{item_id}/history`, `GET /api/v1/townlight_planning/progress/targets`, `GET /api/v1/townlight_planning/amendments/history`) are excluded from the public OpenAPI schema, the public routes list in `/llms.txt`, `/robots.txt` allow rules, the public-agent OFF switch, and the public rate limit. Agent tokens are blocked on all of them. The source, analysis, snapshot, connection, and municipal routes require the `X-Townlight-Planning-Staff-Key` staff key (`TOWNLIGHT_PLANNING_STAFF_API_KEY`) with `X-Townlight-Planning-Role: staff` and a configured `TOWNLIGHT_PLANNING_POLICY_DB_URL`; `policies/ingest` always requires the staff key (and returns `409`); `staff-analysis/draft` and `export` require the staff key outside `TOWNLIGHT_PLANNING_DEMO_MODE=1`; `GET staff-analysis/{analysis_id}` requires the staff key and database.

In demo mode (`TOWNLIGHT_PLANNING_POLICY_DB_URL` unset and `TOWNLIGHT_PLANNING_DEMO_MODE=1`), the public compute routes `policies/lookup`, `questions/answer`, `plans/synthesis`, `plans/navigator`, `context/townlight_meetings`, `context/zoning`, and `consistency/check`, plus `staff-analysis/draft` and `export`, use deterministic demo helpers without requiring the staff key. `integrations/mock` is always deterministic and needs neither a database nor demo mode. `policies/search` always requires `TOWNLIGHT_PLANNING_POLICY_DB_URL`. Outside demo mode, `staff-analysis/draft` and `export` require the staff key (`403` without it) and a configured database (`503` without one), and the public compute routes (`policies/lookup`, `questions/answer`, `plans/synthesis`, `plans/navigator`, `context/townlight_meetings`, `context/zoning`, `consistency/check`) use the persisted policy store when a database is configured and return `503` when it is not.

All public routes and discovery share one per-client sliding-window rate limit (`TOWNLIGHT_PLANNING_AGENT_RATE_LIMIT_PER_MINUTE`, default `60` per minute) across `/llms.txt`, `/api/v1/public/openapi.json`, `/`, `/townlight_planning`, the public plan-explore GET routes, and the eight public planning compute POST routes. Exceeding it returns HTTP `429 Too Many Requests` with a `Retry-After` header and `{"error":{"code":"public_rate_limited",...}}`. `/health` and `/robots.txt` are exempt from the public rate limit. The public rate limit is enforced per process in memory; with N server workers, a client can receive up to N times the configured limit.

Turning public agent access off (`public_agents_enabled=false`) returns HTTP `403` with `{"error":{"code":"public_agents_disabled",...}}` on `/`, `/townlight_planning`, the public plan-explore GET routes, the eight public planning compute POST routes, `/llms.txt`, and `/api/v1/public/openapi.json`. Because those are shared public routes, this also blocks human visitors and staff-key calls on them until public access is turned back on; `/health`, `/robots.txt`, and the staff-only planning routes remain available.

## Level 3 Delegated Agent Access (Operator-Controlled, Default Off)

1. An authenticated human operator enables delegated access with `PUT /api/v1/agent/policy` (`{"delegated_agents_enabled": true}`).
2. The operator mints a scoped token with `POST /api/v1/agent/tokens` (`{"name": "...", "scopes": ["read"]}`, optional `ttl_seconds`). The plaintext `tl_agent_<id>.<secret>` token is returned once; only its SHA-256 hash is persisted.
3. The agent calls `POST /api/v1/agent/mcp` with `Authorization: Bearer tl_agent_...` using JSON-RPC 2.0 (`initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`).

Available MCP tools (all require the `read` scope):

| Tool | Description |
| :--- | :--- |
| `planning_health` | Return Townlight Planning health status and version. |

Every authenticated MCP call is recorded in the bounded persisted audit log (`GET /api/v1/agent/audit`) with `token_id`, `token_name`, `method`, `path_or_tool`, `outcome`, and `status_code`. `ping` calls update in-memory counters only and never evict tool-read audit entries. Revoking a token with `DELETE /api/v1/agent/tokens/{id}` immediately rejects further calls with `401 agent_token_revoked`.

## Human-Only Gates

The following routes are blocked for delegated `tl_agent_...` Bearer tokens with `403` (`This operation requires a human operator session.`), even when delegated access is enabled:

- Staff-only planning routes (`POST /api/v1/townlight_planning/policies/ingest`, `POST /api/v1/townlight_planning/staff-analysis/draft`, `GET /api/v1/townlight_planning/staff-analysis/{analysis_id}`, `POST /api/v1/townlight_planning/export`, `POST /api/v1/townlight_planning/analyses`, `POST /api/v1/townlight_planning/analyses/{analysis_id}/revisions`, `GET /api/v1/townlight_planning/analyses/{analysis_id}`, `GET /api/v1/townlight_planning/analyses/{analysis_id}/history`, `POST /api/v1/townlight_planning/analyses/{analysis_id}/snapshots`, `GET /api/v1/townlight_planning/snapshots/{snapshot_id}`, `GET /api/v1/townlight_planning/snapshots/{snapshot_id}/export`, `POST /api/v1/townlight_planning/snapshots/{snapshot_id}/access-advice`, `POST /api/v1/townlight_planning/connections/search`, `POST /api/v1/townlight_planning/source-imports`, `GET /api/v1/townlight_planning/source-plans/{plan_id}/history`, `GET /api/v1/townlight_planning/source-revisions/{revision_id}`, `GET /api/v1/townlight_planning/source-revisions/{revision_id}/documents/{document_id}`, `POST /api/v1/townlight_planning/initiatives`, `POST /api/v1/townlight_planning/initiatives/{item_id}/revisions`, `POST /api/v1/townlight_planning/amendments`, `POST /api/v1/townlight_planning/amendments/{item_id}/revisions`, `GET /api/v1/townlight_planning/municipal-work/{item_id}/history`, `GET /api/v1/townlight_planning/progress/targets`, `GET /api/v1/townlight_planning/amendments/history`): agent tokens are blocked on all of them. The source, analysis, snapshot, connection, and municipal routes require the `X-Townlight-Planning-Staff-Key` staff key (`TOWNLIGHT_PLANNING_STAFF_API_KEY`) with `X-Townlight-Planning-Role: staff` and a configured `TOWNLIGHT_PLANNING_POLICY_DB_URL`; `policies/ingest` always requires the staff key, while `staff-analysis/draft` and `export` require the staff key outside `TOWNLIGHT_PLANNING_DEMO_MODE=1` and `GET staff-analysis/{analysis_id}` requires the staff key and database.
- Agent Access policy, token, and audit administration (`/api/v1/agent/policy`, `/api/v1/agent/tokens`, `/api/v1/agent/audit`); requires the `X-Townlight-Planning-Staff-Key` staff key (`TOWNLIGHT_PLANNING_STAFF_API_KEY`) with `X-Townlight-Planning-Role: staff`
- API docs (`/openapi.json`, `/docs`, `/redoc`, `/docs/oauth2-redirect`); agent tokens blocked

Discovery/health paths (`/health`, `/robots.txt`, `/llms.txt`, `/api/v1/public/openapi.json`), public routes (`/`, `/townlight_planning`, the public plan-explore GET routes, and the eight public planning compute POST routes), and the MCP endpoint `/api/v1/agent/mcp` remain reachable with an agent Bearer token.

## Verifying Locally

```bash
python <forkcommons-.github>/tools/forkcommons-agent-check/agent_check.py verify-manifest install-manifest.json
python <forkcommons-.github>/tools/forkcommons-agent-check/agent_check.py verify-live http://127.0.0.1:8000 --require-level 2 --public-openapi-path /api/v1/public/openapi.json
```

On Git Bash for Windows, prefix the `verify-live` command with `MSYS_NO_PATHCONV=1` so the `/api/v1/public/openapi.json` path is not rewritten.
