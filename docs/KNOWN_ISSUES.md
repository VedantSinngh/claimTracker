# Known Issues

Status as of the `feat/deploy-render-vercel` branch. Each entry says what was
wrong, how it was found, what it broke, and how it was fixed.

Issues #1 and #2 were found by tests written during the close-out. Those tests
now pass, and they stay in the suite as regression tests.

---

## OPEN

Nothing is open. #1 and #2 below were fixed on `feat/deploy-render-vercel`,
together with #9 and #10, which were found while fixing them.

---

## RESOLVED on `feat/deploy-render-vercel`

### 1. `parse_general_exclusions` seeded *covered benefits* as exclusions ✅

**Was:** the first match for "General Exclusions" was the **table of
contents** line on page 1. The next 3000 characters (Sections 1–3, the
covered benefits) were parsed as exclusions, so `"1 hospitalisation"` was
seeded and **every hospitalisation claim was auto-rejected**.

**Fix** (`app/services/handbook_service.py`):
- `_find_exclusions_heading` prefers a `SECTION n: GENERAL EXCLUSIONS`
  heading line, then the *last* heading-only line, and only then any
  mention.
- The section is bounded by the next `SECTION n` heading or an all-caps
  label (`IMPORTANT:`), not by a fixed window.
- Items that wrap onto continuation lines are joined, so terms are complete
  ("… unless resulting from an accident causing bodily injury").

The real handbook now yields exactly its 15 exclusions. Regression tests:
`TestParseGeneralExclusionsRealLayout`, plus assertions in
`test_ingest_seeds_exclusions_from_the_handbook` that `hospitalisation`,
`room rent` and `surgeon fees` are absent. The 5 sample-pipeline tests that
failed are green.

### 2. Synonym expansion was dead for handbook-derived terms ✅

**Was:** `_SYNONYMS.get(excl_term)` was keyed on short canonical words, so
the long handbook phrases never matched. Generic fuzzy matching also ran
*before* synonyms, so "bariatric surgery" was reported as "cosmetic surgery"
because both contain "surgery".

**Fix** (`app/validators/exclusion_check.py`):
- An inverted `synonym → canonical` map is built once.
- Canonical keys are resolved to the stored phrase by whole-word
  containment, then `token_set_ratio`.
- Synonyms are checked **before** generic fuzzy matching.

Regression tests: `TestHandbookPhrasedExclusions`. "gastric bypass", "sleep
apnea", "IVF", "rhinoplasty" and "AIDS" each resolve to the right handbook
phrase.

### 9. Qualifier clauses and partial words caused false rejections ✅

