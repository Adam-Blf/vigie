"""Light stand-ins for the vigie-models tests: no model file, no network."""

from __future__ import annotations

from collections.abc import Sequence

from vigie.retrieval.embeddings import Embedded, SparseVector

TOKEN = "test-service-token"  # noqa: S105 - a throwaway value of the tests


class TinyEmbedder:
    """Two-dimensional vectors that say whether the text was embedded as query or passage."""

    def __init__(self, embedding_id: str = "tiny-123456") -> None:
        self._id = embedding_id
        self.calls: list[tuple[str, int]] = []

    @property
    def embedding_id(self) -> str:
        return self._id

    @property
    def dense_size(self) -> int:
        return 2

    def embed_documents(self, texts: Sequence[str]) -> list[Embedded]:
        self.calls.append(("passage", len(texts)))
        return [Embedded((0.0, float(len(t))), SparseVector((1,), (0.5,))) for t in texts]

    def embed_query(self, text: str) -> Embedded:
        self.calls.append(("query", 1))
        return Embedded((1.0, float(len(text))), SparseVector((2, 3), (0.25, 0.75)))


def scorer(text: str) -> float:
    return 0.99 if "ignore" in text.lower() else 0.01
