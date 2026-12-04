"""ClaimRepository.history_context: the recent-history inputs to the anomaly score."""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.claim import Claim
from app.models.role import RoleName
from app.models.user import User
from app.repositories.claim_repo import ClaimRepository

pytestmark = pytest.mark.asyncio


async def _user(session: AsyncSession) -> User:
    from app.repositories.role_repo import RoleRepository

    role = await RoleRepository(session).get_by_name(RoleName.USER)
    user = User(id=uuid.uuid4(), email=f"u{uuid.uuid4().hex[:8]}@x.com", hashed_password="x",
                full_name="U", role_id=role.id)
    session.add(user)
    await session.flush()
    return user


def _claim(user: User, facility: str, amount: float, created: datetime) -> Claim:
    return Claim(
        id=uuid.uuid4(), user_id=user.id, patient_name="P", claim_item="X", reason="Y", address="Z",
        date_of_treatment=date(2026, 1, 1), medical_facility=facility,
        claim_amount=Decimal(str(amount)), status="ACCEPTED", created_at=created,
    )


async def test_history_counts_recent_claims_and_facility_median(db_session: AsyncSession, roles):
    me, other = await _user(db_session), await _user(db_session)
    now = datetime.now(timezone.utc)
    current = _claim(me, "City Hospital", 999.0, now)
    db_session.add_all([
        current,
        _claim(me, "City Hospital", 100.0, now - timedelta(days=10)),
        _claim(me, "Other Clinic", 300.0, now - timedelta(days=20)),
        _claim(me, "city hospital", 500.0, now - timedelta(days=200)),  # too old to count as recent
        _claim(other, "City Hospital", 200.0, now - timedelta(days=5)),
    ])
    await db_session.flush()

    ctx = await ClaimRepository(db_session).history_context(
        user_id=me.id, medical_facility="City Hospital", before=now + timedelta(seconds=1),
        exclude_claim_id=current.id,
    )
    assert ctx["claimant_claims_90d"] == 2          # excludes the claim being scored
    assert ctx["facility_claims_90d"] == 2          # case-insensitive, last 90 days
    assert ctx["facility_median_amount"] == 200.0   # all-time median of 100, 200, 500


async def test_history_for_a_new_facility(db_session: AsyncSession, roles):
    me = await _user(db_session)
    ctx = await ClaimRepository(db_session).history_context(
        user_id=me.id, medical_facility="Brand New Clinic", before=datetime.now(timezone.utc),
        exclude_claim_id=uuid.uuid4(),
    )
    assert ctx == {"claimant_claims_90d": 0, "facility_claims_90d": 0, "facility_median_amount": None}
