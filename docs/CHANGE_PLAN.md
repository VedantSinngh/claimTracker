# ClaimTracker — Change Plan (Tech Mahindra "Digital Catalyst – AI Engineer")

The JD asks for five things: **AI solution development, model integration and
deployment, data and pipeline support, testing and optimisation, and
collaboration and documentation.** It also asks for exposure to NumPy, pandas,
scikit-learn, SQL, Git and REST, and for attention to **responsible AI and
data privacy**.

ClaimTracker already covers most of this: a FastAPI REST service, OCR → LLM
extraction → a deterministic validator chain → RAG, PII masking, audit logs,
SQL analytics, CI and Docker. This plan lists what to add, ranked by
*interview value per hour of work*. Each item names the JD line it answers.

> Done: Render + Vercel deployability and all of P0 (`feat/deploy-render-vercel`,
> PR #3); P1 #5 monitoring and #6 eval harness (`feat/model-monitoring`). See
> `DEPLOYMENT.md` and `MONITORING_AND_EVAL.md`.

---

## P0: fix before showing it to anyone ✅ done

All four are fixed on `feat/deploy-render-vercel`, with regression tests.
See KNOWN_ISSUES.md for what was wrong and how it was fixed.

| # | Change | Why | Effort |
|---|---|---|---|
| 1 | **Fix the General Exclusions parser** (KNOWN_ISSUES #1). Anchor on the real `SECTION n: GENERAL EXCLUSIONS` heading, not the table-of-contents line, and bound the section by the next `SECTION` header. | Right now **every hospitalisation claim is auto-rejected**: the demo's "accepted" sample is rejected. 5 tests are red. | 1–2 h |
| 2 | **Fix synonym expansion** (KNOWN_ISSUES #2). Build an inverted `synonym → canonical` map and `token_set_ratio` against the long handbook phrases. | The fuzzy-matching layer is dead on real data. | 1 h |
| 3 | **Stop self-assigned admin at signup.** `/auth/register` accepts `role: "admin"` from anyone. Add an `ALLOW_ROLE_SELF_SELECT` flag (on for the demo, off in production) and seed demo accounts from env vars. | A public URL where anyone can become admin is the first thing a security-minded interviewer will try. *JD: security guidelines.* | 1 h |
| 4 | **Update the README.** The phase table still says phases 2–9 are pending, it links a missing AWS doc and an `automation/` folder that doesn't exist, and there's no live demo link. | Stale docs are the first thing a reviewer reads. *JD: maintain documentation.* | 30 min |

## P1: highest JD alignment

### 5. Model monitoring and drift dashboard ✅ done (`feat/model-monitoring`)
*JD: "monitoring model performance and basic drift indicators"*

- `GET /analytics/model-health` returns:
  - the **confidence-score distribution** per week, plus **PSI (Population
    Stability Index)** of this week against a baseline window, as the drift
    indicator;
  - **outcome-mix drift** (the share of ACCEPTED / REJECTED / NEEDS_REVIEW
    over time);
  - the **reviewer override rate**: how often a human reverses the AI's
    decision. That is a live precision proxy that needs no labelled data;
  - the **per-validator rejection share**, i.e. which rule is doing the work.
- A new frontend page with Recharts (already a dependency).
- Computed with **pandas + NumPy**, which shows the stack the JD names.

### 6. Per-stage latency and an offline evaluation harness ✅ done (`feat/model-monitoring`)
*JD: "functional testing of AI components", "optimisation for performance,
scalability and latency"*

- Time OCR, extraction, retrieval and LLM separately and store them in the
  audit payload. Expose p50/p95 latency per stage.
- `eval/` holds a labelled golden set (the 4 sample bills plus ~30 synthetic
  variants from `create_sample_pdfs.py`). `python -m eval.run` reports
  decision accuracy, per-class precision and recall, the confusion matrix,
  and **retrieval hit@k** (is the cited clause in the top-k?).
- A CI job runs it with a mocked LLM for determinism, and a manual job runs it
  against the real Groq model. Gate prompt-version bumps (`decision_v2.txt`)
  on not regressing.
- That gives you a concrete interview line: "I changed chunk size from
  1000 to 600 and hit@3 went from X to Y."

### 7. A classical ML model: anomaly/fraud score with scikit-learn ✅ done (`feat/anomaly-score`, see `MODEL_CARD_ANOMALY.md`)
*JD: "implement ML models", "hands-on scikit-learn"*

- Train an `IsolationForest` (or a gradient-boosted classifier on synthetic
  labels) on amount, length of stay, amount per day, provider frequency and
  diagnosis category.
- Show the score to the reviewer as a **signal only**. It must never
  auto-reject, which keeps the existing fail-safe principle.
- Version the model artefact (`models/anomaly_v1.joblib`), log the version
  on each decision, and add a training script plus a notebook with an
  evaluation.
- This adds a non-LLM model to the project, so it is more than an LLM
  wrapper.

### 8. Make the LLM integration more robust
*JD: "debugging issues related to inference and integrations"*

- Validate structured output with Pydantic, and retry once with the
  validation error fed back to the model.
- Add a fallback model when Groq rate-limits (`llama-3.1-8b-instant`), plus
  explicit timeouts.
- Cache extraction results by document hash so a re-submit costs no tokens.

### 9. A durable job queue instead of in-process BackgroundTasks
*JD: "integrate trained models with … data pipelines", scalability*

- Use a Postgres-backed job table (no Redis needed on the free tier) or arq
  + Redis, with retries and a dead-letter state.
- Add a sweeper that moves claims stuck in `PROCESSING` for more than N
  minutes to `NEEDS_REVIEW`.

## P2: depth and polish

| # | Change | JD line |
|---|---|---|
| 10 | **pgvector** as an alternative vector store behind the same interface. Instances become stateless and can scale horizontally. | scalability |
| 11 | **Hybrid retrieval**: BM25 plus dense vectors, then a cross-encoder rerank, with clause IDs cited in the summary. | AI features |
| 12 | **NER-based PII masking** (Microsoft Presidio) as an option next to the regex masker, with a test set measuring recall of the masker. | responsible AI, data privacy |
| 13 | Move the **JWT to an httpOnly cookie**, add **rate limiting** (slowapi) on login and upload, and check uploaded files by their content type ("magic bytes"), not the extension. | security guidelines |
| 14 | **Observability**: request-ID middleware, a Prometheus `/metrics` endpoint, Sentry. | monitoring |
| 15 | **CD**: Render deploy hook on merge to `main`, a Vercel preview per PR, and a Playwright e2e run against the preview URL. | delivery |
| 16 | **Model card + data sheet** (`docs/MODEL_CARD.md`): intended use, limits, evaluation numbers from #6, and fairness notes. | responsible AI, documentation |

---

## Suggested order, if you only have 2–3 days

1. P0 #1–#4 (half a day), so the demo is correct and safe.
2. #5 Monitoring/drift (1 day). This is the single best match to the JD text.
3. #6 Eval harness (half a day). It gives you real numbers to quote.
4. #7 scikit-learn anomaly score (half a day), if time is left.

## 60-second interview pitch, mapped to the JD

- **AI solution development:** OCR → LLM extraction → deterministic
  validator chain → RAG policy check, with cited clauses.
- **Integration and deployment:** FastAPI REST, Dockerised, on Render +
  Vercel. I cut the image from torch to ONNX so it fits 512 MB, and made
  the vector index self-heal on an ephemeral disk.
- **Data and pipelines:** handbook ingestion, chunking and embedding, a 3NF
  Postgres schema, and analytics SQL (CTEs, window functions).
- **Testing and optimisation:** pytest with an 80 % gate on
  services/validators, CI with a real Postgres, and an eval harness with
  latency per stage.
- **Responsible AI:** PII masked before every LLM call, deterministic
  exclusions *before* the LLM (it hallucinated approvals), a confidence
  threshold that sends claims to human review, and a full audit trail with
  prompt versions.
