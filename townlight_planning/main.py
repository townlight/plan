"""FastAPI runtime foundation for Townlight Planning."""

import os
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from townlight_core import __version__ as TOWNLIGHT_CORE_VERSION
from townlight_core.auth import staff_key_gate

from townlight_planning import __version__
from townlight_planning.agent_ready import mount_planning_agent_ready
from townlight_planning.consistency import check_policy_consistency
from townlight_planning.integration_mocks import (
    IntegrationError,
    TownlightPlanningIntegrationMockLayer,
)
from townlight_planning.municipal_api import router as municipal_router
from townlight_planning.persistence import PlanPolicyRepository, StoredStaffAnalysis
from townlight_planning.plan_workflows import (
    answer_plan_question,
    plan_navigator,
    synthesize_plan_context,
    townlight_meetings_staff_report_context,
)
from townlight_planning.policy_lookup import PlanPolicy, lookup_plan_policy
from townlight_planning.policy_service import PolicyService
from townlight_planning.public_explore import explore, resolve_public_policy
from townlight_planning.public_explore_ui import render_explorer, render_unavailable
from townlight_planning.records_export import build_policy_export
from townlight_planning.source_api import repository as source_repository
from townlight_planning.source_api import router as source_router
from townlight_planning.staff_analysis import draft_staff_analysis
from townlight_planning.workflow_api import audience, call
from townlight_planning.workflow_api import router as workflow_router
from townlight_planning.workflow_models import AnalysisInput
from townlight_planning.workflow_store import WorkflowRepository

app = FastAPI(
    title='Townlight Planning',
    version=__version__,
    description='Comprehensive-plan policy lookup and cited planning analysis support for Townlight.',
)

app.include_router(source_router)
app.include_router(workflow_router)
app.include_router(municipal_router)


@app.exception_handler(SQLAlchemyError)
async def database_unavailable(_request: Request, _exc: SQLAlchemyError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": {
        "message": "Planning database/schema unavailable; no sample fallback was used.",
        "fix": "Restore database connectivity and apply explicit Planning migrations.",
    }})

_policy_repository: PlanPolicyRepository | None = None
_policy_db_url: str | None = None
_require_staff_key = staff_key_gate("TOWNLIGHT_PLANNING_STAFF_API_KEY", "X-Townlight-Planning-Staff-Key")


class PolicyLookupRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=500)
    plan_type: str = Field(default="comprehensive", min_length=1, max_length=120)


class ZoningPolicyContextRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=500)
    zone_code: str | None = Field(default=None, max_length=80)
    use: str | None = Field(default=None, max_length=160)
    parcel_number: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    plan_type: str = Field(default="comprehensive", min_length=1, max_length=120)
    townlight_zoning_context_id: str | None = Field(default=None, max_length=160)


class ConsistencyRequest(BaseModel):
    proposal: str = Field(min_length=1, max_length=5000)
    policy_id: str = Field(min_length=1, max_length=160)


class StaffAnalysisRequest(BaseModel):
    project_name: str = Field(min_length=1, max_length=500)
    proposal: str = Field(min_length=1, max_length=5000)
    policy_id: str = Field(min_length=1, max_length=160)


class PolicyExportRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    policy_id: str = Field(min_length=1, max_length=160)
    format: str = Field(default="markdown", min_length=1, max_length=40)
    snapshot_id: str | None = Field(default=None, min_length=36, max_length=36)


class PolicyIngestRequest(BaseModel):
    topic_key: str = Field(min_length=1, max_length=160)
    policy_id: str = Field(min_length=1, max_length=160)
    plan_type: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=500)
    citation: str = Field(min_length=1, max_length=500)
    excerpt: str = Field(min_length=1, max_length=5000)
    relevance: str = Field(min_length=1, max_length=2000)
    adoption_status: str = Field(default="adopted", min_length=1, max_length=80)
    source_document: str = Field(min_length=1, max_length=500)


class PlanQuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    plan_type: str = Field(default="comprehensive", min_length=1, max_length=120)


class PlanSynthesisRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=500)


class TownlightMeetingsContextRequest(BaseModel):
    agenda_item: str = Field(min_length=1, max_length=500)
    topic: str = Field(min_length=1, max_length=500)


