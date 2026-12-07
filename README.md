# ClaimTracker

[![CI](https://github.com/VedantSinngh/claimTracker/actions/workflows/ci.yml/badge.svg)](https://github.com/VedantSinngh/claimTracker/actions/workflows/ci.yml)

> **AI-powered health insurance claims processing platform**  
> Automates the 15–20 day manual claims review cycle down to seconds using OCR, RAG, and LLM reasoning.

---

## Highlights

- **Deterministic before probabilistic.** Four rule-based validators run
  before the LLM, so an excluded condition is rejected by code, not by a model
  that once hallucinated approvals. A confidence threshold sends uncertain
  claims to a human.
- **Measured, not just built.** An offline eval harness (16-case golden set,
  scikit-learn metrics, retrieval hit@k) is gated in CI, and per-stage latency
  is recorded on every run.
  [Details](docs/MONITORING_AND_EVAL.md)
- **Monitored in production.** Confidence and outcome-mix drift (PSI) and the
  reviewer override rate, with alerts, on a Model health page for reviewers.
- **Classical ML alongside the LLM.** An IsolationForest flags unusual billing
  patterns with plain-English reasons. It is reviewer-only and advisory: it
  never changes a decision. [Model card](docs/MODEL_CARD_ANOMALY.md)
- **Responsible AI by design.** PII is masked before every LLM call; prompts
  are versioned; every decision is audited with model, prompt, cited clauses
  and confidence. [Details](docs/RESPONSIBLE_AI.md)

| Model health: alerts and drift | Confidence distribution vs baseline |
|---|---|
| ![Model health page: drift alerts, decision volume, reviewer agreement and pipeline errors](docs/images/model-health-overview.jpg) | ![Histogram of LLM confidence, current week shifted below the review threshold compared with the baseline](docs/images/model-health-confidence.jpg) |

<sub>Screenshots from a local run on seeded demo data with a deliberate drift in the last week.</sub>

---

## Deploy

Backend + Postgres on **Render** (`render.yaml` Blueprint), frontend on **Vercel** or Render. Step by step: [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

---

## Problem

Insurers receive thousands of medical bills that human consultants manually cross-reference against a policy handbook — a process taking 15–20 days per claim with high error rates. ClaimTracker automates this: a user uploads a bill, the system extracts the details, checks the claim against the handbook using Retrieval-Augmented Generation (RAG), and returns an ACCEPTED / REJECTED / NEEDS_REVIEW decision with a cited executive summary — in seconds.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        ClaimTracker                             │
│                                                                 │
│  ┌──────────┐     ┌──────────────────────────────────────────┐  │
│  │ Next.js  │────▶│              FastAPI Backend              │  │
│  │ Frontend │     │                                          │  │
│  └──────────┘     │  ┌─────────┐  ┌───────────────────────┐ │  │
│                   │  │  Auth   │  │   Claim Pipeline      │ │  │
│  ┌──────────┐     │  │  (JWT)  │  │                       │ │  │
│  │   n8n    │◀────│  └─────────┘  │  OCR Service          │ │  │
│  │Automation│     │               │  Extraction Service   │ │  │
│  └──────────┘     │  ┌──────────┐ │  Validator Chain      │ │  │
│                   │  │PostgreSQL│ │  ├─ Completeness       │ │  │
│  ┌──────────┐     │  │SQLAlchemy│ │  ├─ Amount Check       │ │  │
│  │  FAISS   │────▶│  └──────────┘ │  ├─ Consistency        │ │  │
│  │  Index   │     │               │  ├─ Exclusion Check    │ │  │
│  └──────────┘     │  ┌──────────┐ │  └─ RAG Policy Check  │ │  │
│                   │  │  Groq    │ │                       │ │  │
│                   │  │  (LLM)   │ │  Decision Service     │ │  │
│                   │  └──────────┘ └───────────────────────┘ │  │
│                   └──────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

---

## Features

| Feature | Detail |
|---|---|
| **OCR + Extraction** | pytesseract (scanned) + pdfplumber (digital PDFs) → LLM JSON extraction |
| **Validator Chain** | 5-step Chain of Responsibility: completeness → amount → consistency → exclusions → RAG |
| **RAG Policy Check** | FAISS + sentence-transformers + Groq Llama 3 with cited clauses |
| **Confidence Score** | Below threshold → auto-routes to NEEDS_REVIEW |
| **Human-in-the-Loop** | Reviewer queue with approve / reject / override + audit log |
| **PII Masking** | Names, phone numbers, IDs masked before LLM call |
| **Analytics Dashboard** | 5 SQL queries: monthly rates, RANK() window, CTE processing time, JOIN claims-per-user |
| **n8n Automation** | Email + Slack notifications + Google Sheets logging on claim decided |
| **Audit Trail** | Every AI call logged: model, prompt version, retrieved chunks, confidence, per-stage latency |
| **Model Monitoring** | Confidence & outcome-mix drift (PSI), reviewer override rate, p50/p95 latency per stage, prompt-version comparison — `/monitoring` |
| **Anomaly Score** | scikit-learn IsolationForest flags unusual billing patterns for reviewers, with reasons, never changes a decision — [model card](docs/MODEL_CARD_ANOMALY.md) |
| **Offline Eval** | 16-case golden set + retrieval hit@k/MRR, scikit-learn metrics, gated in CI — `python -m eval.run` |

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2.0 |
| Database | PostgreSQL (SQLite for local dev) + Alembic migrations |
| AI / LLM | Groq API (Llama 3.3) + all-MiniLM-L6-v2 embeddings (fastembed/ONNX, or sentence-transformers) + FAISS |
| OCR | pytesseract + pdf2image + pdfplumber |
| Frontend | Next.js 14 App Router + TypeScript + Tailwind CSS |
| Automation | n8n (Docker) |
| DevOps | Docker + docker-compose + GitHub Actions CI |
| Deployment | Render (API + Postgres, Docker) + Vercel (frontend) — see `docs/DEPLOYMENT.md` |

---

## Quick Start (Docker)

```bash
# 1. Clone and configure
git clone https://github.com/VedantSinngh/claimTracker.git
cd claimTracker
cp .env.example .env
# Edit .env — set SECRET_KEY and GROQ_API_KEY

# 2. Start all services
docker compose up --build

# 3. Run migrations
docker compose exec backend alembic upgrade head

# 4. Access
#   API docs:    http://localhost:8000/docs
#   Frontend:    http://localhost:3000
#   n8n:         http://localhost:5678
```

---

## Local Dev (no Docker)

```bash
# Backend
cd backend
python -m venv .venv && source .venv/bin/activate   # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
# Set DATABASE_URL=sqlite+aiosqlite:///./dev.db in .env
alembic upgrade head
uvicorn app.main:app --reload

# Frontend
cd frontend
npm install
npm run dev
```

---

## Running Tests

```bash
cd backend
pytest -v                                   # unit + integration (SQLite; Postgres tests need Docker)
ruff check app/ tests/ eval/                # lint
python -m eval.run                          # offline eval: golden set + retrieval hit@k
python -m app.ml.train_anomaly              # retrain + evaluate the anomaly model

cd ../frontend
npm run lint && npx tsc --noEmit && npm test
```

---

## Project Structure

```
claimTracker/
├── backend/
│   ├── app/          # FastAPI: api → services → repositories → models
│   │   ├── validators/   # deterministic chain + RAG policy check
│   │   ├── embeddings/   # fastembed / sentence-transformers backends
│   │   ├── llm/          # LLM client strategy (Groq)
│   │   └── ml/           # IsolationForest anomaly model + artefact
│   ├── alembic/      # migrations 0001–0006
│   ├── eval/         # offline eval harness + golden set
│   └── tests/        # unit + integration
├── frontend/         # Next.js App Router (claims, review queue, admin, model health)
├── db/               # analytics.sql
├── docs/             # architecture, deployment, model card, monitoring, plan
├── samples/          # sample bills + policy handbook (PDF)
├── render.yaml       # Render Blueprint (API + Postgres + web)
└── docker-compose.yml
```

---

## Status

| Area | Status |
|---|---|
| Auth (JWT, roles lookup table, signup policy) | ✅ |
| Handbook ingestion → chunks → embeddings → FAISS (self-heals from DB) | ✅ |
| OCR + LLM extraction | ✅ |
| Validator chain + deterministic exclusion engine | ✅ |
| RAG decision + cited executive summary | ✅ |
| Reviewer flow + audit logs | ✅ |
| Frontend pages (claims, reviews, admin) | ✅ |
| Analytics SQL + `/analytics` API | ✅ (summary dashboard page: planned) |
| Model monitoring (`/analytics/model-health`, `/monitoring` page) + offline eval harness | ✅ |
| CI (lint, tests, real-Postgres migrations), Render + Vercel deploy | ✅ |
| n8n workflow JSON (`automation/`) | 🔜 webhook is fired; workflow file not committed yet |

Roadmap: [`docs/CHANGE_PLAN.md`](docs/CHANGE_PLAN.md).

---|---|---|
| 1 | ✅ Complete | Repo, Docker, DB models, Alembic, Auth |
| 2 | 🔜 Next | Handbook ingestion + FAISS index |
| 3 | 🔜 | OCR + LLM extraction |
| 4 | 🔜 | Validator chain + exclusion engine |
| 5 | 🔜 | RAG decision + executive summary |
| 6 | 🔜 | Reviewer flow + audit logs |
| 7 | 🔜 | Frontend pages |
| 8 | 🔜 | Analytics SQL + dashboard |
| 9 | 🔜 | n8n, CI, deployment docs |

---

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Component diagram, design decisions
- [`docs/ER_DIAGRAM.md`](docs/ER_DIAGRAM.md) — Mermaid ER diagram
- [`docs/RESPONSIBLE_AI.md`](docs/RESPONSIBLE_AI.md) — PII masking, audit, explainability
- [`docs/INTERVIEW_NOTES.md`](docs/INTERVIEW_NOTES.md) — Tech choices, trade-offs, scaling plan
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) — Render + Vercel deployment guide
- [`docs/MODEL_CARD_ANOMALY.md`](docs/MODEL_CARD_ANOMALY.md) — anomaly model: intended use, features, evaluation, limits
- [`docs/MONITORING_AND_EVAL.md`](docs/MONITORING_AND_EVAL.md) — drift monitoring and the eval harness, with current numbers
- [`docs/CHANGE_PLAN.md`](docs/CHANGE_PLAN.md) — prioritised roadmap of next changes

---

## Responsible AI

- PII (name, phone, address, ID numbers) masked before any LLM call
- Every AI decision logged with prompt version, model, retrieved chunks, and confidence
- Deterministic exclusion check runs **before** the LLM to prevent hallucinated approvals
- Confidence below threshold → human review (never auto-decide)
- Prompt injection protection: bill text wrapped in delimiters, model instructed to ignore embedded instructions

See [`docs/RESPONSIBLE_AI.md`](docs/RESPONSIBLE_AI.md).
