"""Validation boundary for injected embedding providers."""

from __future__ import annotations

from collections.abc import Sequence

from cpdi_search.common import validate_embeddings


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


__all__ = ["CheckedEmbeddingProvider"]