class IntegrationMockRequest(BaseModel):
    provider: str = Field(min_length=1, max_length=120)
    payload: dict[str, object] = Field(default_factory=dict)


@app.get("/")
def root() -> dict[str, str]:
    """Return current product state without overstating unshipped behavior."""

    return {
        "name": "TownlightPlanning",
        "version": __version__,
        "status": "Opt-in staff beta; ships in the signed Townlight for Windows 1.13.0.3 MSI",
        "message": (
            "Townlight Planning 0.4.0.dev2 provides staff-only local source-bundle imports, "
            "versioned policies, staff-reviewed analyses, permission-checked connections and immutable snapshots. "
            "The previous v1.0.0 release was published in error. "
            "It does not make official planning determinations; the signed Windows 1.13.0.3 MSI ships "
            "Townlight Planning 0.4.0.dev2 with Townlight Core 1.3.0.dev4."
        ),
        "next_step": "Run explicit migrations, then import a staff-verified local source bundle.",
    }


@app.get("/health")
def health() -> dict[str, str]:
    """Return dependency/version health for deployment smoke checks."""

    return {
        "status": "ok",
        "service": "townlight_planning",
        "version": __version__,
        "townlight_core_version": TOWNLIGHT_CORE_VERSION,
    }


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    fields = sorted(
        {
            ".".join(str(part) for part in error.get("loc", [])[1:])
            for error in exc.errors()
            if len(error.get("loc", [])) > 1
        }
    )
    field_list = ", ".join(fields) if fields else "request body"
    if request.url.path == "/api/v1/townlight_planning/context/zoning":
        fix = (
            "Send a JSON body with a non-empty topic and optional zone_code, use, "
            "parcel_number, address, plan_type, and townlight_zoning_context_id fields."
        )
    else:
        fix = (
            "Send a JSON body that includes the required field names listed in "
            "the fields array, using strings for text inputs."
        )
    return JSONResponse(
        status_code=422,
        content={
            "detail": {
                "message": f"Townlight Planning could not validate: {field_list}.",
                "fix": fix,
                "fields": fields,
            }
        },
    )


@app.get("/townlight_planning", response_class=HTMLResponse)
def public_townlight_planning_page(
    q: str = "", goal: str = "", topic: str = "", plan_type: str = "", clear: str = "", neighborhood: str = ""
) -> str:
    """Explore the adopted plan sources this deployment actually holds.

    Public readers get only adopted, effective, public municipal revisions. When
    no plan database is configured the page says so instead of showing sample text.
    """

    if clear:
        q = goal = topic = plan_type = neighborhood = ""
    if _policy_database_url() is None:
        return render_unavailable(
            "No plan source database is configured for this deployment, so there are "
            "no adopted plan policies to explore yet.")
    try:
        with _sources() as repo:
            exploration = explore(PolicyService(repo), query=q, goal=goal, topic=topic,
                                  plan_type=plan_type, neighborhood=neighborhood, staff=False)
    except Exception:  # noqa: BLE001 - any source failure must not become sample text
        return render_unavailable(
            "The adopted plan sources could not be read just now. Nothing is shown "
            "rather than stale or sample plan text.")
    return render_explorer(exploration)


@app.get("/api/v1/townlight_planning/public/plan-explore")
def public_plan_explore(q: str = "", goal: str = "", topic: str = "",
                        plan_type: str = "", neighborhood: str = "") -> dict[str, object]:
    """The same persisted-source exploration as the page, as JSON."""

    if _policy_database_url() is None:
        raise HTTPException(503, "No plan source database is configured for this deployment.")
    with _sources() as repo:
        exploration = explore(PolicyService(repo), query=q, goal=goal, topic=topic,
                              plan_type=plan_type, neighborhood=neighborhood, staff=False)
    return {"query": exploration.query, "plan_type": exploration.plan_type,
            "goal": exploration.goal, "topic": exploration.topic, "neighborhood": exploration.neighborhood,
            "total": exploration.total, "plans": exploration.plans,
            "facets": exploration.facets, "empty_reason": exploration.empty_reason,
            "review_required": True, "disclaimer": exploration.disclaimer}


