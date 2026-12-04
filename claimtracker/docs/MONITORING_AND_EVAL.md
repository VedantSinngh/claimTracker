# Model monitoring and offline evaluation

There are two complementary checks on the AI pipeline:

| | Offline eval (`python -m eval.run`) | Online monitoring (`/monitoring` page) |
|---|---|---|
| Question | Is this build correct on known cases? | Is production still behaving like it did? |
| Data | Labelled golden set, `eval/cases.py` | Live decisions, reviews and audit rows |
| Ground truth | Labels written from the policy handbook | Reviewer verdicts (no labelling needed) |
| When | Every CI run, and before a prompt or model change | Continuously |

---

## Online: `GET /analytics/model-health`

The endpoint is open to reviewers and admins. The frontend page is
**Model health** (`/monitoring`). It compares a **current window** (default
7 days) with the **baseline** before it (default 28 days).

| Signal | How it is computed | Why it matters |
|---|---|---|
| **Confidence drift** | PSI of the LLM confidence distribution, 10 fixed bins on [0, 1] | Inputs or the model changed: new bill formats, a model update, prompt edits |
| **Outcome-mix drift** | PSI over the ACCEPTED / REJECTED / NEEDS_REVIEW shares | Approval behaviour changed even when confidence looks fine |
| **Reviewer override rate** | Share of *automatic* decisions (ACCEPTED/REJECTED) made in the window that a reviewer reversed, using the latest review per claim. NEEDS_REVIEW resolutions are counted separately, because routing those to a human is the system working | A precision proxy that needs no labelled data |
| **Which step decided** | Last validator in each decision's stored chain | A spike in one validator points at seeding or matcher changes |
| **Latency p50/p95** | `stage_timings_ms` that the pipeline writes to each `AI_DECISION` audit row: OCR, LLM extraction, each validator, RAG retrieval, LLM decision, total | Shows where the time goes and catches regressions |
| **By prompt/model version** | Volume, mean confidence and override rate per `prompt_version` × `model_name` | Compare `decision_v2` against `v1` before a full rollout |

**PSI thresholds** (the usual credit-risk convention):
- below 0.10: stable;
- 0.10 to 0.25: moderate shift;
- above 0.25: significant shift.

Below 20 observations in either window, the level is reported as
`insufficient_data` rather than raising an alarm.

**Alerts:**
- drift that is moderate or significant;
- an override rate above 15 %, once at least 10 auto-decisions have been reviewed;
- a pipeline error rate above 5 %.

**Implementation:**
- `repositories/monitoring_repo.py` runs plain, portable ORM selects.
- `services/model_health_service.py` does the maths in pandas and NumPy as
  pure, unit-tested functions.
- Because none of it is Postgres-only SQL, the whole report is tested on
  SQLite (`tests/integration/test_model_health.py` seeds a drifted history
  and checks that every alert fires).

---

## Offline: the eval harness

```bash
cd claimtracker/backend
python -m eval.run                      # stub LLM: deterministic, used in CI
python -m eval.run --llm groq           # real model, needs GROQ_API_KEY
python -m eval.run --min-accuracy 0.9   # exits 1 below the gate
```

**Golden set** (`eval/cases.py`, 16 cases):
- the 4 sample PDFs;
- 12 synthetic bills: covered conditions, a borderline day-care case,
  exclusions phrased the way bills phrase them (IVF, rhinoplasty, sleep
  apnea, braces, alcohol rehab), an "accident" case that must *not* hit the
  dental exclusion's exception clause, and amount and facility mismatches.

Labels come from the handbook text, not from the code's current behaviour.

**What it reports:**
- decision accuracy, per-class precision/recall/F1 and the confusion matrix
  (scikit-learn);
- whether the right validator ended the chain;
- retrieval hit@1/@3/@5 and MRR, using the production chunker and embedder
  with FAISS on the real handbook;
- p50/p95 latency per stage.

The full JSON is written to `eval/reports/` (gitignored).

**Modes:**
- **stub:** the LLM's outputs are scripted per case, so accuracy measures
  everything *around* the model: text handling, the four deterministic
  validators, the confidence threshold, retrieval and the wiring. CI gates
  this at 100 %, because any miss is a real bug.
- **groq:** the real model runs extraction and decisions. This is the number
  to quote for model quality, and the check to run before bumping
  `PROMPT_VERSION`.

### Current results (stub mode)

| Metric | Value |
|---|---|
| Decision accuracy | 100 % (16/16) |
| Right validator decided | 100 % |
| Retrieval hit@1 / hit@3 / MRR | 79 % / 100 % / 0.89 (19 probes) |

The sample handbook only produces **5 chunks**, so hit@3 is a weak signal;
hit@1 and MRR are the meaningful numbers. All four rank-1 misses land at
rank 2. The handbook's "SECTION 2: COVERED BENEFITS" chunk competes with the
section-specific ones. Smaller chunks or hybrid BM25 + dense retrieval
(CHANGE_PLAN #11) are the next lever.

This works as a regression net. Under the pre-fix exclusions parser
(KNOWN_ISSUES #1), the hospitalisation cases (appendicitis, pneumonia) would
be auto-rejected and fail here. The `covered_accident_not_excluded` case
guards the qualifier-clause fix (KNOWN_ISSUES #9). The harness checks the
outcome and the deciding validator, not which exclusion term matched, so a
wrong-term match such as the old bariatric → "cosmetic surgery" is caught by
the unit tests instead.
