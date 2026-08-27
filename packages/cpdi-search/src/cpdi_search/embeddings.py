"""Embedding-provider contract implementation used by deterministic tests."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections.abc import Sequence

from cpdi_search.common import validate_embeddings

TOKEN_RE = re.compile(r"\w+", re.UNICODE)


class DeterministicFakeEmbeddingProvider:
    """Feature-hashed lexical vectors with stable cross-process output."""

    provider_id = "deterministic-fake"
    model = "feature-hash-v1"

    def __init__(self, dimensions: int = 32) -> None:
        if dimensions < 2 or dimensions > 4096:
            raise ValueError("EMBEDDING_DIMENSIONS_INVALID")
        self.dimensions = dimensions
        self.received_batches: list[tuple[str, ...]] = []

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        batch = tuple(str(text) for text in texts)
        self.received_batches.append(batch)
        vectors: list[list[float]] = []
        for text in batch:
            normalized = unicodedata.normalize("NFKC", text).casefold()
            vector = [0.0] * self.dimensions
            tokens = TOKEN_RE.findall(normalized)
            for token in tokens:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                position = int.from_bytes(digest[:8], "big") % self.dimensions
                sign = 1.0 if digest[8] & 1 else -1.0
                vector[position] += sign
            norm = math.sqrt(sum(value * value for value in vector))
            if norm:
                vector = [value / norm for value in vector]
            vectors.append(vector)
        return vectors


class CheckedEmbeddingProvider:
    """Validate an injected provider at the P16 boundary."""

    def __init__(self, provider: object) -> None:
        self._provider = provider
        self.provider_id = str(provider.provider_id)
        self.model = str(provider.model)
        self.dimensions = int(provider.dimensions)

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        raw = self._provider.embed(texts)  # type: ignore[attr-defined]
        return validate_embeddings(raw, len(texts), self.dimensions)


__all__ = ["CheckedEmbeddingProvider", "DeterministicFakeEmbeddingProvider"]
