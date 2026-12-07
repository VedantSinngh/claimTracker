# Model card: claim anomaly score (`anomaly_v1`)

| | |
|---|---|
| **Model** | scikit-learn `IsolationForest` (200 trees, `max_samples=256`, `contamination="auto"`) |
| **Code** | `app/ml/anomaly.py` (features, scoring, explanations); `app/ml/train_anomaly.py` (training and evaluation) |
| **Artefact** | `app/ml/artifacts/anomaly_v1.joblib` (641 KB) + `anomaly_v1.metrics.json` |
| **Output** | Percentile of the claim's anomaly score among training claims (0–1). Flagged at ≥ 0.95. |
| **Used by** | Reviewers and admins, on the review queue and the claim page |

## Intended use

The model answers one question for a reviewer: *is this claim's billing
pattern unusual for this facility and claimant?* It complements the
validator chain, which checks policy rules (exclusions, amount vs bill, form
consistency) but has no notion of "normal".

**It is a signal, not a decision.**
- The score never enters the validator chain.
- It cannot reject a claim or move a claim between statuses.
- If the model is missing or errors, the pipeline runs exactly as before.

`tests/integration/test_claim_pipeline.py::test_anomaly_failure_never_changes_the_decision`
pins this behaviour.

**Not for:** automated denials, scoring people, or any use where the
claimant cannot have a human review the outcome.

## Features

Computed per claim in `build_features`. Missing inputs fall back to neutral
values, so an extraction gap never makes a claim look suspicious by itself.

| Feature | Meaning |
|---|---|
| `log_claim_amount` | log(1 + claimed amount) |
| `claim_to_bill_ratio` | claimed amount ÷ bill total from extraction |
| `amount_vs_facility_median` | claimed amount ÷ median claim at this facility |
| `n_line_items` | positive itemised charges on the bill |
| `max_item_share` | largest line item ÷ items total |
| `days_to_submit` | days from treatment to submission (the policy allows 90) |
| `claimant_claims_90d` | the claimant's other claims in the last 90 days |
| `facility_claims_90d` | other claims from this facility in the last 90 days |

The model uses no names, addresses, diagnoses or demographics. Patient
identity matters only as a per-claimant claim count.

## Explanations

For flagged claims, the top features (up to 3) with a robust z-score
(median and IQR from the training data) of |z| ≥ 2 are shown as plain-English
reasons, for example "Claimed amount is well above the bill total". They are
stored with the score in `decisions.anomaly_details`, together with the
model version and the feature values. That makes every score reproducible.

## Training data

**Synthetic.** The project has no historical claims to learn from, so
`train_anomaly.py` simulates typical billing:
- lognormal amounts per facility tier;
- 2–8 line items;
- submission delays within the filing window;
- Poisson claim counts.

It also injects five labelled patterns: inflated vs bill, facility outlier,
single-item bill, claimant burst, and late submission.

Training is unsupervised on an unlabelled mix with about 2 % anomalies, as it
would be in production where fraud labels are scarce. Labels are used only
for evaluation.

## Evaluation

Held-out set: 3,000 fresh synthetic claims, 159 injected anomalies (seed 43).

| Metric | Value |
|---|---|
| ROC-AUC | 0.992 |
| Average precision | 0.871 |
| Recall at the flag threshold | 0.962 |
| Precision at the flag threshold | 0.615 |
| Normal claims flagged | 3.4 % |

Recall by pattern:

| Pattern | Recall |
|---|---|
| inflated vs bill | 1.00 |
| facility outlier | 1.00 |
| late submission | 1.00 |
| claimant burst | 0.94 |
| single-item bill | 0.89 |

Reproduce with `python -m app.ml.train_anomaly`.

## Limitations

- **The numbers are optimistic.** Injected anomalies come from the same
  simulator as the normal claims and differ from them by construction. Real
  fraud is subtler, so expect lower recall on real data.
- **Cold start.** With few claims at a facility, the facility median and
  claim counts are noisy, and the features fall back to neutral values.
- **Precision is about 0.6 at the threshold**, so a flag means "look
  closer", not "fraud". The UI copy says so.
- **Version coupling.** The artefact must be loaded with the pinned
  scikit-learn and joblib versions (`requirements.txt`). Retrain after
  bumping either.

## Retraining with real data

The feature code is shared between training and inference. To retrain on
real data, replace `generate_claims` with a query over the `claims`,
`extracted_fields` and `decisions` tables, keep a reviewer-labelled
hold-out to evaluate on, and bump `MODEL_VERSION` (for example `anomaly_v2`).
Old scores keep their version in `anomaly_details`, so past flags stay
auditable.
