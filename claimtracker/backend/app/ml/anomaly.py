"""
app/ml/anomaly.py
─────────────────
Claim anomaly score: an IsolationForest over billing-pattern features.

It answers a question the validator chain does not: "is this claim *unusual*
for this facility and claimant?" Inflated amounts relative to the facility's
norm, a burst of claims from one person, a bill made of one giant line item,
or a submission just before the 90-day filing limit are all patterns a fraud
reviewer looks for, and none of them is an exclusion or a form mismatch.

Design rules (they mirror the LLM fail-safes in docs/RESPONSIBLE_AI.md):

* **Signal, never decision.** The score is stored next to the decision and
  shown to reviewers. It does not feed the validator chain, cannot reject a
  claim, and cannot move one out of NEEDS_REVIEW.
* **Explainable.** Every flagged score lists the features that pushed it,
  as robust z-scores (median/IQR against the training data) with plain-English
  reasons, so a reviewer can check the claim rather than trust a number.
* **Versioned.** The artefact carries its version, training date, feature
  list and evaluation metrics; the version is stored with every score.
* **Fails open.** Missing artefact or any scoring error → no score, and the
  pipeline carries on exactly as before.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from app.core.logging import get_logger

logger = get_logger(__name__)

MODEL_VERSION = "anomaly_v1"
ARTIFACT_PATH = Path(__file__).resolve().parent / "artifacts" / f"{MODEL_VERSION}.joblib"

#: Order matters: it is the column order the model was trained on.
FEATURES: List[str] = [
    "log_claim_amount",
    "claim_to_bill_ratio",
    "amount_vs_facility_median",
    "n_line_items",
    "max_item_share",
    "days_to_submit",
    "claimant_claims_90d",
    "facility_claims_90d",
]

#: Scores at or above this percentile of the training distribution are flagged.
FLAG_THRESHOLD = 0.95
#: |robust z| above this counts as a reason worth showing.
REASON_Z = 2.0

_REASONS = {
    "log_claim_amount": ("Claim amount is unusually high", "Claim amount is unusually low"),
    "claim_to_bill_ratio": ("Claimed amount is well above the bill total", "Claimed amount is well below the bill total"),
    "amount_vs_facility_median": ("Amount is far above this facility's typical claim", "Amount is far below this facility's typical claim"),
    "n_line_items": ("Bill has an unusually large number of line items", "Bill has unusually few line items"),
    "max_item_share": ("One line item makes up almost the whole bill", "Charges are unusually evenly spread"),
    "days_to_submit": ("Submitted unusually late after treatment", "Submitted unusually soon after treatment"),
    "claimant_claims_90d": ("Claimant has filed many claims in the last 90 days", "Claimant has filed unusually few claims"),
    "facility_claims_90d": ("Unusually many recent claims from this facility", "Facility rarely appears in claims"),
}


# ── Features ──────────────────────────────────────────────────────────────────

def build_features(
    *,
    claim_amount: float,
    extracted_total: Optional[float],
    itemised_charges: Optional[Dict[str, Any]],
    date_of_treatment: Optional[date],
    submitted_on: date,
    claimant_claims_90d: int,
    facility_claims_90d: int,
    facility_median_amount: Optional[float],
) -> Dict[str, float]:
    """
    Turn one claim plus its history context into the model's feature dict.
    Missing inputs fall back to the *neutral* value (ratio 1, zero delay), so
    a gap in extraction never makes a claim look suspicious on its own.
    """
    amount = max(float(claim_amount or 0.0), 0.0)
    charges = [
        float(v) for v in (itemised_charges or {}).values()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
    ]
    items_total = sum(charges)
    total = float(extracted_total) if extracted_total else items_total

    days = (submitted_on - date_of_treatment).days if date_of_treatment else 0
    return {
        "log_claim_amount": math.log1p(amount),
        "claim_to_bill_ratio": amount / total if total > 0 else 1.0,
        "amount_vs_facility_median": (
            amount / facility_median_amount if facility_median_amount and facility_median_amount > 0 else 1.0
        ),
        "n_line_items": float(len(charges)) if charges else 1.0,
        "max_item_share": max(charges) / items_total if items_total > 0 else 1.0,
        "days_to_submit": float(max(days, 0)),
        "claimant_claims_90d": float(max(claimant_claims_90d, 0)),
        "facility_claims_90d": float(max(facility_claims_90d, 0)),
    }


def to_matrix(rows: List[Dict[str, float]]) -> np.ndarray:
    return np.asarray([[r[f] for f in FEATURES] for r in rows], dtype=float)


# ── Scoring ───────────────────────────────────────────────────────────────────

@dataclass
class AnomalyResult:
    score: float                 # 0–1: percentile among training claims
    flagged: bool
    model_version: str
    reasons: List[Dict[str, Any]] = field(default_factory=list)
    features: Dict[str, float] = field(default_factory=dict)

    def to_details(self) -> Dict[str, Any]:
        return {
            "model_version": self.model_version,
            "flagged": self.flagged,
            "threshold": FLAG_THRESHOLD,
            "reasons": self.reasons,
            "features": {k: round(v, 4) for k, v in self.features.items()},
        }


class AnomalyScorer:
    """Wraps the trained artefact: model + score quantiles + robust stats."""

    def __init__(self, artifact: Dict[str, Any]) -> None:
        if artifact.get("features") != FEATURES:
            raise ValueError("artefact feature list does not match FEATURES")
        self._model = artifact["model"]
        self._quantiles = np.asarray(artifact["score_quantiles"], dtype=float)
        self._medians = np.asarray(artifact["feature_medians"], dtype=float)
        self._iqrs = np.where(
            np.asarray(artifact["feature_iqrs"], dtype=float) > 0,
            np.asarray(artifact["feature_iqrs"], dtype=float),
            1.0,
        )
        self.version: str = artifact.get("version", MODEL_VERSION)

    def raw_scores(self, matrix: np.ndarray) -> np.ndarray:
        # score_samples: higher = more normal. Negate so higher = more anomalous.
        return -self._model.score_samples(matrix)

    def percentile(self, raw: float) -> float:
        """Position of a raw score within the training distribution, 0–1."""
        grid = np.linspace(0.0, 1.0, len(self._quantiles))
        return float(np.interp(raw, self._quantiles, grid, left=0.0, right=1.0))

    def explain(self, features: Dict[str, float]) -> List[Dict[str, Any]]:
        x = np.asarray([features[f] for f in FEATURES], dtype=float)
        z = (x - self._medians) / self._iqrs
        reasons = []
        for i in np.argsort(-np.abs(z)):
            if abs(z[i]) < REASON_Z or len(reasons) == 3:
                break
            name = FEATURES[i]
            high, low = _REASONS[name]
            reasons.append(
                {"feature": name, "z": round(float(z[i]), 2), "message": high if z[i] > 0 else low}
            )
        return reasons

    def score(self, features: Dict[str, float]) -> AnomalyResult:
        raw = float(self.raw_scores(to_matrix([features]))[0])
        pct = round(self.percentile(raw), 4)
        flagged = pct >= FLAG_THRESHOLD
        return AnomalyResult(
            score=pct,
            flagged=flagged,
            model_version=self.version,
            # Reasons are useful context even below the threshold, but a
            # typical claim should not arrive with a list of "concerns".
            reasons=self.explain(features) if flagged else [],
            features=features,
        )


_scorer: Optional[AnomalyScorer] = None
_load_attempted = False


def get_scorer(path: Path = ARTIFACT_PATH) -> Optional[AnomalyScorer]:
    """Process-wide lazy singleton. Returns None if the artefact is unusable."""
    global _scorer, _load_attempted
    if _scorer is not None or _load_attempted:
        return _scorer
    _load_attempted = True
    try:
        import joblib

        _scorer = AnomalyScorer(joblib.load(path))
        logger.info("anomaly_model_loaded", version=_scorer.version, path=str(path))
    except FileNotFoundError:
        logger.warning("anomaly_model_missing", path=str(path))
    except Exception as exc:  # noqa: BLE001 — fail open, never break the pipeline
        logger.error("anomaly_model_load_failed", path=str(path), error=str(exc))
    return _scorer


def score_claim(features: Dict[str, float]) -> Optional[AnomalyResult]:
    """Score one claim; None if no model is available or scoring fails."""
    scorer = get_scorer()
    if scorer is None:
        return None
    try:
        return scorer.score(features)
    except Exception as exc:  # noqa: BLE001
        logger.error("anomaly_scoring_failed", error=str(exc))
        return None
