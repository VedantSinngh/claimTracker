"""
tests/unit/test_anomaly_model.py
─────────────────────────────────
The IsolationForest anomaly score: features, scoring, explanations, the
fail-open loader and the trainer's evaluation.
"""
from datetime import date

import numpy as np
import pytest

import app.ml.anomaly as anomaly
from app.ml.anomaly import FEATURES, AnomalyScorer, build_features, get_scorer
from app.ml.train_anomaly import ANOMALY_TYPES, generate_claims, train

TODAY = date(2026, 6, 1)


def _typical(**overrides):
    base = dict(
        claim_amount=1500.0,
        extracted_total=1500.0,
        itemised_charges={"Consultation": 300.0, "Imaging": 700.0, "Lab": 250.0, "Medication": 250.0},
        date_of_treatment=date(2026, 5, 20),
        submitted_on=TODAY,
        claimant_claims_90d=1,
        facility_claims_90d=12,
        facility_median_amount=1450.0,
    )
    base.update(overrides)
    return build_features(**base)


@pytest.fixture(scope="module")
def scorer() -> AnomalyScorer:
    scorer = get_scorer()
    assert scorer is not None, "app/ml/artifacts/anomaly_v1.joblib missing: run python -m app.ml.train_anomaly"
    return scorer


class TestFeatures:
    def test_feature_order_is_complete(self):
        assert list(_typical()) == FEATURES

    def test_values(self):
        f = _typical(claim_amount=3000.0)
        assert f["claim_to_bill_ratio"] == pytest.approx(2.0)
        assert f["amount_vs_facility_median"] == pytest.approx(3000 / 1450)
        assert f["n_line_items"] == 4
        assert f["max_item_share"] == pytest.approx(700 / 1500)
        assert f["days_to_submit"] == 12

    def test_missing_inputs_fall_back_to_neutral_values(self):
        f = build_features(
            claim_amount=500.0, extracted_total=None, itemised_charges=None, date_of_treatment=None,
            submitted_on=TODAY, claimant_claims_90d=0, facility_claims_90d=0, facility_median_amount=None,
        )
        assert f["claim_to_bill_ratio"] == 1.0
        assert f["amount_vs_facility_median"] == 1.0
        assert f["days_to_submit"] == 0.0

    def test_non_numeric_charges_are_ignored(self):
        f = _typical(itemised_charges={"a": 100.0, "b": "n/a", "c": True, "d": -5})
        assert f["n_line_items"] == 1


class TestScoring:
    def test_typical_claim_is_not_flagged(self, scorer):
        result = scorer.score(_typical())
        assert not result.flagged
        assert result.reasons == []
        assert 0.0 <= result.score < anomaly.FLAG_THRESHOLD

    def test_inflated_claim_is_flagged_with_a_reason(self, scorer):
        result = scorer.score(_typical(claim_amount=7000.0))  # 4.7× the bill
        assert result.flagged
        features = {r["feature"] for r in result.reasons}
        assert "claim_to_bill_ratio" in features
        assert all(r["message"] for r in result.reasons)

    def test_claimant_burst_is_flagged(self, scorer):
        result = scorer.score(_typical(claimant_claims_90d=15))
        assert result.flagged
        assert result.reasons[0]["feature"] == "claimant_claims_90d"

    def test_score_increases_with_inflation(self, scorer):
        scores = [scorer.score(_typical(claim_amount=1500.0 * m)).score for m in (1.0, 2.0, 4.0)]
        assert scores == sorted(scores) and scores[-1] > scores[0]

    def test_details_are_serialisable(self, scorer):
        details = scorer.score(_typical()).to_details()
        assert details["model_version"] == "anomaly_v1"
        assert set(details["features"]) == set(FEATURES)

    def test_wrong_feature_list_is_rejected(self, scorer):
        with pytest.raises(ValueError):
            AnomalyScorer({"features": ["only_one"], "model": None})


class TestFailOpen:
    def test_missing_artifact_returns_no_score(self, monkeypatch, tmp_path):
        monkeypatch.setattr(anomaly, "_scorer", None)
        monkeypatch.setattr(anomaly, "_load_attempted", False)
        assert get_scorer(tmp_path / "nope.joblib") is None
        assert anomaly.score_claim(_typical()) is None

    def test_scoring_error_returns_none(self, monkeypatch):
        class Broken:
            def score(self, _):
                raise RuntimeError("boom")

        monkeypatch.setattr(anomaly, "_scorer", Broken())
        assert anomaly.score_claim(_typical()) is None


class TestTrainer:
    def test_generator_labels_every_pattern(self):
        rows, labels, kinds = generate_claims(2000, anomaly_rate=0.2, seed=3)
        assert len(rows) == 2000 and labels.sum() == sum(k != "normal" for k in kinds)
        assert set(kinds) - {"normal"} == set(ANOMALY_TYPES)

    def test_small_training_run_separates_anomalies(self):
        artifact, metrics = train(n_train=800, seed=11)
        assert artifact["features"] == FEATURES
        assert len(artifact["score_quantiles"]) == 101
        assert np.all(np.diff(artifact["score_quantiles"]) >= 0)
        assert metrics["roc_auc"] > 0.9
        assert metrics["recall_at_threshold"] > 0.7
