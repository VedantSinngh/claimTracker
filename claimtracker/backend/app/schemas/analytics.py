"""
app/schemas/analytics.py
─────────────────────────
"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class AnalyticsSummaryResponse(BaseModel):
    approval_rejection_by_month: List[Dict[str, Any]]
    top_rejection_reasons: List[Dict[str, Any]]
    avg_processing_time_by_status: List[Dict[str, Any]]
    claims_per_user: List[Dict[str, Any]]


# ── Model health (monitoring + drift) ─────────────────────────────────────────

class DriftMetric(BaseModel):
    metric: str
    psi: Optional[float]
    #: stable | moderate | significant | insufficient_data
    level: str


class ConfidenceStats(BaseModel):
    n: int
    mean: Optional[float]
    median: Optional[float]
    p10: Optional[float]


class ConfidenceBin(BaseModel):
    bin: str
    current: int
    baseline: int


class ConfidenceReport(BaseModel):
    threshold: float
    current: ConfidenceStats
    baseline: ConfidenceStats
    histogram: List[ConfidenceBin]


class AutomationStats(BaseModel):
    decisions: int
    auto_decision_rate: Optional[float]
    needs_review_rate: Optional[float]
    below_threshold_rate: Optional[float]
    pipeline_errors: int
    pipeline_error_rate: Optional[float]


class HumanAgreement(BaseModel):
    reviewed_auto_decisions: int
    overrides: int
    override_rate: Optional[float]
    #: Same rate over decisions made in the baseline window, for comparison.
    baseline_override_rate: Optional[float] = None
    agreement_rate: Optional[float]
    needs_review_resolved: Dict[str, int]
    confusion: List[Dict[str, Any]]


class StageLatency(BaseModel):
    stage: str
    n: int
    p50_ms: float
    p95_ms: float


class HealthAlert(BaseModel):
    severity: str
    message: str


class ModelHealthResponse(BaseModel):
    generated_at: str
    window_days: int
    baseline_days: int
    volume: Dict[str, int]
    outcome_mix: Dict[str, Dict[str, float]]
    confidence: ConfidenceReport
    drift: List[DriftMetric]
    automation: AutomationStats
    human_agreement: HumanAgreement
    decided_by: List[Dict[str, Any]]
    by_prompt_version: List[Dict[str, Any]]
    weekly: List[Dict[str, Any]]
    latency: List[StageLatency]
    alerts: List[HealthAlert]
