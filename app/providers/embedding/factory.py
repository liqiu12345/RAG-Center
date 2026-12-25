from __future__ import annotations

import httpx

from app.core.config import settings
from app.providers.embedding.base import EmbeddingProvider
from app.providers.embedding.local_hash import LocalHashEmbeddingProvider
from app.providers.embedding.openai_compatible import OpenAICompatibleEmbeddingProvider


def build_embedding_provider(
    *,
    client: httpx.AsyncClient | None = None,
) -> EmbeddingProvider:
    provider = (settings.embedding_provider or "openai_compatible").strip().lower()
    if provider in {"local_hash", "hash", "local"}:
        return LocalHashEmbeddingProvider(dimensions=settings.embedding_dimensions)
    return OpenAICompatibleEmbeddingProvider(client=client)
