# Deploying ClaimTracker (Render + Vercel)

Two supported layouts, both on free tiers:

| Layout | Backend (FastAPI) | Frontend (Next.js) | Database |
|---|---|---|---|
| **A. All on Render** | Render web service (Docker) | Render web service (Node) | Render Postgres |
| **B. Render + Vercel** (recommended) | Render web service (Docker) | Vercel | Render Postgres (or Neon) |

The backend cannot run on Vercel: it needs the `tesseract` and `poppler`
binaries for OCR, a FAISS index in memory, and long-lived background tasks
for the claim pipeline. Vercel's serverless functions provide none of these.
The frontend runs on either platform.

---

## What was changed to make this deployable

| Problem on a PaaS free tier | Fix |
|---|---|
| PyTorch + sentence-transformers needs ~600 MB RAM and a ~2.5 GB image, which won't fit Render's 512 MB free instance | Pluggable embedder (`app/embeddings/`). The default `fastembed` runs the same `all-MiniLM-L6-v2` model on ONNX Runtime at ~150 MB. The PyTorch path is still there: `requirements-ml.txt` + `EMBEDDING_BACKEND=sentence-transformers` |
| Local disk is wiped on every restart or redeploy, so the FAISS index disappears and every RAG check fails | Chunks are stored in `handbook_versions.chunks` (migration `0005`). `RAGService` rebuilds the index from the database when the files are missing |
| Render gives a `postgresql://…` URL, but the app needs `postgresql+asyncpg://`, and asyncpg rejects `sslmode` | `Settings.normalise_database_url` rewrites both |
| `$PORT` is set by the platform, and migrations have to run on deploy | Docker `CMD` runs `alembic upgrade head`, then uvicorn on `${PORT:-8000}` with proxy headers |
| The first request after a cold start would download the embedding model | The model is baked into the image at build time |
| Vercel preview URLs change on every deploy, so CORS rejects them | New `ALLOWED_ORIGIN_REGEX` setting |
| `llama3-70b-8192` has been decommissioned by Groq, so every LLM call failed and every claim fell back to NEEDS_REVIEW | Default changed to `llama-3.3-70b-versatile` |
| n8n doesn't exist on Render, so every claim waited 10 s on a dead webhook | Webhook is skipped when `N8N_WEBHOOK_URL` is empty |
| The frontend had no `package-lock.json`, so `npm ci` failed on CI, Render and Vercel | Lockfile generated and committed |
| `output: "standalone"` conflicts with `next start` | Standalone output is now enabled only in the Docker build (`NEXT_OUTPUT=standalone`) |

---

## A. Everything on Render (Blueprint)

1. Push this branch to GitHub.
2. Render dashboard → **New → Blueprint** → choose the repo. Render reads
   `render.yaml` from the repo root and creates `claimtracker-db`,
   `claimtracker-api` and `claimtracker-web`.
3. When prompted, enter:
   - `GROQ_API_KEY`: your key from <https://console.groq.com>
   - `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD` and
     `BOOTSTRAP_REVIEWER_EMAIL` / `BOOTSTRAP_REVIEWER_PASSWORD`: the
     privileged demo accounts. Passwords need 8+ characters, a digit and an
     uppercase letter. They are created on the first boot.
   - `NEXT_PUBLIC_API_URL`: leave a placeholder for now
4. When `claimtracker-api` is live, copy its URL (for example
   `https://claimtracker-api.onrender.com`). Set it as `NEXT_PUBLIC_API_URL`
   on `claimtracker-web` and **redeploy the web service**. The value is
   inlined at build time, so changing it requires a rebuild.
5. Open `https://claimtracker-api.onrender.com/health` and check that it
   returns `{"status":"ok"}`.

## B. Backend on Render, frontend on Vercel

**Backend:** follow A, but delete the `claimtracker-web` block from
`render.yaml` first (or skip that service in the Blueprint UI).

**Frontend on Vercel:**

1. Vercel → **Add New → Project** → import the repo.
2. Set **Root Directory** to `claimtracker/frontend`. Vercel detects
   Next.js, and `vercel.json` pins the install and build commands.
3. Add the environment variable
   `NEXT_PUBLIC_API_URL = https://claimtracker-api.onrender.com` for
   Production and Preview.
4. Deploy. If the project is named `claimtracker`, its URLs
   (`claimtracker.vercel.app`, `claimtracker-git-<branch>-<user>.vercel.app`)
   already match the default `ALLOWED_ORIGIN_REGEX`. If you use a different
   name, update that variable on the Render API service.

---

## After the first deploy: load the demo data

1. Sign in with the `BOOTSTRAP_ADMIN_*` account. Public **Register** only
   creates *user* accounts in production (`ALLOW_PRIVILEGED_SIGNUP=false`),
   so nobody can make themselves admin.
2. **Admin → Handbook** → upload `claimtracker/samples/policy_handbook.pdf`.
   This builds the FAISS index and seeds the 15 General Exclusions.
3. Register a *user* and submit the bills in `claimtracker/samples/`
   (`bill_accepted.pdf`, `bill_excluded.pdf`, `bill_amount_exceeded.pdf`,
   `bill_mismatch.pdf`).
4. Sign in with the `BOOTSTRAP_REVIEWER_*` account to work the NEEDS_REVIEW
   queue.

## Environment variables (backend)

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DATABASE_URL` | yes | – | Any `postgres://`, `postgresql://` or `postgresql+asyncpg://` URL |
| `SECRET_KEY` | yes | – | Render generates it (`generateValue`) |
| `GROQ_API_KEY` | yes | – | |
| `GROQ_MODEL` | no | `llama-3.3-70b-versatile` | |
| `APP_ENV` | no | `development` | Use `production` to turn off SQL echo |
| `EMBEDDING_BACKEND` | no | `fastembed` | or `sentence-transformers` |
| `ALLOWED_ORIGINS` | no | `http://localhost:3000` | Comma-separated exact origins |
| `ALLOWED_ORIGIN_REGEX` | no | – | For example `^https://claimtracker[a-z0-9-]*\.vercel\.app$` |
| `N8N_WEBHOOK_URL` | no | compose URL | Empty disables the webhook |
| `CONFIDENCE_THRESHOLD` | no | `0.70` | Below this, the claim goes to NEEDS_REVIEW |
| `ALLOW_PRIVILEGED_SIGNUP` | no | `true` | `render.yaml` sets `false`: public signup creates `user` only |
| `BOOTSTRAP_ADMIN_EMAIL` / `_PASSWORD` | no | – | Admin account created at startup if it doesn't exist |
| `BOOTSTRAP_REVIEWER_EMAIL` / `_PASSWORD` | no | – | Reviewer account created at startup if it doesn't exist |

## Free-tier caveats

- **Cold starts:** Render free services sleep after 15 idle minutes, and the
  first request takes ~30–60 s. Open `/health` a minute before a demo.
- **Ephemeral disk:** uploaded bill files don't survive a restart. Decisions,
  extracted fields and the handbook chunks are in Postgres, and the FAISS
  index rebuilds itself from there.
- **Render free Postgres expires after 30 days.** For a longer-lived demo,
  point `DATABASE_URL` at Neon or Supabase. The URL normaliser handles their
  `?sslmode=require` URLs.
- **Background tasks are in-process.** A restart in the middle of the
  pipeline can leave a claim in PROCESSING. See CHANGE_PLAN item 9.