Found while fixing #2, once the terms became full sentences. The diagnosis
"accident" matched both the dental exclusion ("… *unless* resulting from an
accident") and "aviation **accident**s". **Fix:** matching ignores
everything from `unless` / `other than` / `except` / `(` onward (the full
term is still reported), and all substring checks are whole-word.

### 10. Anyone could self-register as admin ✅

`/auth/register` accepted `role: "admin"` from any caller, so anyone who
could reach the API could make themselves admin.

**Fix:**
- `ALLOW_PRIVILEGED_SIGNUP` (`render.yaml` sets it to `false`) limits public
  signup to `user`.
- `BOOTSTRAP_ADMIN_*` / `BOOTSTRAP_REVIEWER_*` create privileged accounts
  at startup. This is idempotent.
- `GET /auth/signup-options` tells the register page which roles to offer.

Tests: `tests/integration/test_signup_policy.py`.

### 11. SQLite dev path: role ids stored as floats, so login crashed ✅

Found while running the app locally on `feat/model-monitoring`. Migrations
declared UUID columns as `postgresql.UUID(as_uuid=True)`, which SQLite
creates as a column typed `UUID`. That type name has *numeric* affinity, so
the all-digit role ids seeded by migration 0004 (`1111…`, `2222…`,
`3333…`) were stored as floats (`1.11e+31`). Reading a role then raised
`AttributeError: 'float' object has no attribute 'replace'`, which broke
register and login on the documented `alembic upgrade head` SQLite path.
Tests never saw it because they build tables with `create_all`, not the
migrations.

**Fix:** migrations 0001, 0002 and 0004 use `sa.Uuid()`. It renders native
`UUID` on Postgres, so existing databases are unchanged, and `CHAR(32)` on
SQLite. Verified with upgrade → downgrade → upgrade: role ids are now stored
as text.

---

## RESOLVED during this close-out

These were all live bugs found while getting the suite to run. None had ever
been caught, because **the CI workflow was in a directory GitHub does not read**
(see #3), so the test suite had apparently never been executed.

### 3. CI workflow was never discovered by GitHub Actions

`.github/workflows/ci.yml` lived at `claimtracker/.github/workflows/ci.yml`, but
Actions only reads `<repo-root>/.github/workflows/`. This repository's root is
one level *above* the project directory. The workflow has therefore never run.

**Fixed:** moved to `<repo-root>/.github/workflows/ci.yml` with every path
prefixed `claimtracker/`. If the project is ever hoisted to the repo root, drop
that prefix. (Hoisting is the tidier long-term layout — the README's
`git clone … claimtracker && cd claimtracker` assumes the repo root *is* the
project root — but it rewrites all 94 tracked paths, so it was left alone.)

**Update:** the project has since been hoisted to the repository root, so
the prefix is gone and GitHub now shows the README on the repo's front page.

### 4. `JSONB` columns broke every SQLite code path

Models and migration 0001 used `postgresql.JSONB` directly. SQLite's type
compiler cannot render it, so both `Base.metadata.create_all` (the whole test
suite) and `alembic upgrade head` on the documented SQLite dev path failed with
`CompileError: … can't render element of type JSONB`.

**Fixed:** added `app/models/types.py` with
`JSONColumn = JSON().with_variant(JSONB(), "postgresql")` — JSONB on Postgres,
JSON on SQLite — and used it in the three models and migration 0001.

### 5. Engine pool options crashed on SQLite

`app/core/database.py` passed `pool_size` / `max_overflow` unconditionally, with
a comment claiming SQLite ignores them. It does not: SQLAlchemy selects
StaticPool for aiosqlite and raises
`TypeError: Invalid argument(s) 'pool_size','max_overflow'`. The app could never
start against SQLite.

**Fixed:** `_engine_kwargs()` only adds the QueuePool options for
`postgresql://` URLs.

### 6. `GET /claims` failed for every claim (MissingGreenlet)

`ClaimRepository.list_claims` eager-loaded `documents` and `decisions` but not
`extracted_fields`, which `ClaimResponse` serialises. Pydantic then touched a
lazy relationship during response validation, outside the greenlet:

```
MissingGreenlet: greenlet_spawn has not been called; can't call await_only() here
```

**Fixed:** added `selectinload(Claim.extracted_fields)`. This one blocked the
Phase 7 "My claims" page, so it was fixed rather than deferred.

### 7. Four unpinned dependencies resolved to incompatible versions

`requirements.txt` pinned its direct dependencies but not these, so a fresh
install picked up releases that break the pinned stack:

| Package | Resolved to | Breakage | Pinned to |
|---|---|---|---|
| `numpy` | 2.5.4 | `import faiss` → `numpy.core.multiarray failed to import` (faiss-cpu 1.8.0 and torch 2.3.0 are NumPy 1.x ABI) | `1.26.4` |
| `scipy` | 1.18.1 | requires NumPy ≥ 2, pulling it back in transitively | `1.13.1` |
| `scikit-learn` | 1.9.1 | same | `1.5.0` |
| `transformers` | 4.57.6 | `cannot import name 'GenerationMixin' from 'transformers.generation'` with sentence-transformers 3.0.1 | `4.41.2` (+ `tokenizers==0.19.1`, `huggingface-hub==0.23.4`) |
| `bcrypt` | 5.0.0 | passlib 1.7.4 reads the removed `bcrypt.__about__`; its backend probe then fails, so **all password hashing raised** | `4.0.1` |

**Fixed:** all pinned in `requirements.txt` with the reason in a comment.

### 8. Tests leaked state into each other

The `db_session` fixture rolled back, but the services under test call
`commit()` themselves (`ClaimService`, `HandbookService`, `ReviewService`), so
their writes survived into later tests. A handbook ingested by one test left
`is_active=True`, which made the "no active handbook" RAG tests pass vacuously,
and committed claims skewed the pagination counts. 14 failures.

**Fixed:** `tests/conftest.py::reset_database` empties every table
(child-first via `sorted_tables`) and re-seeds roles before each test.

---

## Environment notes (not bugs)

- **Python version.** The project targets 3.11; this machine has only 3.13 and
  Anaconda 3.12, so `backend/.venv` is 3.12.7. CI still uses 3.11. The pinned
  stack installs cleanly on both, but 3.11 is what the Dockerfile and CI use.
- **`alembic.ini`** still carries a hardcoded
  `sqlalchemy.url = postgresql+asyncpg://…@localhost:5432/claimtracker`. It is
  harmless because `alembic/env.py` overwrites it from `settings.DATABASE_URL`,
  but it is misleading and could be removed.
- **Postgres-backed tests** (`tests/integration/test_analytics_postgres.py`)
  need Docker for testcontainers, or `POSTGRES_TEST_URL` as CI sets it. They
  skip automatically otherwise — they have **not** been executed on this
  machine yet, so the analytics assertions are unverified against a real
  Postgres. `analytics_service.py` sits at 47% coverage for that reason.
- **`passlib` emits a harmless warning** on every hash
  (`error reading bcrypt version`) even on bcrypt 4.0.1. Cosmetic.
