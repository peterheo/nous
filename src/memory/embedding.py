"""Embedding model wrapper for vector search."""

from functools import cached_property
import numpy as np
from sentence_transformers import SentenceTransformer

from src.config import get_config


class EmbeddingModel:
    """CPU-based embedding model for memory chunk encoding."""

    def __init__(self):
        config = get_config().section("models.embedding")
        self._model_name = config.get("name", "nomic-ai/nomic-embed-text-v1.5")
        self._device = config.get("device", "cpu")
        self._batch_size = config.get("batch_size", 32)

    @cached_property
    def _model(self) -> SentenceTransformer:
        return SentenceTransformer(self._model_name, device=self._device)

    @property
    def dimension(self) -> int:
        config = get_config().section("memory.qdrant")
        return config.get("vector_size", 768)

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.array([]).reshape(0, self.dimension)
        embeddings = self._model.encode(
            texts,
            batch_size=self._batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return embeddings

    def encode_single(self, text: str) -> np.ndarray:
        return self.encode([text])[0]


embedding_model: EmbeddingModel | None = None


def get_embedding_model() -> EmbeddingModel:
    global embedding_model
    if embedding_model is None:
        embedding_model = EmbeddingModel()
    return embedding_model
