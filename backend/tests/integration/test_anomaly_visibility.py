"""The anomaly score is reviewer-only: the API strips it for claimants."""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.claim import Claim
from app.models.decision import Decision

pytestmark = pytest.mark.asyncio


async def _login(client: AsyncClient, role: str) -> tuple[str, str]:
    email = f"{role}-{uuid.uuid4().hex[:8]}@x.com"
    r = await client.post("/auth/register", json={"email": email, "password": "SecurePass1",
                                                  "full_name": "Vis Test", "role": role})
    user_id = r.json()["id"]
    r = await client.post("/auth/login", json={"email": email, "password": "SecurePass1"})
    return user_id, r.json()["access_token"]


@pytest.fixture
async def scored_claim(client: AsyncClient, db_session: AsyncSession, roles):
    owner_id, owner_token = await _login(client, "user")
    claim = Claim(
        id=uuid.uuid4(), user_id=uuid.UUID(owner_id), patient_name="P", claim_item="X", reason="Y",
        address="Z", date_of_treatment=date(2026, 1, 1), medical_facility="F",
        claim_amount=Decimal("100.00"), status="NEEDS_REVIEW",
    )
    db_session.add(claim)
    await db_session.flush()
    db_session.add(Decision(
        claim_id=claim.id, outcome="NEEDS_REVIEW", anomaly_score=0.98,
        anomaly_details={"model_version": "anomaly_v1", "flagged": True,
                         "reasons": [{"feature": "claim_to_bill_ratio", "z": 9.1, "message": "Claimed amount is well above the bill total"}],
                         "features": {}},
    ))
    await db_session.commit()
    return claim.id, owner_token


async def test_claimant_never_sees_the_anomaly_score(client: AsyncClient, scored_claim):
    claim_id, owner_token = scored_claim
    headers = {"Authorization": f"Bearer {owner_token}"}

    detail = (await client.get(f"/claims/{claim_id}", headers=headers)).json()
    assert detail["decisions"][0]["anomaly_score"] is None
    assert detail["decisions"][0]["anomaly_details"] is None

    listing = (await client.get("/claims", headers=headers)).json()
    assert listing["items"][0]["decisions"][0]["anomaly_score"] is None


@pytest.mark.parametrize("role", ["reviewer", "admin"])
async def test_reviewers_see_score_and_reasons(client: AsyncClient, scored_claim, role):
    claim_id, _ = scored_claim
    _, token = await _login(client, role)
    detail = (await client.get(f"/claims/{claim_id}", headers={"Authorization": f"Bearer {token}"})).json()
    decision = detail["decisions"][0]
    assert decision["anomaly_score"] == 0.98
    assert decision["anomaly_details"]["reasons"][0]["feature"] == "claim_to_bill_ratio"
