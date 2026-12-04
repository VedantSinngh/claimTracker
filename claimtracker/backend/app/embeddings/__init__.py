"""
app/embeddings
──────────────
Pluggable text-embedding backends (Strategy pattern, mirroring `app/llm`).

Both backends run the same `all-MiniLM-L6-v2` model and expose the slice of
the SentenceTransformer `encode()` surface the RAG code uses, so the handbook
and RAG services never know which one is active.

  * `fastembed` (default) — ONNX Runtime, no PyTorch. ~150 MB resident, which
    is what lets the API run on a 512 MB free-tier instance.
  * `sentence-transformers` — the original PyTorch path. Needs
    `requirements-ml.txt`.

An index must be queried with the backend that built it. That holds
automatically per deployment, and `RAGService` rebuilds the index from the
chunks stored in the database whenever the on-disk artefacts are missing.
"""
from __future__ import annotations

from functools import lru_cache
from typing import List, Protocol, Sequence, Union

import numpy as np

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class Embedder(Protocol):
    def encode(
        self,
        sentences: Union[str, Sequence[str]],
        batch_size: int = 32,
        show_progress_bar: bool = False,
        normalize_embeddings: bool = True,
        convert_to_numpy: bool = True,
    ) -> np.ndarray: ...


def _l2_normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


class FastEmbedEmbedder:
    """all-MiniLM-L6-v2 through ONNX Runtime (fastembed)."""

    def __init__(self, model_name: str, cache_dir: str | None = None) -> None:
        from fastembed import TextEmbedding  # deferred: heavy import

        # fastembed names models by their Hugging Face repo id.
        if "/" not in model_name:
            model_name = f"sentence-transformers/{model_name}"
        self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)
        logger.info("embedder_loaded", backend="fastembed", model=model_name)

    def encode(
        self,
        sentences: Union[str, Sequence[str]],
        batch_size: int = 32,
        show_progress_bar: bool = False,
        normalize_embeddings: bool = True,
        convert_to_numpy: bool = True,
    ) -> np.ndarray:
        if isinstance(sentences, str):
            sentences = [sentences]
        vectors: List[np.ndarray] = list(
            self._model.embed(list(sentences), batch_size=batch_size)
        )
        matrix = np.vstack(vectors).astype("float32")
        return _l2_normalise(matrix) if normalize_embeddings else matrix


class SentenceTransformerEmbedder:
    """The original PyTorch backend (requires requirements-ml.txt)."""

    def __init__(self, model_name: str, cache_dir: str | None = None) -> None:
        from sentence_transformers import SentenceTransformer  # optional dependency

        self._model = SentenceTransformer(model_name, cache_folder=cache_dir)
        logger.info("embedder_loaded", backend="sentence-transformers", model=model_name)

    def encode(
        self,
        sentences: Union[str, Sequence[str]],
        batch_size: int = 32,
        show_progress_bar: bool = False,
        normalize_embeddings: bool = True,
        convert_to_numpy: bool = True,
    ) -> np.ndarray:
        return self._model.encode(
            sentences,
            batch_size=batch_size,
            show_progress_bar=show_progress_bar,
            normalize_embeddings=normalize_embeddings,
            convert_to_numpy=True,
        ).astype("float32")


@lru_cache
def get_embedder() -> Embedder:
    """Process-wide singleton: loading the model is the expensive part."""
    settings = get_settings()
    cache_dir = str(settings.EMBEDDING_CACHE_DIR) if settings.EMBEDDING_CACHE_DIR else None
    if settings.EMBEDDING_BACKEND == "sentence-transformers":
        return SentenceTransformerEmbedder(settings.EMBEDDING_MODEL, cache_dir)
    return FastEmbedEmbedder(settings.EMBEDDING_MODEL, cache_dir)


__all__ = ["Embedder", "get_embedder", "FastEmbedEmbedder", "SentenceTransformerEmbedder"]
