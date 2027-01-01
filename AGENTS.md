<a id="townlight_planning-agent-contract"></a>

# Townlight Planning Agent Contract

## Governing contract and candidate identity

Scott's bounded completion contract governs. Legacy skills, automatic delegation,
milestone/review loops and generic extra gates require explicit invocation.
Preserve actual product requirements, required CI/release checks, security/data
safeguards and installed acceptance. Reuse unaffected evidence with its limits.

Current distribution: `townlight-planning` 0.4.0.dev2; principal import:
`townlight_planning`. Shared dependency: `townlight-core==1.3.0.dev7`. Use the exact
coordinated source pins and local candidate wheels in the README; never fabricate
renamed historical release URLs. Source tests do not establish installed acceptance
or publication. The original [agent contract](docs/history/pre-naming-2026-11/AGENTS.md)
is retained as history, not current session authorization.

Agent-Ready Standard v1.0 is wired on unreleased `main` (Level 3): `/robots.txt`, `/llms.txt`, `/api/v1/public/openapi.json`, `/api/v1/agent/*`, `install-manifest.json`, `docs/AGENT-API.md`, and `docs/llms.txt`. `townlight-core==1.3.0.dev7` is the `main` dependency pin; the signed Windows 1.13.0.3 MSI ships Townlight Planning 0.4.0.dev2 with Townlight Core `1.3.0.dev4`.

The candidate supports fresh branded databases and fresh profiles only. Preserve
existing data and refuse unmarked legacy initialization; no in-place upgrade or
old import shim is provided. The sole approved old active identifier is
`%LOCALAPPDATA%\CivicSuite` for that profile path only. Other retained old active
identifiers require Scott's approval in the single exception registry. Preserve
historical identities, third-party attribution and standalone CivicCast.

## Source Of Truth

- Upstream suite spec: `townlight/townlight/docs/TownlightUnifiedSpec.md`, especially the Townlight Planning catalog entry and suite-wide non-negotiables.
- Suite ADRs: `townlight/townlight/docs/architecture/`.
- Townlight Planning supports cited comprehensive-plan, small-area-plan, transportation-plan, parks-plan, and sustainability-plan policy context. It does not replace planners, attorneys, boards, commissions, councils, or permitting systems of record.

## Non-Negotiables

- Townlight Planning never makes zoning, land-use, environmental, legal, entitlement, or elected-body determinations.
- Every material answer must cite the adopted plan source used.
- Staff-analysis drafts must be marked review-required.
- Public-facing warnings must be actionable and explain the fix path.
- Townlight Planning depends on Townlight Core; Townlight Core must never depend on Townlight Planning.
- Townlight Planning may reference Townlight Zoning/Townlight Meetings concepts only through the pinned candidate contracts or deterministic sample data; preserve the documented deployment boundary.
- Code is Apache-2.0. Docs are CC BY 4.0.

## Core dependency boundary

Core auth, audit, catalog, connector, ingestion, exemption, search, scaffold and
verification contracts must be assessed against the pinned implementation.
Historical placeholder ADRs do not establish current absence. Keep the owning
product's dependency-boundary checks; this correction does not add consumers or
authorize importing an unused capability.

## Verification

Run meaningful affected checks and the repository-required release checks.
Report database, Docker and installed-workflow evidence separately; never turn
skips or historical results into current acceptance. Follow the bounded contract
for completion and continuation rather than an automatic audit/re-audit loop.

## CHECK TESTS TWICE RULE (Scott, Dec 10 2026) - every project, every agent, every time

Check every test twice before you run it, dispatch it, or build on it. Every time. No exceptions.
- Check 1: re-read the test against the code it tests. At each step: what process is running, what state exists, what happened just before (stops, restarts, in-memory vs saved state, timing, machine load).
- Check 2: confirm it another way before spending CI time, a long run, or money: a local run, a fixture test, or a written step-by-step trace.
- Only then run it. In your report, say what each check covered.
- Why: bad tests cost Scott time, usage, effort and money (Dec 10 2026: two rounds of hour-long CI exit runs failed only because of test mistakes a careful trace would have caught).
- Put this rule in every brief, handoff and prompt that you give to another agent.
