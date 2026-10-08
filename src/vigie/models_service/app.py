"""The HTTP face of vigie-models: embed, screen, info, and the two probes.

Every /v1 route needs the shared token, checked before the body is read, so a caller
without it cannot make the service parse a megabyte. Inference runs in the worker
threads of FastAPI, at most `max_inflight` at a time: on two cores, more would only make
every call slower. A call that waits too long for its turn gets a 503 the client retries.
"""

from __future__ import annotations

import hmac
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from vigie.models_service.loader import LoadedModels
from vigie.models_service.metrics import ModelsMetrics
from vigie.models_service.schemas import (
    EmbeddedOut,
    EmbedIn,
    EmbedOut,
    InfoOut,
    ScreenIn,
    ScreenOut,
)
from vigie.retrieval.embeddings import Embedded

# EN: largest body accepted on /v1, a little above 64 texts of 20 000 characters as JSON.
# FR : plus gros corps accepté sur /v1, un peu plus que 64 textes de 20 000 caractères en JSON.
MAX_BODY_BYTES = 4 * 1024 * 1024
# EN: metric label of a path; any other path counts as "other", so labels stay few.
# FR : étiquette de métrique d'un chemin ; tout autre chemin compte comme « other ».
ENDPOINTS = frozenset({"/healthz", "/readyz", "/v1/info", "/v1/embed", "/v1/guard/screen"})


@dataclass(frozen=True)
class Limits:
    max_texts: int = 64
    max_text_chars: int = 20000
    max_inflight: int = 2
    # EN: how long a call may wait for a free inference slot before it is answered 503.
    # FR : attente maximale d'une place d'inférence avant de répondre 503.
    queue_timeout_s: float = 10.0


def _out(item: Embedded) -> EmbeddedOut:
    return EmbeddedOut(
        dense=list(item.dense), indices=list(item.sparse.indices), values=list(item.sparse.values)
    )


def _authorized(header: str | None, token: str) -> bool:
    # EN: constant-time comparison, so the answer time says nothing about the token.
    # FR : comparaison en temps constant, le délai de réponse ne révèle rien du jeton.
    expected = f"Bearer {token}".encode()
    return header is not None and hmac.compare_digest(header.encode(), expected)


def create_app(
    models: LoadedModels, token: str, metrics: ModelsMetrics, limits: Limits | None = None
) -> FastAPI:
    if not token:
        raise ValueError("vigie-models needs a non-empty service token")
    limits = limits or Limits()
    slots = threading.BoundedSemaphore(limits.max_inflight)
    app = FastAPI(title="vigie-models", docs_url=None, redoc_url=None, openapi_url=None)
    metrics.ready.set(1)

    @app.middleware("http")
    async def gate(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        started = time.perf_counter()
        if path.startswith("/v1/"):
            length = request.headers.get("content-length", "0")
            if not _authorized(request.headers.get("authorization"), token):
                response: Response = JSONResponse({"error": "unauthorized"}, status_code=401)
            elif not length.isdigit() or int(length) > MAX_BODY_BYTES:
                response = JSONResponse({"error": "too_large"}, status_code=413)
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
        endpoint = path if path in ENDPOINTS else "other"
        metrics.requests.labels(endpoint, str(response.status_code)).inc()
        metrics.latency.labels(endpoint).observe(time.perf_counter() - started)
        return response

    def run_slot() -> None:
        if not slots.acquire(timeout=limits.queue_timeout_s):
            raise HTTPException(503, "busy", headers={"Retry-After": "1"})

    def check_texts(texts: list[str]) -> None:
        if len(texts) > limits.max_texts or any(len(t) > limits.max_text_chars for t in texts):
            raise HTTPException(413, "too many texts or a text too long")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict[str, str]:
        # EN: models load before the server starts, so being reachable means being ready.
        # FR : les modèles chargent avant le serveur, être joignable veut dire être prêt.
        return {"status": "ready"}

    @app.get("/v1/info", response_model=InfoOut)
    def info() -> InfoOut:
        embedder = models.embedder
        return InfoOut(
            embedding_id=embedder.embedding_id,
            dense_size=embedder.dense_size,
            guard=models.scorer is not None,
        )

    @app.post("/v1/embed", response_model=EmbedOut)
    def embed(body: EmbedIn) -> EmbedOut:
        check_texts(body.texts)
        run_slot()
        try:
            embedder = models.embedder
            if body.kind == "query":
                items = [embedder.embed_query(text) for text in body.texts]
            else:
                items = embedder.embed_documents(body.texts)
        finally:
            slots.release()
        metrics.texts.labels("/v1/embed").inc(len(body.texts))
        return EmbedOut(embedding_id=models.embedder.embedding_id, items=[_out(i) for i in items])

    @app.post("/v1/guard/screen", response_model=ScreenOut)
    def screen(body: ScreenIn) -> ScreenOut:
        check_texts([body.text])
        if models.scorer is None:
            # EN: no classifier loaded: say so, the API then refuses the question (fail closed).
            # FR : pas de classifieur chargé : on le dit, l'API refuse alors la question.
            raise HTTPException(503, "guard classifier off")
        run_slot()
        try:
            score = float(models.scorer(body.text))
        finally:
            slots.release()
        metrics.texts.labels("/v1/guard/screen").inc()
        return ScreenOut(score=score)

    return app
