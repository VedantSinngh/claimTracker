FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Outside /app so the docker-compose bind mount (./backend:/app) does not
    # hide the pre-downloaded model.
    EMBEDDING_CACHE_DIR=/opt/model_cache

# System dependencies for OCR (tesseract) and PDF rasterising (poppler).
# These are why the backend deploys as a Docker service on Render rather than
# on a native Python runtime, which has no tesseract binary.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the embedding model into the image: a cold start (Render free tier
# sleeps after 15 idle minutes) then never waits on a Hugging Face download.
RUN python -c "from fastembed import TextEmbedding; \
TextEmbedding('sentence-transformers/all-MiniLM-L6-v2', cache_dir='/opt/model_cache')"

COPY . .

RUN useradd --create-home --uid 1001 appuser \
    && mkdir -p /app/uploads /app/faiss_index \
    && chown -R appuser /app /opt/model_cache
USER appuser

EXPOSE 8000

# Render (and most PaaS) inject $PORT. Migrations run on every boot; they are
# idempotent, and this keeps the schema in step with the deployed code
# without a separate release step (Render's pre-deploy command is paid-only).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
