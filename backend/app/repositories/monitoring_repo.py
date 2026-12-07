"""
app/repositories/monitoring_repo.py
────────────────────────────────────
Read-only queries feeding the model-health service.

Deliberately portable ORM selects (no DATE_TRUNC / FILTER / window functions):
the aggregation happens in pandas, so the same code runs on the SQLite test
database and on Postgres, and every metric is unit-testable.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_log import AuditLog
from app.models.decision import Decision
from app.models.review import Review


class MonitoringRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def decisions_since(self, since: datetime) -> List[Dict[str, Any]]:
        rows = await self._session.execute(
            select(
                Decision.claim_id,
                Decision.outcome,
                Decision.confidence_score,
                Decision.prompt_version,
                Decision.model_name,
                Decision.retrieved_chunks,
                Decision.decided_at,
            ).where(Decision.decided_at >= since)
        )
        return [dict(r._mapping) for r in rows]

    async def reviews_since(self, since: datetime) -> List[Dict[str, Any]]:
        rows = await self._session.execute(
            select(
                Review.claim_id,
                Review.outcome,
                Review.previous_status,
                Review.new_status,
                Review.reviewed_at,
            ).where(Review.reviewed_at >= since)
        )
        return [dict(r._mapping) for r in rows]

    async def pipeline_events_since(self, since: datetime) -> List[Dict[str, Any]]:
        """AI_DECISION and PIPELINE_ERROR audit rows (payload carries timings)."""
        rows = await self._session.execute(
            select(AuditLog.claim_id, AuditLog.action, AuditLog.payload, AuditLog.logged_at).where(
                AuditLog.logged_at >= since,
                AuditLog.action.in_(("AI_DECISION", "PIPELINE_ERROR")),
            )
        )
        return [dict(r._mapping) for r in rows]
