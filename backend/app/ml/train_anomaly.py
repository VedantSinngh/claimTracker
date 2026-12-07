"""
app/ml/train_anomaly.py
───────────────────────
Train, evaluate and save the claim anomaly model.

    python -m app.ml.train_anomaly                  # writes app/ml/artifacts/
    python -m app.ml.train_anomaly --n-train 5000 --seed 7

**Training data is synthetic.** The project has no historical claims, so
`generate_claims` simulates typical billing behaviour (lognormal amounts per
facility tier, 2–8 line items, submissions within the 90-day window, a few
claims per claimant), and injects five labelled fraud/waste patterns for
evaluation. Real deployment would retrain on the claims table: the feature
code in app/ml/anomaly.py is shared, so only the data source changes.

Training is unsupervised, the way it would be in production where fraud
labels are scarce. The forest is fitted on an unlabelled mix with ~2 %
contamination; labels are used only to *evaluate* on a held-out set: ROC-AUC,
average precision, precision/recall at the flag threshold, and recall per
anomaly pattern.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import average_precision_score, precision_score, recall_score, roc_auc_score

from app.ml.anomaly import ARTIFACT_PATH, FEATURES, FLAG_THRESHOLD, MODEL_VERSION, AnomalyScorer, build_features, to_matrix

ANOMALY_TYPES = [
    "inflated_vs_bill",       # claims 2–5× what the bill says
    "facility_outlier",       # 5–15× the facility's typical amount
    "single_item_bill",       # one huge line item, nothing else
    "claimant_burst",         # 8–20 claims from one person in 90 days
    "late_submission",        # filed at the edge of the 90-day limit
]


def _normal(rng: np.random.Generator) -> Dict[str, float]:
    tier_median = rng.choice([400.0, 1500.0, 6000.0], p=[0.5, 0.35, 0.15])
    bill_total = float(rng.lognormal(np.log(tier_median), 0.45))
    n_items = int(rng.integers(2, 9))
    weights = rng.dirichlet(np.ones(n_items) * 1.5)
    items = {f"item_{i}": bill_total * w for i, w in enumerate(weights)}
    treated = date(2026, 6, 1) - timedelta(days=int(rng.integers(0, 180)))
    return build_features(
        claim_amount=bill_total * float(rng.normal(1.0, 0.02)),
        extracted_total=bill_total,
        itemised_charges=items,
        date_of_treatment=treated,
        submitted_on=treated + timedelta(days=int(rng.gamma(2.0, 7.0))),
        claimant_claims_90d=int(rng.poisson(0.8)),
        facility_claims_90d=int(rng.poisson(12)),
        facility_median_amount=tier_median * float(rng.lognormal(0, 0.15)),
    )


def _anomaly(rng: np.random.Generator, kind: str) -> Dict[str, float]:
    f = _normal(rng)
    if kind == "inflated_vs_bill":
        f["claim_to_bill_ratio"] = float(rng.uniform(2.0, 5.0))
        f["log_claim_amount"] += float(np.log(f["claim_to_bill_ratio"]))
    elif kind == "facility_outlier":
        mult = float(rng.uniform(5.0, 15.0))
        f["amount_vs_facility_median"] = mult
        f["log_claim_amount"] += float(np.log(mult))
    elif kind == "single_item_bill":
        f["n_line_items"] = 1.0
        f["max_item_share"] = 1.0
        f["log_claim_amount"] += float(np.log(rng.uniform(3.0, 8.0)))
    elif kind == "claimant_burst":
        f["claimant_claims_90d"] = float(rng.integers(8, 21))
    elif kind == "late_submission":
        f["days_to_submit"] = float(rng.integers(80, 90))
        f["claimant_claims_90d"] = float(rng.integers(3, 7))
    return f


def generate_claims(n: int, anomaly_rate: float, seed: int) -> Tuple[List[Dict[str, float]], np.ndarray, List[str]]:
    """Return (feature rows, is_anomaly labels, anomaly type or 'normal')."""
    rng = np.random.default_rng(seed)
    rows, labels, kinds = [], [], []
    for _ in range(n):
        if rng.random() < anomaly_rate:
            kind = str(rng.choice(ANOMALY_TYPES))
            rows.append(_anomaly(rng, kind))
            labels.append(1)
            kinds.append(kind)
        else:
            rows.append(_normal(rng))
            labels.append(0)
            kinds.append("normal")
    return rows, np.asarray(labels), kinds


def train(n_train: int = 4000, seed: int = 42) -> Tuple[Dict, Dict]:
    train_rows, _, _ = generate_claims(n_train, anomaly_rate=0.02, seed=seed)
    x_train = to_matrix(train_rows)

    model = IsolationForest(n_estimators=200, max_samples=256, contamination="auto", random_state=seed)
    model.fit(x_train)

    raw_train = -model.score_samples(x_train)
    artifact = {
        "version": MODEL_VERSION,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_data": "synthetic (app/ml/train_anomaly.py)",
        "sklearn_version": sklearn.__version__,
        "features": FEATURES,
        "model": model,
        # 101 quantiles of training scores → percentile at inference time.
        "score_quantiles": np.quantile(raw_train, np.linspace(0, 1, 101)).tolist(),
        "feature_medians": np.median(x_train, axis=0).tolist(),
        "feature_iqrs": (np.quantile(x_train, 0.75, axis=0) - np.quantile(x_train, 0.25, axis=0)).tolist(),
    }
    metrics = evaluate(artifact, seed=seed + 1)
    artifact["metrics"] = metrics
    return artifact, metrics


def evaluate(artifact: Dict, *, seed: int, n: int = 3000, anomaly_rate: float = 0.05) -> Dict:
    """Held-out evaluation on fresh synthetic claims with labelled anomalies."""
    scorer = AnomalyScorer(artifact)
    rows, labels, kinds = generate_claims(n, anomaly_rate=anomaly_rate, seed=seed)
    raw = scorer.raw_scores(to_matrix(rows))
    pct = np.asarray([scorer.percentile(r) for r in raw])
    flagged = (pct >= FLAG_THRESHOLD).astype(int)
    kinds_arr = np.asarray(kinds)
    per_type = {
        kind: round(float(flagged[kinds_arr == kind].mean()), 4)
        for kind in ANOMALY_TYPES if (kinds_arr == kind).any()
    }
    return {
        "eval_claims": n,
        "eval_anomalies": int(labels.sum()),
        "roc_auc": round(float(roc_auc_score(labels, raw)), 4),
        "average_precision": round(float(average_precision_score(labels, raw)), 4),
        "flag_threshold_percentile": FLAG_THRESHOLD,
        "precision_at_threshold": round(float(precision_score(labels, flagged, zero_division=0)), 4),
        "recall_at_threshold": round(float(recall_score(labels, flagged, zero_division=0)), 4),
        "flag_rate": round(float(flagged.mean()), 4),
        "false_flag_rate_on_normal": round(float(flagged[labels == 0].mean()), 4),
        "recall_by_pattern": per_type,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n-train", type=int, default=4000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=ARTIFACT_PATH)
    args = parser.parse_args()

    import joblib

    artifact, metrics = train(args.n_train, args.seed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, args.out, compress=3)
    metrics_path = args.out.with_suffix(".metrics.json")
    metrics_path.write_text(
        json.dumps({"version": artifact["version"], "trained_at": artifact["trained_at"],
                    "training_data": artifact["training_data"], **metrics}, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(metrics, indent=2))
    print(f"\nSaved {args.out} ({args.out.stat().st_size / 1024:.0f} KB) and {metrics_path.name}")


if __name__ == "__main__":
    main()
