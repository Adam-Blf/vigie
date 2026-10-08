"""Run the API: python -m vigie.api

Everything comes from the settings (VIGIE_*): the retriever (Qdrant, or static passages
for a measurement), the LLM provider through the bundle, and the guard chain. Nothing a
request carries can change any of them. The server binds 127.0.0.1 unless VIGIE_HOST says
otherwise, and does not announce itself in a Server header.

When the drift reference exists (vigie-drift build-reference), the retriever's embedder
is wrapped so every searched question also lands, as a vector only, in the drift window.

With VIGIE_MODELS_URL set (ADR 0004), the process loads no model: embeddings and guard
scores come from vigie-models, and a missing service turns every question into a 503.
"""

from __future__ import annotations

import logging
from contextlib import ExitStack

import uvicorn

from vigie.api import redaction
from vigie.api.app import create_app
from vigie.api.drift import load_monitor, tap
from vigie.api.factory import build_state
from vigie.api.probes import Probe
from vigie.config import Settings, get_settings
from vigie.guard.chain import Scorer
from vigie.guard.factory import build_input_guard
from vigie.models_service.client import ModelsClient, RemoteEmbedder
from vigie.retrieval.embeddings import Embedder, FastEmbedEmbedder
from vigie.retrieval.factory import open_retriever

LOGGERS = ("vigie", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx")


def _models(settings: Settings) -> tuple[ModelsClient | None, Scorer | None, dict[str, Probe]]:
    """The vigie-models client, its guard scorer and its readiness probe, when configured."""
    if not settings.models_url:
        return None, None, {}
    client = ModelsClient.from_settings(settings)
    return client, client.screen, {"models": client.ready}


def main() -> int:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    redaction.install(*LOGGERS)
    drift = load_monitor(settings)
    client, scorer, probes = _models(settings)
    embedder: Embedder | None = None
    if settings.retriever == "qdrant":
        base: Embedder = (
            RemoteEmbedder.connect(client, settings)
            if client is not None
            else FastEmbedEmbedder.from_settings(settings)
        )
        embedder, drift = tap(base, drift)
    with ExitStack() as stack:
        retriever = stack.enter_context(open_retriever(settings, embedder=embedder))
        guard = build_input_guard(settings, scorer)
        state = build_state(
            settings,
            input_guard=guard,
            retriever=retriever,
            drift=drift,
            probes=probes,
            on_close=[client.close] if client is not None else None,
        )
        uvicorn.run(
            create_app(state),
            host=settings.host,
            port=settings.port,
            server_header=False,
            log_config=None,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
