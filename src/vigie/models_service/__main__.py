"""Run vigie-models: python -m vigie.models_service

Loads every model first, then serves. The token comes from VIGIE_MODELS_TOKEN and nothing
else; without it the service refuses to start rather than serve without authentication.
Metrics go to their own port (VIGIE_MODELS_METRICS_PORT) for Prometheus.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any

import uvicorn
from prometheus_client import start_http_server

from vigie.api import redaction
from vigie.config import Settings, get_settings
from vigie.models_service.app import Limits, create_app
from vigie.models_service.loader import LoadedModels, load_models
from vigie.models_service.metrics import ModelsMetrics

LOGGERS = ("vigie", "uvicorn", "uvicorn.error", "uvicorn.access")


def main(
    settings: Settings | None = None,
    loader: Callable[[Settings], LoadedModels] = load_models,
    serve: Callable[..., Any] = uvicorn.run,
    serve_metrics: Callable[..., Any] = start_http_server,
) -> int:
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    redaction.install(*LOGGERS)
    token = settings.models_token.get_secret_value() if settings.models_token else ""
    if not token:
        print("error: VIGIE_MODELS_TOKEN is not set, vigie-models will not start", file=sys.stderr)
        return 1
    models = loader(settings)
    metrics = ModelsMetrics()
    limits = Limits(
        max_texts=settings.models_max_texts,
        max_text_chars=settings.models_max_text_chars,
        max_inflight=settings.models_max_inflight,
    )
    serve_metrics(
        settings.models_metrics_port, addr=settings.models_host, registry=metrics.registry
    )
    # EN: one process on purpose: a second worker would load every model a second time.
    # FR : un seul processus exprès : un second worker chargerait tous les modèles deux fois.
    serve(
        create_app(models, token, metrics, limits),
        host=settings.models_host,
        port=settings.models_port,
        server_header=False,
        log_config=None,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - thin entry point
    raise SystemExit(main())
