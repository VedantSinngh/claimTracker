"""
tests/integration/test_model_health.py
───────────────────────────────────────
/analytics/model-health end to end on the SQLite fixture.

Scenario: a healthy four-week baseline (confident, mostly ACCEPTED, reviewers
agree) followed by a drifted current week (confidence collapses, NEEDS_REVIEW
jumps, reviewers start reversing auto-decisions, one pipeline error). The
report must flag all of it.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import AuditLog
from app.models.claim import Claim
from app.models.decision import Decision
from app.models.review import Review
from app.models.role import RoleName
from app.models.user import User
from app.services.model_health_service import ModelHealthService

pytestmark = pytest.mark.asyncio


async def _user(session: AsyncSession, role_name: str) -> User:
    from app.repositories.role_repo import RoleRepository

    role = await RoleRepository(session).get_by_name(role_name)
    user = User(
        id=uuid.uuid4(),
        email=f"{role_name}-{uuid.uuid4().hex[:8]}@x.com",
        hashed_password="x",
        full_name=f"{role_name} person",
        role_id=role.id,
    )
    user.role_obj = role
    session.add(user)
    await session.flush()
    return user


def _trace(decider: str) -> list:
    chain = ["completeness", "amount_check", "consistency_check", "exclusion_check", "rag_policy_check"]
    return [{"validator": v, "details": {}} for v in chain[: chain.index(decider) + 1]]


async def _seed(
    session: AsyncSession,
    *,
    owner: User,
    reviewer: User,
    when: datetime,
    outcome: str,
    confidence: float | None,
    decider: str = "rag_policy_check",
    reviewed_as: str | None = None,
    prompt_version: str = "decision_v1",
    timings: dict | None = None,
) -> None:
    claim = Claim(
        id=uuid.uuid4(),
        user_id=owner.id,
        patient_name="Pat",
        claim_item="Hospitalisation",
        reason="Appendicitis",
        address="1 Street",
        date_of_treatment=date(2026, 1, 1),
        medical_facility="General",
        claim_amount=Decimal("100.00"),
        status=reviewed_as or outcome,
        confidence_score=confidence,
    )
    session.add(claim)
    await session.flush()
    session.add(
        Decision(
            claim_id=claim.id,
            outcome=outcome,
            confidence_score=confidence,
            model_name="llama-3.3-70b-versatile" if decider == "rag_policy_check" else None,
            prompt_version=prompt_version if decider == "rag_policy_check" else None,
            retrieved_chunks=_trace(decider),
            decided_at=when,
        )
    )
    session.add(
        AuditLog(
            claim_id=claim.id,
            action="AI_DECISION",
            payload={"outcome": outcome, "stage_timings_ms": timings or {"ocr": 120.0, "total": 900.0}},
            logged_at=when,
        )
    )
    if reviewed_as:
        session.add(
            Review(
                claim_id=claim.id,
                reviewer_id=reviewer.id,
                outcome="OVERRIDE",
                previous_status=outcome,
                new_status=reviewed_as,
                reviewed_at=when + timedelta(hours=2),
            )
        )


@pytest.fixture
async def drifted_history(db_session: AsyncSession, roles):
    owner = await _user(db_session, RoleName.USER)
    reviewer = await _user(db_session, RoleName.REVIEWER)
    now = datetime.now(timezone.utc)
    rng = np.random.default_rng(42)

    # Baseline: days 8–34 ago. 60 confident decisions, reviewers agree.
    for i in range(60):
        when = now - timedelta(days=8 + (i % 26), hours=i % 7)
        conf = float(np.clip(rng.normal(0.88, 0.04), 0, 1))
        outcome = "ACCEPTED" if i % 10 else "REJECTED"
        await _seed(db_session, owner=owner, reviewer=reviewer, when=when, outcome=outcome,
                    confidence=conf, reviewed_as=outcome if i % 3 == 0 else None)
    for i in range(6):  # deterministic exclusion rejections, no confidence
        await _seed(db_session, owner=owner, reviewer=reviewer, when=now - timedelta(days=10 + i),
                    outcome="REJECTED", confidence=None, decider="exclusion_check")

    # Current week: 40 decisions, confidence collapses, NEEDS_REVIEW jumps,
    # and reviewers reverse a third of the auto-decisions they look at.
    # Deterministic so the assertions never depend on random draws: every
    # 4th claim is a borderline auto-ACCEPT, and reviewers reverse half of those.
    for i in range(40):
        when = now - timedelta(days=i % 6, hours=1 + i % 5)
        if i % 4 == 0:
            conf, outcome = 0.72 + 0.002 * i, "ACCEPTED"
            reviewed = "REJECTED" if i % 8 == 0 else "ACCEPTED"
        else:
            conf, outcome = 0.45 + 0.005 * i, "NEEDS_REVIEW"
            reviewed = "ACCEPTED" if i % 2 == 1 else None
        await _seed(db_session, owner=owner, reviewer=reviewer, when=when, outcome=outcome,
                    confidence=conf, reviewed_as=reviewed, prompt_version="decision_v2",
                    timings={"ocr": 100.0 + i, "llm_extraction": 800.0 + i,
                             "rag_policy_check": 1500.0 + 10 * i, "total": 2500.0 + 10 * i})
    db_session.add(AuditLog(action="PIPELINE_ERROR", payload={"error": "Groq 503"},
                            logged_at=now - timedelta(days=1)))
    for i in range(3):
        db_session.add(AuditLog(action="PIPELINE_ERROR", payload={"error": "timeout"},
                                logged_at=now - timedelta(days=2, hours=i)))
    await db_session.commit()
    return now


async def test_report_flags_confidence_and_outcome_drift(db_session: AsyncSession, drifted_history):
    report = await ModelHealthService(db_session).report(window_days=7, baseline_days=28)

    assert report["volume"] == {"current": 40, "baseline": 66}
    drift = {d["metric"]: d for d in report["drift"]}
    assert drift["confidence_distribution"]["level"] == "significant"
    assert drift["outcome_mix"]["level"] in ("moderate", "significant")
    assert report["confidence"]["current"]["mean"] < report["confidence"]["baseline"]["mean"]
    assert sum(b["current"] for b in report["confidence"]["histogram"]) == 40
    assert sum(b["baseline"] for b in report["confidence"]["histogram"]) == 60  # nulls excluded


async def test_report_measures_reviewer_overrides(db_session: AsyncSession, drifted_history):
    report = await ModelHealthService(db_session).report()
    agreement = report["human_agreement"]
    # Current week: 10 auto-ACCEPTs reviewed, 5 reversed. Baseline: none reversed.
    assert agreement["reviewed_auto_decisions"] == 10
    assert agreement["overrides"] == 5
    assert agreement["override_rate"] == 0.5
    assert agreement["baseline_override_rate"] == 0.0
    assert agreement["agreement_rate"] == pytest.approx(1 - agreement["override_rate"])
    assert agreement["needs_review_resolved"].get("ACCEPTED", 0) > 0

    by_prompt = {p["prompt_version"]: p for p in report["by_prompt_version"]}
    assert by_prompt["decision_v1"]["override_rate"] == 0.0
    assert by_prompt["decision_v2"]["override_rate"] > 0
    assert by_prompt["deterministic"]["mean_confidence"] is None

    messages = " ".join(a["message"] for a in report["alerts"])
    assert "Confidence distribution shifted" in messages
    assert "reversed" in messages
    assert "pipeline runs failed" in messages


async def test_report_latency_and_deciders(db_session: AsyncSession, drifted_history):
    report = await ModelHealthService(db_session).report()
    stages = [r["stage"] for r in report["latency"]]
    assert stages[0] == "total"
    assert stages[1] == "rag_policy_check"  # slowest real stage next
    rag = next(r for r in report["latency"] if r["stage"] == "rag_policy_check")
    assert rag["n"] == 40 and rag["p95_ms"] >= rag["p50_ms"]

    assert report["automation"]["pipeline_errors"] == 4
    assert report["automation"]["pipeline_error_rate"] == pytest.approx(4 / 44, abs=1e-4)
    assert {d["validator"] for d in report["decided_by"]} == {"rag_policy_check"}
    assert report["weekly"], "weekly trend must not be empty"


async def test_empty_database_gives_an_empty_but_valid_report(db_session: AsyncSession, roles):
    report = await ModelHealthService(db_session).report()
    assert report["volume"] == {"current": 0, "baseline": 0}
    assert all(d["level"] == "insufficient_data" for d in report["drift"])
    assert report["alerts"] == []


# ── HTTP + role guard ─────────────────────────────────────────────────────────

async def _token(client: AsyncClient, role: str) -> str:
    email = f"{role}-{uuid.uuid4().hex[:8]}@x.com"
    await client.post("/auth/register", json={"email": email, "password": "SecurePass1",
                                              "full_name": "Health Check", "role": role})
    r = await client.post("/auth/login", json={"email": email, "password": "SecurePass1"})
    return r.json()["access_token"]


@pytest.mark.parametrize("role,expected", [("user", 403), ("reviewer", 200), ("admin", 200)])
async def test_endpoint_role_guard(client: AsyncClient, roles, role, expected):
    token = await _token(client, role)
    r = await client.get("/analytics/model-health", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == expected


async def test_endpoint_returns_schema_with_drift(client: AsyncClient, drifted_history):
    token = await _token(client, "admin")
    r = await client.get(
        "/analytics/model-health?window_days=7&baseline_days=28",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200
    body = r.json()
    assert {"drift", "human_agreement", "latency", "alerts", "weekly"} <= body.keys()
    assert body["drift"][0]["level"] == "significant"


async def test_endpoint_validates_window(client: AsyncClient, roles):
    token = await _token(client, "admin")
    r = await client.get("/analytics/model-health?window_days=0",
                         headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 422
