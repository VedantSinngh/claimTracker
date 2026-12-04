"""
eval/run.py
───────────
Offline evaluation of the claim-decision pipeline.

    python -m eval.run                      # stub LLM: deterministic, CI-safe
    python -m eval.run --llm groq           # real model (needs GROQ_API_KEY)
    python -m eval.run --min-accuracy 1.0   # exit 1 below the gate (CI)

What it measures:
  * Decision quality: accuracy, per-class precision/recall/F1 and the
    confusion matrix over the golden set (eval/cases.py), plus whether the
    *right validator* ended the chain.
  * Retrieval quality: hit@1/@3/@5 and MRR of the handbook retriever. It uses
    the production chunker + embedder + FAISS on the real handbook PDF.
  * Latency: p50/p95 per pipeline stage.

In stub mode the LLM's outputs are scripted from the golden set, so decision
accuracy reflects everything *around* the LLM: OCR/text handling, the four
deterministic validators, the confidence threshold, retrieval and the wiring.
Groq mode measures the model too. Reports land in eval/reports/ (gitignored).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# The app's Settings require these even though the harness never touches the
# database or (in stub mode) Groq. A CLI may default them; app code may not.
os.environ.setdefault("SECRET_KEY", "eval-harness")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("GROQ_API_KEY", "not-needed-in-stub-mode")

import faiss  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix  # noqa: E402

from app.embeddings import get_embedder  # noqa: E402
from app.llm.base import LLMClient, LLMMessage, LLMResponse  # noqa: E402
from app.services.decision_service import DecisionService  # noqa: E402
from app.services.extraction_service import ExtractionService  # noqa: E402
from app.services.handbook_service import (  # noqa: E402
    chunk_text,
    extract_text_from_pdf,
    parse_general_exclusions,
)
from app.services.ocr_service import OCRService  # noqa: E402
from app.validators.base import ClaimContext  # noqa: E402
from eval.cases import CASES, RETRIEVAL_PROBES, EvalCase  # noqa: E402

LABELS = ["ACCEPTED", "REJECTED", "NEEDS_REVIEW"]
ROOT = Path(__file__).resolve().parents[2]  # claimtracker/
SAMPLES = ROOT / "samples"
REPORTS = Path(__file__).resolve().parent / "reports"


# ── Retriever: production chunking + embeddings, held in memory ───────────────

class InMemoryRetriever:
    """Duck-types RAGService.retrieve_formatted for DecisionService."""

    def __init__(self, handbook_text: str) -> None:
        self.chunks = chunk_text(handbook_text)
        self._embedder = get_embedder()
        vectors = self._embedder.encode(self.chunks, normalize_embeddings=True).astype("float32")
        self._index = faiss.IndexFlatIP(vectors.shape[1])
        self._index.add(vectors)

    def search(self, query: str, k: int) -> List[str]:
        vec = self._embedder.encode([query], normalize_embeddings=True).astype("float32")
        _, idx = self._index.search(vec, min(k, len(self.chunks)))
        return [self.chunks[i] for i in idx[0] if i >= 0]

    async def retrieve_formatted(self, query: str, top_k: Optional[int] = None) -> str:
        hits = self.search(query, top_k or 5)
        return "\n\n---\n\n".join(f"[Clause {i + 1}]\n{c}" for i, c in enumerate(hits))


# ── Scripted LLM for stub mode ────────────────────────────────────────────────

class ScriptedLLM(LLMClient):
    def __init__(self, response: Optional[Dict[str, Any]], name: str = "stub-llm") -> None:
        self._response = response
        self._name = name
        self.calls = 0

    def model_name(self) -> str:
        return self._name

    async def complete(self, messages: List[LLMMessage], **_: Any) -> LLMResponse:
        self.calls += 1
        if self._response is None:
            raise RuntimeError("stub LLM has no scripted response for this case")
        return LLMResponse(content=json.dumps(self._response), model=self._name,
                           prompt_tokens=0, completion_tokens=0, finish_reason="stop")


# ── One case ──────────────────────────────────────────────────────────────────

def _bill_text(case: EvalCase) -> str:
    if case.bill_pdf:
        return OCRService().extract_text(str(SAMPLES / case.bill_pdf), "application/pdf")
    return case.bill_text or ""


async def run_case(case: EvalCase, *, mode: str, exclusions: List[str], retriever: InMemoryRetriever) -> Dict[str, Any]:
    started = time.perf_counter()
    timings: Dict[str, float] = {}

    t = time.perf_counter()
    raw_text = _bill_text(case)
    timings["ocr"] = round((time.perf_counter() - t) * 1000, 1)

    if mode == "groq":
        from app.llm.groq_client import GroqClient

        extraction_llm: LLMClient = GroqClient()
        decision_llm: LLMClient = extraction_llm
    else:
        extraction_llm = ScriptedLLM(case.stub_extraction)
        decision_llm = ScriptedLLM(case.stub_decision)

    t = time.perf_counter()
    extraction = await ExtractionService(extraction_llm).extract(
        raw_text, patient_name_hint=case.form["patient_name"]
    )
    timings["llm_extraction"] = round((time.perf_counter() - t) * 1000, 1)

    ctx = ClaimContext(
        **case.form,
        raw_ocr_text=raw_text,
        extracted_patient_name=extraction.patient_name,
        extracted_diagnosis=extraction.diagnosis,
        extracted_facility=extraction.facility,
        extracted_date=extraction.date_of_treatment,
        extracted_total_amount=extraction.total_amount,
        itemised_charges=extraction.itemised_charges,
        exclusion_terms=exclusions,
    )
    result = await DecisionService(decision_llm, retriever).evaluate(ctx)  # type: ignore[arg-type]
    timings.update(result.timings_ms)
    timings["total"] = round((time.perf_counter() - started) * 1000, 1)

    decider = result.results[-1].validator_name if result.results else None
    return {
        "case_id": case.case_id,
        "tags": case.tags,
        "expected": case.expected_status,
        "predicted": result.status,
        "correct": result.status == case.expected_status,
        "expected_decider": case.expected_decider,
        "decider": decider,
        "decider_correct": None if case.expected_decider is None else decider == case.expected_decider,
        "confidence": result.confidence,
        "reason": result.final_reason[:200],
        "timings_ms": timings,
    }


# ── Retrieval metrics ─────────────────────────────────────────────────────────

def evaluate_retrieval(retriever: InMemoryRetriever) -> Dict[str, Any]:
    probes = [
        {"query": f"{c.stub_extraction.get('diagnosis', '')} {c.form['claim_item']}".strip(),
         "relevant_keyword": c.relevant_keyword, "source": c.case_id}
        for c in CASES if c.relevant_keyword
    ] + [{**p, "source": "probe"} for p in RETRIEVAL_PROBES]

    rows, reciprocal_ranks = [], []
    hits = {1: 0, 3: 0, 5: 0}
    for probe in probes:
        ranked = retriever.search(probe["query"], 5)
        keyword = probe["relevant_keyword"].lower()
        rank = next((i + 1 for i, chunk in enumerate(ranked) if keyword in chunk.lower()), None)
        for k in hits:
            hits[k] += int(rank is not None and rank <= k)
        reciprocal_ranks.append(1.0 / rank if rank else 0.0)
        rows.append({**probe, "rank": rank})
    n = len(probes)
    return {
        "probes": n,
        "chunks_in_index": len(retriever.chunks),
        "hit@1": round(hits[1] / n, 4),
        "hit@3": round(hits[3] / n, 4),
        "hit@5": round(hits[5] / n, 4),
        "mrr": round(float(np.mean(reciprocal_ranks)), 4),
        "misses": [r for r in rows if r["rank"] is None or r["rank"] > 1],
    }


# ── Report ────────────────────────────────────────────────────────────────────

def summarise(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    y_true = [r["expected"] for r in results]
    y_pred = [r["predicted"] for r in results]
    deciders = [r["decider_correct"] for r in results if r["decider_correct"] is not None]
    stages: Dict[str, List[float]] = {}
    for r in results:
        for stage, ms in r["timings_ms"].items():
            stages.setdefault(stage, []).append(ms)
    return {
        "cases": len(results),
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "decider_accuracy": round(sum(deciders) / len(deciders), 4) if deciders else None,
        "per_class": classification_report(y_true, y_pred, labels=LABELS, output_dict=True, zero_division=0),
        "confusion_matrix": {"labels": LABELS, "rows": confusion_matrix(y_true, y_pred, labels=LABELS).tolist()},
        "latency_ms": {
            s: {"p50": round(float(np.percentile(v, 50)), 1), "p95": round(float(np.percentile(v, 95)), 1)}
            for s, v in stages.items()
        },
        "failures": [r for r in results if not r["correct"] or r["decider_correct"] is False],
    }


def to_markdown(mode: str, summary: Dict[str, Any], retrieval: Optional[Dict[str, Any]]) -> str:
    out = [f"# ClaimTracker eval: `{mode}` mode", ""]
    out.append(f"**Decision accuracy:** {summary['accuracy']:.1%} over {summary['cases']} cases  ")
    if summary["decider_accuracy"] is not None:
        out.append(f"**Right validator decided:** {summary['decider_accuracy']:.1%}  ")
    out += ["", "| Class | Precision | Recall | F1 | Support |", "|---|---|---|---|---|"]
    for label in LABELS:
        m = summary["per_class"][label]
        out.append(f"| {label} | {m['precision']:.2f} | {m['recall']:.2f} | {m['f1-score']:.2f} | {int(m['support'])} |")
    out += ["", "Confusion matrix (rows = expected, columns = predicted):", "",
            "| | " + " | ".join(LABELS) + " |", "|---|" + "---|" * len(LABELS)]
    for label, row in zip(LABELS, summary["confusion_matrix"]["rows"]):
        out.append(f"| **{label}** | " + " | ".join(str(x) for x in row) + " |")
    if retrieval:
        out += ["", f"**Retrieval** ({retrieval['probes']} probes, {retrieval['chunks_in_index']} chunks): "
                f"hit@1 {retrieval['hit@1']:.0%} | hit@3 {retrieval['hit@3']:.0%} | "
                f"hit@5 {retrieval['hit@5']:.0%} | MRR {retrieval['mrr']:.2f}"]
    out += ["", "| Stage | p50 | p95 |", "|---|---|---|"]
    for stage, v in sorted(summary["latency_ms"].items(), key=lambda kv: -kv[1]["p50"]):
        out.append(f"| {stage} | {v['p50']} ms | {v['p95']} ms |")
    if summary["failures"]:
        out += ["", "## Failures", ""]
        for f in summary["failures"]:
            out.append(f"- `{f['case_id']}`: expected {f['expected']} via {f['expected_decider']}, "
                       f"got {f['predicted']} via {f['decider']}. {f['reason']}")
    return "\n".join(out)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--llm", choices=["stub", "groq"], default="stub")
    parser.add_argument("--min-accuracy", type=float, default=None, help="exit 1 if accuracy is below this")
    parser.add_argument("--skip-retrieval", action="store_true", help="skip the retrieval metrics")
    args = parser.parse_args()

    handbook_text = extract_text_from_pdf(SAMPLES / "policy_handbook.pdf")
    if len(handbook_text) < 100:
        print("samples/policy_handbook.pdf missing or empty: run `python samples/create_sample_pdfs.py`")
        return 2
    exclusions = parse_general_exclusions(handbook_text)
    retriever = InMemoryRetriever(handbook_text)

    results = [await run_case(c, mode=args.llm, exclusions=exclusions, retriever=retriever) for c in CASES]
    summary = summarise(results)
    retrieval = None if args.skip_retrieval else evaluate_retrieval(retriever)

    report = {
        "mode": args.llm,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "retrieval": retrieval,
        "results": results,
    }
    REPORTS.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = REPORTS / f"eval_{args.llm}_{stamp}.json"
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(to_markdown(args.llm, summary, retrieval))
    print(f"\nFull report: {path}")

    if args.min_accuracy is not None and summary["accuracy"] < args.min_accuracy:
        print(f"\nFAIL: accuracy {summary['accuracy']:.1%} < gate {args.min_accuracy:.1%}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
