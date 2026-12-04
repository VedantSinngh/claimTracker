"""
app/api/analytics.py
─────────────────────
Analytics summary endpoint backed by analytics.sql queries.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_db, require_admin, require_reviewer, CurrentUser
from app.schemas.analytics import AnalyticsSummaryResponse, ModelHealthResponse
from app.services.analytics_service import AnalyticsService
from app.services.model_health_service import ModelHealthService

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/summary", response_model=AnalyticsSummaryResponse)
async def analytics_summary(
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_admin),
):
    """Return aggregated analytics data for the admin dashboard."""
    svc = AnalyticsService(db)
    return await svc.get_summary()


@router.get("/model-health", response_model=ModelHealthResponse)
async def model_health(
    window_days: int = Query(7, ge=1, le=90, description="Current window, in days"),
    baseline_days: int = Query(28, ge=1, le=365, description="Baseline window before it"),
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_reviewer),
):
    """
    Model monitoring: confidence and outcome-mix drift (PSI), reviewer
    override rate, deciding-validator mix, per-stage latency and alerts.
    Reviewers can read it too: they are the ones who notice a model drifting.
    """
    return await ModelHealthService(db).report(
        window_days=window_days, baseline_days=baseline_days
    )
