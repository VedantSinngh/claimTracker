"""
app/core/config.py
──────────────────
Central configuration loaded from environment variables via pydantic-settings.
Never import os.environ directly elsewhere in the app — use `get_settings()`.
"""
from functools import lru_cache
from pathlib import Path
from typing import List, Literal, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ────────────────────────────────────────────────────────
    APP_ENV: str = "development"
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # ── Signup policy ──────────────────────────────────────────────
    # When False, /auth/register only creates plain `user` accounts; reviewers
    # and admins come from the BOOTSTRAP_* accounts below. Leave True only
    # for local/demo use: anyone reaching the API could otherwise make
    # themselves admin.
    ALLOW_PRIVILEGED_SIGNUP: bool = True
    # Optional accounts created (once) at startup. A password is required for
    # each; nothing is created when the email is empty.
    BOOTSTRAP_ADMIN_EMAIL: str = ""
    BOOTSTRAP_ADMIN_PASSWORD: str = ""
    BOOTSTRAP_REVIEWER_EMAIL: str = ""
    BOOTSTRAP_REVIEWER_PASSWORD: str = ""

    # ── Database ───────────────────────────────────────────────────
    DATABASE_URL: str

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalise_database_url(cls, v: str) -> str:
        """
        Accept the URL shapes hosting providers hand out.

        Render / Heroku / Neon give `postgres://` or `postgresql://` URLs,
        often with `?sslmode=require`. The app needs the asyncpg driver, and
        asyncpg rejects `sslmode` (it takes `ssl`), so rewrite both here once
        instead of asking whoever deploys to hand-edit the connection string.
        """
        if not isinstance(v, str):
            return v
        if v.startswith("postgres://"):
            v = "postgresql+asyncpg://" + v[len("postgres://"):]
        elif v.startswith("postgresql://"):
            v = "postgresql+asyncpg://" + v[len("postgresql://"):]
        if v.startswith("postgresql+asyncpg://") and "sslmode=" in v:
            parts = urlsplit(v)
            query = []
            for key, value in parse_qsl(parts.query):
                if key == "sslmode":
                    if value in ("require", "verify-ca", "verify-full"):
                        query.append(("ssl", "require"))
                else:
                    query.append((key, value))
            v = urlunsplit(parts._replace(query=urlencode(query)))
        return v

    # ── Groq ───────────────────────────────────────────────────────
    GROQ_API_KEY: str
    # llama3-70b-8192 was decommissioned by Groq; this is its successor.
    GROQ_MODEL: str = "llama-3.3-70b-versatile"

    # ── Embeddings / FAISS ─────────────────────────────────────────
    EMBEDDING_MODEL: str = "all-MiniLM-L6-v2"
    # fastembed = ONNX Runtime (default, ~150 MB RAM);
    # sentence-transformers = PyTorch (needs requirements-ml.txt).
    EMBEDDING_BACKEND: Literal["fastembed", "sentence-transformers"] = "fastembed"
    # Where model weights are cached. The Docker image pre-downloads into it
    # at build time so a cold start never waits on Hugging Face.
    EMBEDDING_CACHE_DIR: Optional[Path] = None
    FAISS_INDEX_DIR: Path = Path("./faiss_index")
    RAG_TOP_K: int = 5
    CONFIDENCE_THRESHOLD: float = 0.70

    # ── OCR ────────────────────────────────────────────────────────
    TESSERACT_CMD: str = "/usr/bin/tesseract"

    # ── Uploads ────────────────────────────────────────────────────
    UPLOAD_DIR: Path = Path("./uploads")
    MAX_UPLOAD_SIZE_MB: int = 20

    # ── n8n ────────────────────────────────────────────────────────
    N8N_WEBHOOK_URL: str = "http://n8n:5678/webhook/claim-decided"

    # ── CORS ───────────────────────────────────────────────────────
    ALLOWED_ORIGINS: str = "http://localhost:3000"
    # Optional regex for origins that cannot be listed up front — Vercel
    # preview deployments get a fresh hostname per branch/commit, e.g.
    # ^https://claimtracker[a-z0-9-]*\.vercel\.app$
    ALLOWED_ORIGIN_REGEX: Optional[str] = None

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_allowed_origins(cls, v: str) -> str:
        return v  # kept as string; split in main.py

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"


@lru_cache
def get_settings() -> Settings:
    """Return a cached singleton — safe to call from any module."""
    return Settings()  # type: ignore[call-arg]