@app.get("/api/v1/townlight_planning/public/policy/{revision_id}/{policy_id}")
def public_policy_citation(revision_id: str, policy_id: str) -> dict[str, object]:
    """One cited policy for a public reader, or a refusal.

    A staff-only, pending, superseded or non-effective revision is refused here by
    the service; naming its id does not reach it.
    """

    if _policy_database_url() is None:
        raise HTTPException(503, "No plan source database is configured for this deployment.")
    with _sources() as repo:
        service = PolicyService(repo)
        try:
            policy = resolve_public_policy(service, revision_id, policy_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        return {**policy, 'review_required': True}


@app.post("/api/v1/townlight_planning/policies/lookup")
def policy_lookup(request: PolicyLookupRequest, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            result = PolicyService(repo).answer(request.topic, staff=is_staff, plan_type=request.plan_type)
            if not result['sources']:
                raise HTTPException(404, 'No supported adopted policy found; inspect imported sources.')
            if result['status'] == 'needs_review':
                return result
            return {**result['sources'][0], 'review_required': True}
    result = _lookup_plan_policy(topic=request.topic, plan_type=request.plan_type)
    return result.__dict__


@app.post("/api/v1/townlight_planning/policies/ingest")
def ingest_policy(
    request: PolicyIngestRequest,
    x_townlight_planning_role: Annotated[str | None, Header()] = None,
    x_townlight_planning_staff_key: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    _require_staff_role(x_townlight_planning_role, x_townlight_planning_staff_key)
    raise HTTPException(409, detail={
        "message": "Metadata-only ingestion cannot establish plan provenance.",
        "fix": "Use POST /api/v1/townlight_planning/source-imports with a staff-verified source bundle.",
    })


@app.get("/api/v1/townlight_planning/plans/navigator")
def plans_navigator(plan_type: str | None = None, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            return PolicyService(repo).navigator(staff=is_staff, plan_type=plan_type)
    policies = _list_plan_policies(plan_type=plan_type)
    return plan_navigator(policies)


@app.post("/api/v1/townlight_planning/questions/answer")
def plan_question_answer(request: PlanQuestionRequest, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            return PolicyService(repo).answer(request.question, staff=is_staff, plan_type=request.plan_type)
    policies = _list_plan_policies(plan_type=request.plan_type)
    result = answer_plan_question(
        question=request.question,
        plan_type=request.plan_type,
        policies=policies,
    )
    return result.__dict__


@app.post("/api/v1/townlight_planning/plans/synthesis")
def plan_synthesis(request: PlanSynthesisRequest, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            return PolicyService(repo).answer(request.topic, staff=is_staff)
    return synthesize_plan_context(topic=request.topic, policies=_list_plan_policies())


@app.post("/api/v1/townlight_planning/context/townlight_meetings")
def townlight_meetings_context(request: TownlightMeetingsContextRequest, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            return {**PolicyService(repo).answer(request.topic, staff=is_staff),
                    'agenda_item': request.agenda_item, 'external_context_status': 'not_linked',
                    'boundary': 'Planning policy only. Select permitted Meetings evidence on an analysis to establish a linked source.'}
    _require_demo_workflow()
    return townlight_meetings_staff_report_context(
        agenda_item=request.agenda_item,
        topic=request.topic,
    )


@app.post("/api/v1/townlight_planning/integrations/mock")
def integration_mock(request: IntegrationMockRequest) -> dict[str, object]:
    result = TownlightPlanningIntegrationMockLayer().run(request.provider, request.payload)
    if isinstance(result, IntegrationError):
        raise HTTPException(
            status_code=422,
            detail={
                "message": result.message,
                "fix": result.fix,
                "code": result.code,
                "provider": result.provider,
            },
        )
    return {
        "provider": result.provider,
        "records": list(result.records),
        "source": result.source,
        "warnings": list(result.warnings),
    }


@app.post("/api/v1/townlight_planning/context/zoning")
def zoning_policy_context(request: ZoningPolicyContextRequest, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            return {**PolicyService(repo).answer(_zoning_context_topic(request), staff=is_staff, plan_type=request.plan_type),
                    'external_context_status': 'not_linked',
                    'boundary': 'Planning policy is distinct from enforceable Code and parcel-specific zoning. Select a permitted Zoning snapshot on an analysis.'}
    _require_demo_workflow()
    policy, source = _lookup_plan_policy_with_source(
        topic=_zoning_context_topic(request),
        plan_type=request.plan_type,
    )
    return {
        "policy_id": policy.policy_id,
        "plan_type": policy.plan_type,
        "citation": policy.citation,
        "excerpt": policy.excerpt,
        "relevance": policy.relevance,
        "disclaimer": policy.disclaimer,
        "review_required": True,
        "source": source,
        "townlight_zoning_context_id": request.townlight_zoning_context_id,
        "boundary": (
            "Townlight Planning provides cited comprehensive-plan context only; it is not a "
            "zoning determination, planning approval, or legal advice."
        ),
    }


@app.post("/api/v1/townlight_planning/consistency/check")
def consistency_check(request: ConsistencyRequest, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        with _sources() as repo:
            answer = PolicyService(repo).answer(request.policy_id, staff=is_staff, plan_type=None)
            return {**answer, 'status': 'review_required' if answer['sources'] else 'no_supported_policy',
                    'considerations': [{'policy': {k: p[k] for k in ('plan_id', 'revision_id', 'policy_id')},
                                        'stance': 'uncertain', 'note': 'Staff must compare proposal facts with this policy.'}
                                       for p in answer['sources']]}
    _require_demo_workflow()
    result = check_policy_consistency(proposal=request.proposal, policy_id=request.policy_id)
    return result.__dict__


@app.post("/api/v1/townlight_planning/staff-analysis/draft")
def staff_analysis(
    request: StaffAnalysisRequest,
    x_townlight_planning_role: Annotated[str | None, Header()] = None,
    x_townlight_planning_staff_key: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    if not _demo_mode():
        _require_staff_role(x_townlight_planning_role, x_townlight_planning_staff_key)
        with _sources() as repo:
            answer = PolicyService(repo).answer(request.policy_id, staff=True)
            if not answer['sources']:
                raise HTTPException(404, 'No supported adopted policy found.')
            selected = [{k: p[k] for k in ('plan_id', 'revision_id', 'policy_id')} for p in answer['sources']]
            data = AnalysisInput(project_name=request.project_name, proposal=request.proposal, selected_policies=selected)
            return call(WorkflowRepository(repo).save, data, 'trusted-staff-key')
    _require_demo_workflow()

    result = draft_staff_analysis(
        project_name=request.project_name,
        proposal=request.proposal,
        policy_id=request.policy_id,
    )
    payload = result.__dict__
    payload["analysis_id"] = None
    return payload


@app.get("/api/v1/townlight_planning/staff-analysis/{analysis_id}")
def get_staff_analysis(
    analysis_id: str,
    native_request: Request,
    x_townlight_planning_role: Annotated[str | None, Header()] = None,
    x_townlight_planning_staff_key: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    if _policy_database_url() is None:
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Townlight Planning policy persistence is not configured.",
                "fix": "Set TOWNLIGHT_PLANNING_POLICY_DB_URL to retrieve persisted staff-analysis records.",
            },
        )
    _require_staff_role(x_townlight_planning_role, x_townlight_planning_staff_key)
    with _sources() as source:
        new_record = call(WorkflowRepository(source, getattr(native_request.app.state, 'planning_providers', {})).get, analysis_id)
        if new_record is not None:
            return new_record
    stored = _get_policy_repository().get_staff_analysis(analysis_id)
    if stored is None:
        raise HTTPException(
            status_code=404,
            detail={
                "message": "Staff-analysis record not found.",
                "fix": "Use an analysis_id returned by POST /api/v1/townlight_planning/staff-analysis/draft.",
            },
        )
    return _stored_staff_analysis_response(stored)


@app.post("/api/v1/townlight_planning/export")
def policy_export(request: PolicyExportRequest, native_request: Request, is_staff=Depends(audience)) -> dict[str, object]:
    if not _demo_mode():
        if not is_staff:
            raise HTTPException(403, 'Staff authentication is required to export analysis snapshots.')
        if not request.snapshot_id:
            raise HTTPException(422, 'Select a reviewed immutable snapshot; a policy ID alone is not an export.')
        with _sources() as repo:
            workflow = WorkflowRepository(repo, getattr(native_request.app.state, 'planning_providers', {}))
            result = call(workflow.document, request.snapshot_id, staff=True)
            if result is None:
                raise HTTPException(404, 'Snapshot not found.')
            return result
    _require_demo_workflow()
    result = build_policy_export(title=request.title, policy_id=request.policy_id, format=request.format)
    return result.__dict__


def _policy_database_url() -> str | None:
    raw = os.environ.get("TOWNLIGHT_PLANNING_POLICY_DB_URL")
    return raw.strip() or None if raw is not None else None


def _get_policy_repository() -> PlanPolicyRepository:
    global _policy_db_url, _policy_repository
    db_url = _policy_database_url()
    if db_url is None:
        raise RuntimeError("TOWNLIGHT_PLANNING_POLICY_DB_URL is not configured.")
    if _policy_repository is None or db_url != _policy_db_url:
        _dispose_policy_repository()
        _policy_db_url = db_url
        _policy_repository = PlanPolicyRepository(db_url=db_url)
    return _policy_repository


def _dispose_policy_repository() -> None:
    global _policy_repository
    if _policy_repository is not None:
        _policy_repository.engine.dispose()
        _policy_repository = None


def _require_staff_role(role: str | None, staff_key_header: str | None) -> None:
    _require_staff_key(role=role, staff_key=staff_key_header)


def _demo_mode() -> bool:
    return _policy_database_url() is None and os.environ.get("TOWNLIGHT_PLANNING_DEMO_MODE") == "1"


def _require_demo_workflow() -> None:
    if not _demo_mode():
        raise HTTPException(503, detail={
            "message": "Progress-target tracking is deferred beyond P3/P4.",
            "fix": "Use source-backed analysis and snapshot APIs. "
                   "Set TOWNLIGHT_PLANNING_DEMO_MODE=1 only for explicit isolated sample evaluation without a database.",
        })


def _lookup_plan_policy(*, topic: str, plan_type: str = "comprehensive"):
    return _lookup_plan_policy_with_source(topic=topic, plan_type=plan_type)[0]


def _lookup_plan_policy_with_source(*, topic: str, plan_type: str = "comprehensive"):
    if _demo_mode():
        return lookup_plan_policy(topic=topic, plan_type=plan_type), "sample"
    normalized = topic.strip().casefold()
    matches = [p for p in _list_plan_policies(plan_type=plan_type)
               if p.policy_id.casefold() == normalized]
    if not matches:
        raise HTTPException(404, "No adopted public policy with this exact ID; inspect imported source revisions.")
    if len(matches) != 1:
        raise HTTPException(409, "Policy ID is ambiguous across plans; use the source revision endpoint.")
    return matches[0], "persisted"


def _list_plan_policies(*, plan_type: str | None = None) -> tuple[PlanPolicy, ...]:
    if _demo_mode():
        from townlight_planning.policy_lookup import POLICIES
        items = tuple(POLICIES.values())
    elif _policy_database_url() is None:
        items = ()
    else:
        generator = source_repository()
        try:
            repo = next(generator)
            rows = repo.adopted_policies()
            items = tuple(PlanPolicy(**{k: r[k] for k in (
                "policy_id", "plan_type", "title", "citation", "excerpt", "relevance",
            )}) for r in rows)
        finally:
            generator.close()
    return tuple(p for p in items if plan_type is None or p.plan_type == plan_type.strip().casefold())


def _zoning_context_topic(request: ZoningPolicyContextRequest) -> str:
    parts = [request.topic]
    if request.use:
        parts.append(request.use)
    if request.zone_code:
        parts.append(request.zone_code)
    if request.address:
        parts.append(request.address)
    if request.parcel_number:
        parts.append(request.parcel_number)
    return " ".join(part.strip() for part in parts if part and part.strip())


def _stored_staff_analysis_response(stored: StoredStaffAnalysis) -> dict[str, object]:
    return {
        "analysis_id": stored.analysis_id,
        "project_name": stored.project_name,
        "proposal": stored.proposal,
        "policy_id": stored.policy_id,
        "heading": stored.heading,
        "bullets": list(stored.bullets),
        "citations": list(stored.citations),
        "review_required": stored.review_required,
        "disclaimer": stored.disclaimer,
        "created_at": stored.created_at.isoformat(),
    }


@contextmanager
def _sources():
    generator = source_repository()
    try:
        yield next(generator)
    finally:
        generator.close()


mount_planning_agent_ready(app)
