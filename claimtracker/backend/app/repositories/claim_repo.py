"""
app/repositories/claim_repo.py
───────────────────────────────
ClaimRepository — paginated list, status filter, user filter, eager loading.
"""
from datetime import datetime, timedelta
from typing import List, Optional, Tuple
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.claim import Claim, ClaimDocument, ExtractedFields
from app.repositories.base import BaseRepository


class ClaimRepository(BaseRepository[Claim]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(Claim, session)

    async def get_with_details(self, claim_id: UUID) -> Optional[Claim]:
        """Load claim with all relationships for the detail endpoint."""
        result = await self._session.execute(
            select(Claim)
            .where(Claim.id == claim_id)
            .options(
                selectinload(Claim.documents),
                selectinload(Claim.extracted_fields),
                selectinload(Claim.decisions),
                selectinload(Claim.reviews),
            )
        )
        return result.scalar_one_or_none()

    async def list_claims(
        self,
        *,
        user_id: Optional[UUID] = None,
        status: Optional[str] = None,
        skip: int = 0,
        limit: int = 20,
    ) -> Tuple[List[Claim], int]:
        """Return (claims, total_count) with optional filters."""
        # extracted_fields is eager-loaded because ClaimResponse serialises it.
        # Without it, Pydantic touches a lazy relationship during response
        # validation and every GET /claims fails with MissingGreenlet.
        query = select(Claim).options(
            selectinload(Claim.documents),
            selectinload(Claim.decisions),
            selectinload(Claim.extracted_fields),
        )
        count_query = select(func.count()).select_from(Claim)

        if user_id is not None:
            query = query.where(Claim.user_id == user_id)
            count_query = count_query.where(Claim.user_id == user_id)
        if status is not None:
            query = query.where(Claim.status == status)
            count_query = count_query.where(Claim.status == status)

        query = query.order_by(Claim.created_at.desc()).offset(skip).limit(limit)

        results = await self._session.execute(query)
        count_result = await self._session.execute(count_query)
        return list(results.scalars().all()), count_result.scalar_one()

    async def history_context(
        self,
        *,
        user_id: UUID,
        medical_facility: str,
        before: datetime,
        exclude_claim_id: UUID,
        days: int = 90,
    ) -> dict:
        """
        Recent-history features for the anomaly score: how many claims this
        claimant and this facility had in the last `days` days, and the
        facility's median claim amount (over all time, for a stable baseline).
        """
        since = before - timedelta(days=days)
        others = Claim.id != exclude_claim_id
        claimant = await self._session.scalar(
            select(func.count(Claim.id)).where(
                Claim.user_id == user_id, Claim.created_at >= since, Claim.created_at < before, others
            )
        )
        facility_recent = await self._session.scalar(
            select(func.count(Claim.id)).where(
                func.lower(Claim.medical_facility) == medical_facility.lower(),
                Claim.created_at >= since, Claim.created_at < before, others,
            )
        )
        amounts = (
            await self._session.execute(
                select(Claim.claim_amount).where(
                    func.lower(Claim.medical_facility) == medical_facility.lower(), others
                )
            )
        ).scalars().all()
        ordered = sorted(float(a) for a in amounts)
        median = None
        if ordered:
            mid = len(ordered) // 2
            median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
        return {
            "claimant_claims_90d": int(claimant or 0),
            "facility_claims_90d": int(facility_recent or 0),
            "facility_median_amount": median,
        }

    async def update_status(self, claim_id: UUID, status: str, confidence: Optional[float] = None) -> Optional[Claim]:
        claim = await self.get_by_id(claim_id)
        if claim is None:
            return None
        claim.status = status  # type: ignore[assignment]
        if confidence is not None:
            claim.confidence_score = confidence  # type: ignore[assignment]
        await self._session.flush()
        return claim

    async def add_document(self, doc: ClaimDocument) -> ClaimDocument:
        self._session.add(doc)
        await self._session.flush()
        return doc

    async def set_extracted_fields(self, fields: ExtractedFields) -> ExtractedFields:
        self._session.add(fields)
        await self._session.flush()
        return fields
