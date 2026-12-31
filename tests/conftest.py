"""Test isolation for Townlight Planning Agent-Ready tests."""

from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

for _var in (
    "TOWNLIGHT_PROFILE_ROOT",
    "TOWNLIGHT_PLANNING_POLICY_DB_URL",
    "TOWNLIGHT_PLANNING_STAFF_API_KEY",
    "TOWNLIGHT_PLANNING_DEMO_MODE",
    "TOWNLIGHT_PLANNING_PUBLIC_AGENTS_ENABLED",
    "TOWNLIGHT_PLANNING_AI_TRAINING_ALLOWED",
    "TOWNLIGHT_PLANNING_DELEGATED_AGENTS_ENABLED",
    "TOWNLIGHT_PLANNING_AGENT_RATE_LIMIT_PER_MINUTE",
):
    os.environ.pop(_var, None)

_ACCESS_DIR = Path(tempfile.gettempdir()) / "townlight-agent-access"
_ACCESS_DIR.mkdir(parents=True, exist_ok=True)
os.environ["TOWNLIGHT_PLANNING_AGENT_ACCESS_PATH"] = str(
    _ACCESS_DIR / f"townlight-planning-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
)
os.environ["TOWNLIGHT_PLANNING_TESTING"] = "1"

import townlight_planning.main as main_module  # noqa: E402
from townlight_planning.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_public_rate_limiter() -> Iterator[None]:
    limiter = getattr(app.state, "public_rate_limiter", None)
    if limiter is not None:
        limiter.reset()
    main_module._dispose_policy_repository()
    main_module._policy_db_url = None
    yield
    if limiter is not None:
        limiter.reset()
    main_module._dispose_policy_repository()
    main_module._policy_db_url = None
