"""
tests/unit/test_model_health_metrics.py
────────────────────────────────────────
The pure drift/agreement/latency functions behind /analytics/model-health.
"""
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from app.services.model_health_service import (
    MIN_SAMPLES_FOR_DRIFT,
    categorical_psi,
    deciding_validator,
    human_agreement,
    latency_percentiles,
    population_stability_index,
    psi_level,
)


class TestPSI:
    def test_identical_distributions_have_zero_psi(self):
        values = np.linspace(0.05, 0.95, 50)
        assert population_stability_index(values, values) == pytest.approx(0.0, abs=1e-9)

    def test_shifted_distribution_is_significant(self):
        rng = np.random.default_rng(0)
        baseline = np.clip(rng.normal(0.85, 0.05, 500), 0, 1)
        current = np.clip(rng.normal(0.55, 0.08, 500), 0, 1)
        psi = population_stability_index(baseline, current)
        assert psi > 0.25
        assert psi_level(psi, 500, 500) == "significant"

    def test_small_jitter_is_stable(self):
        rng = np.random.default_rng(1)
        baseline = np.clip(rng.normal(0.8, 0.05, 2000), 0, 1)
        current = np.clip(rng.normal(0.8, 0.05, 2000), 0, 1)
        assert psi_level(population_stability_index(baseline, current), 2000, 2000) == "stable"

    def test_empty_side_returns_none(self):
        assert population_stability_index([], [0.5]) is None
        assert psi_level(None, 0, 10) == "insufficient_data"

    def test_too_few_samples_is_not_reported_as_drift(self):
        n = MIN_SAMPLES_FOR_DRIFT - 1
        assert psi_level(0.9, n, 500) == "insufficient_data"

    def test_categorical_psi_detects_outcome_mix_change(self):
        base = ["ACCEPTED"] * 70 + ["REJECTED"] * 20 + ["NEEDS_REVIEW"] * 10
        same = list(base)
        shifted = ["ACCEPTED"] * 30 + ["REJECTED"] * 20 + ["NEEDS_REVIEW"] * 50
        assert categorical_psi(base, same) == pytest.approx(0.0, abs=1e-9)
        assert categorical_psi(base, shifted) > 0.25


class TestDecidingValidator:
    def test_last_validator_decides(self):
        trace = [{"validator": "completeness"}, {"validator": "exclusion_check"}]
        assert deciding_validator(trace) == "exclusion_check"

    @pytest.mark.parametrize("trace", [None, [], "garbage", [1, 2]])
    def test_malformed_traces(self, trace):
        assert deciding_validator(trace) is None


def _frames(pairs):
    """pairs: [(ai_outcome, final_status or None)] → (decisions, reviews) frames."""
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    dec, rev = [], []
    for i, (ai, final) in enumerate(pairs):
        cid = uuid.uuid4()
        dec.append({"claim_id": cid, "outcome": ai, "decided_at": t0 + timedelta(minutes=i)})
        if final:
            prev = ai
            rev.append({"claim_id": cid, "new_status": final, "previous_status": prev,
                        "reviewed_at": t0 + timedelta(hours=1, minutes=i)})
    return pd.DataFrame(dec), pd.DataFrame(rev)


class TestHumanAgreement:
    def test_override_rate_counts_only_auto_decisions(self):
        decisions, reviews = _frames([
            ("ACCEPTED", "ACCEPTED"),      # agreed
            ("ACCEPTED", "REJECTED"),      # override
            ("REJECTED", "REJECTED"),      # agreed
            ("REJECTED", "ACCEPTED"),      # override
            ("NEEDS_REVIEW", "ACCEPTED"),  # resolution, not disagreement
            ("ACCEPTED", None),            # never reviewed
        ])
        out = human_agreement(decisions, reviews)
        assert out["reviewed_auto_decisions"] == 4
        assert out["overrides"] == 2
        assert out["override_rate"] == 0.5
        assert out["agreement_rate"] == 0.5
        assert out["needs_review_resolved"] == {"ACCEPTED": 1}

    def test_latest_review_wins(self):
        decisions, reviews = _frames([("ACCEPTED", "REJECTED")])
        later = reviews.copy()
        later["new_status"] = "ACCEPTED"
        later["reviewed_at"] = later["reviewed_at"] + timedelta(days=1)
        out = human_agreement(decisions, pd.concat([reviews, later]))
        assert out["overrides"] == 0

    def test_no_reviews(self):
        decisions, _ = _frames([("ACCEPTED", None)])
        empty = pd.DataFrame(columns=["claim_id", "new_status", "reviewed_at"])
        assert human_agreement(decisions, empty)["override_rate"] is None


class TestLatency:
    def test_percentiles_per_stage_total_first(self):
        events = pd.DataFrame(
            [
                {"action": "AI_DECISION", "payload": {"stage_timings_ms": {"ocr": v, "rag_policy_check": 10 * v, "total": 11 * v}}}
                for v in range(1, 101)
            ]
            + [{"action": "PIPELINE_ERROR", "payload": {"error": "boom"}}]
        )
        out = latency_percentiles(events)
        assert [r["stage"] for r in out] == ["total", "rag_policy_check", "ocr"]
        ocr = next(r for r in out if r["stage"] == "ocr")
        assert ocr["n"] == 100
        assert ocr["p50_ms"] == pytest.approx(50.5)
        assert ocr["p95_ms"] == pytest.approx(95.05, abs=0.1)  # rounded to 0.1 ms

    def test_rows_without_timings_are_ignored(self):
        events = pd.DataFrame([{"action": "AI_DECISION", "payload": {"outcome": "ACCEPTED"}}])
        assert latency_percentiles(events) == []
