"""The API side of vigie-models: an HTTP client with short timeouts and a single retry.

A call that fails twice raises ModelsUnavailableError. The API turns it into a 503 with
Retry-After and never goes on without the model: a question whose guard score could not
be computed is refused, never answered unscreened (ADR 0004, fail closed).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx

from vigie.config import Settings
from vigie.models_service.schemas import EmbedKind
from vigie.retrieval.embeddings import (
    Embedded,
    Embedder,
    FastEmbedEmbedder,
    SparseVector,
    embedding_id,
)
from vigie.retrieval.models import profile_for

# EN: one retry, for a dropped connection or a restarting replica; more would only pile up.
# FR : une seule nouvelle tentative, pour une connexion coupée ou une réplique qui redémarre.
RETRIES = 1
RETRYABLE_STATUS = frozenset({502, 503, 504})


class ModelsUnavailableError(RuntimeError):
    """vigie-models did not answer; the caller must refuse, never continue without it."""


class EmbeddingMismatchError(RuntimeError):
    """vigie-models serves another embedding than the one this process was configured for."""


def expected_embedding_id(settings: Settings) -> str:
    """The id FastEmbedEmbedder.from_settings would give, computed without loading a model."""
    int8 = settings.dense_variant == "int8"
    return embedding_id(
        settings.dense_model,
        settings.sparse_model,
        settings.sparse_language,
        profile_for(settings.dense_model).passage_prefix,
        settings.dense_variant,
        settings.dense_max_tokens if int8 else None,
    )


def _embedded(raw: dict[str, Any]) -> Embedded:
    sparse = SparseVector(tuple(int(i) for i in raw["indices"]), tuple(raw["values"]))
    return Embedded(tuple(raw["dense"]), sparse)


class ModelsClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float = 5.0,
        connect_timeout_s: float = 0.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(timeout_s, connect=connect_timeout_s),
            transport=transport,
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> ModelsClient:
        if not settings.models_url or settings.models_token is None:
            raise ValueError("VIGIE_MODELS_URL and VIGIE_MODELS_TOKEN must both be set")
        return cls(
            settings.models_url,
            settings.models_token.get_secret_value(),
            timeout_s=settings.models_timeout_s,
            connect_timeout_s=settings.models_connect_timeout_s,
        )

    def _call(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        failure = "no attempt"
        for _ in range(RETRIES + 1):
            try:
                response = self._http.request(method, path, json=payload)
            except httpx.TransportError as exc:
                # EN: connect error or timeout: the type only, the message may hold a host.
                # FR : erreur de connexion ou délai dépassé : le type seul, sans l'hôte.
                failure = type(exc).__name__
                continue
            if response.status_code in RETRYABLE_STATUS:
                failure = f"HTTP {response.status_code}"
                continue
            if response.status_code != httpx.codes.OK:
                raise ModelsUnavailableError(f"vigie-models answered {response.status_code}")
            return response.json()
        raise ModelsUnavailableError(f"vigie-models unreachable on {path}: {failure}")

    def info(self) -> dict[str, Any]:
        result: dict[str, Any] = self._call("GET", "/v1/info")
        return result

    def wait_info(
        self, wait_s: float, sleep: Callable[[float], None] = time.sleep
    ) -> dict[str, Any]:
        """Info, asked again every 2 s while the service starts, for at most wait_s."""
        deadline = time.monotonic() + wait_s
        while True:
            try:
                return self.info()
            except ModelsUnavailableError:
                if time.monotonic() >= deadline:
                    raise
                sleep(2.0)

    def embed(self, texts: Sequence[str], kind: EmbedKind) -> list[Embedded]:
        body = self._call("POST", "/v1/embed", {"texts": list(texts), "kind": kind})
        return [_embedded(item) for item in body["items"]]

    def screen(self, text: str) -> float:
        return float(self._call("POST", "/v1/guard/screen", {"text": text})["score"])

    def ready(self) -> bool:
        """For the readiness probe of the API: one short call, no retry, never raises."""
        try:
            return self._http.get("/readyz").status_code == httpx.codes.OK
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        self._http.close()


class RemoteEmbedder:
    """The Embedder protocol of the retrieval package, answered by vigie-models."""

    def __init__(
        self, client: ModelsClient, embedding_id: str, dense_size: int, batch: int
    ) -> None:
        self._client = client
        self._id = embedding_id
        self._size = dense_size
        self._batch = batch

    @classmethod
    def connect(cls, client: ModelsClient, settings: Settings) -> RemoteEmbedder:
        """Wait for the service, then refuse it if it embeds with another model."""
        info = client.wait_info(settings.models_startup_wait_s)
        expected = expected_embedding_id(settings)
        if info["embedding_id"] != expected:
            # EN: vectors of another model would silently search the wrong collection.
            # FR : des vecteurs d'un autre modèle interrogeraient en silence la mauvaise collection.
            raise EmbeddingMismatchError(
                f"vigie-models embeds with {info['embedding_id']}, this API expects {expected}"
            )
        return cls(client, expected, int(info["dense_size"]), settings.models_max_texts)

    @property
    def embedding_id(self) -> str:
        return self._id

    @property
    def dense_size(self) -> int:
        return self._size

    def embed_documents(self, texts: Sequence[str]) -> list[Embedded]:
        items: list[Embedded] = []
        for start in range(0, len(texts), self._batch):
            items.extend(self._client.embed(texts[start : start + self._batch], "passage"))
        return items

    def embed_query(self, text: str) -> Embedded:
        return self._client.embed([text], "query")[0]


def search_embedder(settings: Settings) -> Embedder:
    """The embedder of the search: vigie-models when VIGIE_MODELS_URL is set, else local.

    The API pods and the ingestion job of the cluster set it, so no process but
    vigie-models ever holds the dense model (ADR 0004); the evaluation and the tests
    leave it empty and load the model themselves.
    """
    if settings.models_url:
        return RemoteEmbedder.connect(ModelsClient.from_settings(settings), settings)
    return FastEmbedEmbedder.from_settings(settings)
