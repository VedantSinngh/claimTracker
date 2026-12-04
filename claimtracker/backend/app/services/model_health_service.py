"""
app/services/model_health_service.py
─────────────────────────────────────
Model monitoring and drift indicators for the decision pipeline.

The question this answers in production is "is the AI still behaving the way
it did when we trusted it?", without needing a labelled dataset:

* **Confidence drift.** PSI (Population Stability Index) of the LLM confidence
  distribution in the current window against a baseline window. A shift
  usually means the inputs changed (new hospitals, new bill formats) or the
  model/prompt did.
* **Outcome-mix drift.** PSI over the ACCEPTED / REJECTED / NEEDS_REVIEW
  shares.
* **Human agreement.** Reviewers see AI decisions; how often they *reverse*
  an automatic ACCEPTED/REJECTED is a live precision proxy. That is the
  closest thing to ground truth a claims system gets for free.
* **Who decides.** Which validator ended the chain. A jump in
  `exclusion_check` rejections, say, points at a seeding or matcher change.
* **Latency.** p50/p95 per pipeline stage, from the timings the pipeline
  writes to the AI_DECISION audit row.
* **By prompt version.** Volume, confidence and override rate per
  prompt/model, so a `decision_v2.txt` rollout can be compared with v1.

The pure functions at the top take pandas objects and are unit-tested
directly; `ModelHealthService` only loads rows and assembles the report.

PSI interpretation (industry convention, e.g. credit-risk model monitoring):
< 0.10 stable · 0.10–0.25 moderate shift · > 0.25 significant shift.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.repositories.monitoring_repo import MonitoringRepository

logger = get_logger(__name__)
settings = get_settings()

OUTCOMES: Sequence[str] = ("ACCEPTED", "REJECTED", "NEEDS_REVIEW")
AUTO_OUTCOMES: Sequence[str] = ("ACCEPTED", "REJECTED")
CONFIDENCE_BINS = np.linspace(0.0, 1.0, 11)  # ten 0.1-wide bins

#: Below this many observations per window, drift numbers are noise.
MIN_SAMPLES_FOR_DRIFT = 20
PSI_MODERATE = 0.10
PSI_SIGNIFICANT = 0.25
#: Reviewers reversing more than this share of auto-decisions raises an alert.
OVERRIDE_ALERT_RATE = 0.15
PIPELINE_ERROR_ALERT_RATE = 0.05

_EPS = 1e-4  # floor for empty bins so ln() stays finite


# ── Pure metric functions ─────────────────────────────────────────────────────

def _psi_from_proportions(expected: np.ndarray, actual: np.ndarray) -> float:
    expected = np.clip(expected, _EPS, None)
    actual = np.clip(actual, _EPS, None)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def population_stability_index(
    baseline: Iterable[float],
    current: Iterable[float],
    bins: np.ndarray = CONFIDENCE_BINS,
) -> Optional[float]:
    """PSI of a numeric distribution over fixed bins; None if either side is empty."""
    b = np.asarray([x for x in baseline if x is not None and not np.isnan(x)], dtype=float)
    c = np.asarray([x for x in current if x is not None and not np.isnan(x)], dtype=float)
    if b.size == 0 or c.size == 0:
        return None
    b_counts, _ = np.histogram(np.clip(b, bins[0], bins[-1]), bins=bins)
    c_counts, _ = np.histogram(np.clip(c, bins[0], bins[-1]), bins=bins)
    return _psi_from_proportions(b_counts / b.size, c_counts / c.size)


def categorical_psi(
    baseline: Iterable[str], current: Iterable[str], categories: Sequence[str] = OUTCOMES
) -> Optional[float]:
    """PSI over category shares (e.g. the outcome mix)."""
    b = pd.Series(list(baseline), dtype="object")
    c = pd.Series(list(current), dtype="object")
    if b.empty or c.empty:
        return None
    b_share = b.value_counts(normalize=True).reindex(categories, fill_value=0.0).to_numpy()
    c_share = c.value_counts(normalize=True).reindex(categories, fill_value=0.0).to_numpy()
    return _psi_from_proportions(b_share, c_share)


def psi_level(psi: Optional[float], n_baseline: int, n_current: int) -> str:
    if psi is None or min(n_baseline, n_current) < MIN_SAMPLES_FOR_DRIFT:
        return "insufficient_data"
    if psi < PSI_MODERATE:
        return "stable"
    if psi < PSI_SIGNIFICANT:
        return "moderate"
    return "significant"


def deciding_validator(validator_trace: Any) -> Optional[str]:
    """The pipeline stores the chain as [{"validator": name, ...}, ...]; the last one decided."""
    if isinstance(validator_trace, list) and validator_trace:
        last = validator_trace[-1]
        if isinstance(last, dict):
            return last.get("validator")
    return None


def human_agreement(decisions: pd.DataFrame, reviews: pd.DataFrame) -> Dict[str, Any]:
    """
    Compare each claim's AI outcome with the reviewer's final status.

    Only the latest review per claim counts. Auto-decisions (ACCEPTED /
    REJECTED) that a reviewer changed are *overrides*; NEEDS_REVIEW claims a
    reviewer resolved are tallied separately — routing those to a human was
    the system working as designed, not a disagreement.
    """
    empty = {
        "reviewed_auto_decisions": 0,
        "overrides": 0,
        "override_rate": None,
        "agreement_rate": None,
        "needs_review_resolved": {},
        "confusion": [],
    }
    if decisions.empty or reviews.empty:
        return empty

    latest_ai = (
        decisions.sort_values("decided_at").groupby("claim_id", as_index=False).last()
        [["claim_id", "outcome"]]
        .rename(columns={"outcome": "ai_outcome"})
    )
    latest_review = (
        reviews.sort_values("reviewed_at").groupby("claim_id", as_index=False).last()
        [["claim_id", "new_status"]]
        .rename(columns={"new_status": "final_status"})
    )
    joined = latest_ai.merge(latest_review, on="claim_id", how="inner")
    if joined.empty:
        return empty

    auto = joined[joined["ai_outcome"].isin(AUTO_OUTCOMES)]
    overrides = int((auto["ai_outcome"] != auto["final_status"]).sum())
    resolved = joined[joined["ai_outcome"] == "NEEDS_REVIEW"]["final_status"].value_counts()
    confusion = (
        joined.groupby(["ai_outcome", "final_status"]).size().reset_index(name="count")
    )
    n_auto = int(len(auto))
    return {
        "reviewed_auto_decisions": n_auto,
        "overrides": overrides,
        "override_rate": round(overrides / n_auto, 4) if n_auto else None,
        "agreement_rate": round(1 - overrides / n_auto, 4) if n_auto else None,
        "needs_review_resolved": {k: int(v) for k, v in resolved.items()},
        "confusion": confusion.to_dict(orient="records"),
    }


def latency_percentiles(events: pd.DataFrame) -> List[Dict[str, Any]]:
    """p50/p95 per stage from `payload.stage_timings_ms` on AI_DECISION rows."""
    if events.empty:
        return []
    timings = [
        p.get("stage_timings_ms")
        for p in events.loc[events["action"] == "AI_DECISION", "payload"]
        if isinstance(p, dict) and isinstance(p.get("stage_timings_ms"), dict)
    ]
    if not timings:
        return []
    frame = pd.DataFrame(timings)
    out = []
    for stage in frame.columns:
        values = pd.to_numeric(frame[stage], errors="coerce").dropna()
        if values.empty:
            continue
        out.append(
            {
                "stage": stage,
                "n": int(values.size),
                "p50_ms": round(float(values.quantile(0.50)), 1),
                "p95_ms": round(float(values.quantile(0.95)), 1),
            }
        )
    # Total first, then slowest stages first: the order a reader scans in.
    return sorted(out, key=lambda r: (r["stage"] != "total", -r["p50_ms"]))


def _confidence_summary(conf: pd.Series) -> Dict[str, Any]:
    conf = conf.dropna()
    if conf.empty:
        return {"n": 0, "mean": None, "median": None, "p10": None}
    return {
        "n": int(conf.size),
        "mean": round(float(conf.mean()), 4),
        "median": round(float(conf.median()), 4),
        "p10": round(float(conf.quantile(0.10)), 4),
    }


def _shares(series: pd.Series) -> Dict[str, float]:
    if series.empty:
        return {k: 0.0 for k in OUTCOMES}
    shares = series.value_counts(normalize=True).reindex(list(OUTCOMES), fill_value=0.0)
    return {k: round(float(v), 4) for k, v in shares.items()}


# ── Service ───────────────────────────────────────────────────────────────────

class ModelHealthService:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = MonitoringRepository(session)

    async def report(
        self,
        *,
        window_days: int = 7,
        baseline_days: int = 28,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        now = now or datetime.now(timezone.utc)
        window_start = now - timedelta(days=window_days)
        baseline_start = window_start - timedelta(days=baseline_days)

        decisions = pd.DataFrame(
            await self._repo.decisions_since(baseline_start),
            columns=[
                "claim_id", "outcome", "confidence_score", "prompt_version",
                "model_name", "retrieved_chunks", "decided_at",
            ],
        )
        reviews = pd.DataFrame(
            await self._repo.reviews_since(baseline_start),
            columns=["claim_id", "outcome", "previous_status", "new_status", "reviewed_at"],
        )
        events = pd.DataFrame(
            await self._repo.pipeline_events_since(baseline_start),
            columns=["claim_id", "action", "payload", "logged_at"],
        )

        # SQLite returns naive datetimes; treat everything as UTC.
        for frame, col in ((decisions, "decided_at"), (reviews, "reviewed_at"), (events, "logged_at")):
            frame[col] = pd.to_datetime(frame[col], utc=True)
        decisions["confidence_score"] = pd.to_numeric(decisions["confidence_score"], errors="coerce")

        ws = pd.Timestamp(window_start)
        cur = decisions[decisions["decided_at"] >= ws]
        base = decisions[decisions["decided_at"] < ws]
        cur_events = events[events["logged_at"] >= ws]

        conf_psi = population_stability_index(
            base["confidence_score"].dropna(), cur["confidence_score"].dropna()
        )
        mix_psi = categorical_psi(base["outcome"], cur["outcome"])
        n_conf_base = int(base["confidence_score"].notna().sum())
        n_conf_cur = int(cur["confidence_score"].notna().sum())

        drift = [
            {
                "metric": "confidence_distribution",
                "psi": None if conf_psi is None else round(conf_psi, 4),
                "level": psi_level(conf_psi, n_conf_base, n_conf_cur),
            },
            {
                "metric": "outcome_mix",
                "psi": None if mix_psi is None else round(mix_psi, 4),
                "level": psi_level(mix_psi, len(base), len(cur)),
            },
        ]

        histogram = []
        cur_hist, _ = np.histogram(cur["confidence_score"].dropna(), bins=CONFIDENCE_BINS)
        base_hist, _ = np.histogram(base["confidence_score"].dropna(), bins=CONFIDENCE_BINS)
        for i in range(len(CONFIDENCE_BINS) - 1):
            histogram.append(
                {
                    "bin": f"{CONFIDENCE_BINS[i]:.1f}–{CONFIDENCE_BINS[i + 1]:.1f}",
                    "current": int(cur_hist[i]),
                    "baseline": int(base_hist[i]),
                }
            )

        n_cur = len(cur)
        n_errors = int((cur_events["action"] == "PIPELINE_ERROR").sum())
        automation = {
            "decisions": n_cur,
            "auto_decision_rate": round(float(cur["outcome"].isin(AUTO_OUTCOMES).mean()), 4) if n_cur else None,
            "needs_review_rate": round(float((cur["outcome"] == "NEEDS_REVIEW").mean()), 4) if n_cur else None,
            "below_threshold_rate": (
                round(float((cur["confidence_score"].dropna() < settings.CONFIDENCE_THRESHOLD).mean()), 4)
                if n_conf_cur else None
            ),
            "pipeline_errors": n_errors,
            "pipeline_error_rate": round(n_errors / (n_cur + n_errors), 4) if (n_cur + n_errors) else None,
        }

        decided_by: List[Dict[str, Any]] = []
        if n_cur:
            by = cur.assign(validator=cur["retrieved_chunks"].map(deciding_validator))
            counts = by.fillna({"validator": "unknown"}).groupby(["validator", "outcome"]).size().reset_index(name="count")
            counts["share"] = (counts["count"] / n_cur).round(4)
            decided_by = counts.sort_values("count", ascending=False).to_dict(orient="records")

        # Agreement is about decisions made *in the current window* (reviews
        # may land later); the baseline rate is alongside for comparison.
        agreement = human_agreement(cur, reviews)
        agreement["baseline_override_rate"] = human_agreement(base, reviews)["override_rate"]

        by_prompt: List[Dict[str, Any]] = []
        if not decisions.empty:
            grouped = decisions.fillna({"prompt_version": "deterministic", "model_name": "-"}).groupby(
                ["prompt_version", "model_name"]
            )
            for (pv, model), grp in grouped:
                pv_agreement = human_agreement(grp, reviews)
                by_prompt.append(
                    {
                        "prompt_version": pv,
                        "model_name": model,
                        "decisions": int(len(grp)),
                        "mean_confidence": (
                            round(float(grp["confidence_score"].mean()), 4)
                            if grp["confidence_score"].notna().any() else None
                        ),
                        "override_rate": pv_agreement["override_rate"],
                    }
                )

        weekly: List[Dict[str, Any]] = []
        if not decisions.empty:
            wk = decisions.assign(
                week_start=decisions["decided_at"].dt.tz_localize(None).dt.to_period("W-SUN").dt.start_time
            )
            for week, grp in wk.groupby("week_start"):
                shares = _shares(grp["outcome"])
                weekly.append(
                    {
                        "week_start": week.date().isoformat(),
                        "decisions": int(len(grp)),
                        "mean_confidence": (
                            round(float(grp["confidence_score"].mean()), 4)
                            if grp["confidence_score"].notna().any() else None
                        ),
                        "accepted_rate": shares["ACCEPTED"],
                        "rejected_rate": shares["REJECTED"],
                        "needs_review_rate": shares["NEEDS_REVIEW"],
                    }
                )

        alerts = self._alerts(drift, agreement, automation)

        report = {
            "generated_at": now.isoformat(),
            "window_days": window_days,
            "baseline_days": baseline_days,
            "volume": {"current": n_cur, "baseline": int(len(base))},
            "outcome_mix": {"current": _shares(cur["outcome"]), "baseline": _shares(base["outcome"])},
            "confidence": {
                "threshold": settings.CONFIDENCE_THRESHOLD,
                "current": _confidence_summary(cur["confidence_score"]),
                "baseline": _confidence_summary(base["confidence_score"]),
                "histogram": histogram,
            },
            "drift": drift,
            "automation": automation,
            "human_agreement": agreement,
            "decided_by": decided_by,
            "by_prompt_version": by_prompt,
            "weekly": weekly,
            "latency": latency_percentiles(cur_events),
            "alerts": alerts,
        }
        logger.info(
            "model_health_report",
            decisions=n_cur,
            confidence_psi=drift[0]["psi"],
            override_rate=agreement["override_rate"],
            alerts=len(alerts),
        )
        return report

    @staticmethod
    def _alerts(
        drift: List[Dict[str, Any]], agreement: Dict[str, Any], automation: Dict[str, Any]
    ) -> List[Dict[str, str]]:
        alerts: List[Dict[str, str]] = []
        for d in drift:
            if d["level"] in ("moderate", "significant"):
                alerts.append(
                    {
                        "severity": "high" if d["level"] == "significant" else "medium",
                        "message": f"{d['metric'].replace('_', ' ').capitalize()} shifted "
                        f"vs baseline (PSI {d['psi']:.2f}, {d['level']}).",
                    }
                )
        rate = agreement.get("override_rate")
        if rate is not None and agreement["reviewed_auto_decisions"] >= 10 and rate > OVERRIDE_ALERT_RATE:
            alerts.append(
                {
                    "severity": "high",
                    "message": f"Reviewers reversed {rate:.0%} of automatic decisions "
                    f"(alert above {OVERRIDE_ALERT_RATE:.0%}).",
                }
            )
        err = automation.get("pipeline_error_rate")
        if err is not None and err > PIPELINE_ERROR_ALERT_RATE:
            alerts.append(
                {
                    "severity": "medium",
                    "message": f"{err:.0%} of pipeline runs failed and fell back to manual review.",
                }
            )
        return alerts
