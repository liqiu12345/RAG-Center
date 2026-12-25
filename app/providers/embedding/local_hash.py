from __future__ import annotations

import hashlib
import math
import re

from app.providers.embedding.base import EmbeddingProvider


class LocalHashEmbeddingProvider(EmbeddingProvider):
    """Deterministic bag-of-tokens embedding for local/dev when DeepSeek has no embed API."""

    def __init__(self, *, dimensions: int = 384) -> None:
        self.dimensions = max(32, dimensions)

    def _tokenize(self, text: str) -> list[str]:
        return [t for t in re.findall(r"[\w\u4e00-\u9fff]+", text.lower()) if t]

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = self._tokenize(text)
        if not tokens:
            tokens = ["empty"]
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    async def embed_query(self, query: str) -> list[float]:
        return self._embed_one(query)
