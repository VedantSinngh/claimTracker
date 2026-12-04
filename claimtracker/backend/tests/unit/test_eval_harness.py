"""
tests/unit/test_eval_harness.py
────────────────────────────────
The eval harness's own logic: the golden set is well-formed and the metric
summary is computed correctly. (Running the harness itself needs the
embedding model, so CI runs it as a separate step: `python -m eval.run`.)
"""
import pytest

from eval.cases import CASES, RETRIEVAL_PROBES
from eval.run import LABELS, summarise, to_markdown


def test_golden_set_is_well_formed():
    ids = [c.case_id for c in CASES]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    for case in CASES:
        assert case.expected_status in LABELS, case.case_id
        assert bool(case.bill_pdf) != bool(case.bill_text), f"{case.case_id}: exactly one bill source"
        for key in ("patient_name", "claim_item", "reason", "medical_facility", "claim_amount"):
            assert key in case.form, f"{case.case_id}: form lacks {key}"
    assert {c.expected_status for c in CASES} == set(LABELS), "every class needs examples"
    assert all(p["query"] and p["relevant_keyword"] for p in RETRIEVAL_PROBES)


def _result(case_id, expected, predicted, decider_ok=True, ms=10.0):
    return {
        "case_id": case_id, "tags": [], "expected": expected, "predicted": predicted,
        "correct": expected == predicted, "expected_decider": "x", "decider": "x" if decider_ok else "y",
        "decider_correct": decider_ok, "confidence": None, "reason": "r",
        "timings_ms": {"total": ms, "ocr": ms / 2},
    }


def test_summarise_metrics():
    results = [
        _result("a", "ACCEPTED", "ACCEPTED", ms=10),
        _result("b", "ACCEPTED", "NEEDS_REVIEW", ms=20),
        _result("c", "REJECTED", "REJECTED", decider_ok=False, ms=30),
        _result("d", "NEEDS_REVIEW", "NEEDS_REVIEW", ms=40),
    ]
    s = summarise(results)
    assert s["accuracy"] == 0.75
    assert s["decider_accuracy"] == 0.75
    assert s["per_class"]["ACCEPTED"]["recall"] == pytest.approx(0.5)
    assert s["per_class"]["NEEDS_REVIEW"]["precision"] == pytest.approx(0.5)
    assert s["confusion_matrix"]["rows"] == [[1, 0, 1], [0, 1, 0], [0, 0, 1]]
    assert s["latency_ms"]["total"]["p50"] == 25.0
    # Wrong outcome *or* wrong decider both count as failures to look at.
    assert {f["case_id"] for f in s["failures"]} == {"b", "c"}

    md = to_markdown("stub", s, None)
    assert "75.0%" in md and "## Failures" in md and "`b`" in md
