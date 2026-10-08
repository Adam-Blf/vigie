"""python -m vigie.api with VIGIE_MODELS_URL: no model in the process, the service probed."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from models_fakes import TOKEN, TinyEmbedder
from vigie.api import __main__ as api_main
from vigie.config import Settings, get_settings
from vigie.guard.factory import build_input_guard
from vigie.models_service.client import ModelsClient, RemoteEmbedder
from vigie.rag.static_retriever import StaticRetriever
from vigie.retrieval.embeddings import Embedder


def test_main_wires_the_remote_embedder_guard_and_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = {
        "VIGIE_DB_PATH": str(tmp_path / "v.sqlite3"),
        "VIGIE_AUDIT_DIR": str(tmp_path / "audit"),
        "VIGIE_LLM_PROVIDER": "fake",
        "VIGIE_MODELS_URL": "http://models:8720",
        "VIGIE_MODELS_TOKEN": TOKEN,
        "VIGIE_DRIFT_REFERENCE_PATH": str(tmp_path / "none.npy"),
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    connected: list[ModelsClient] = []

    def connect(client: ModelsClient, settings: Settings) -> TinyEmbedder:
        connected.append(client)
        return TinyEmbedder()

    def no_local_model(settings: Settings) -> None:
        raise AssertionError("the API must not load a model when vigie-models is set")

    used: list[Embedder | None] = []

    @contextmanager
    def retriever(settings: Settings, *, embedder: Embedder | None) -> Iterator[StaticRetriever]:
        used.append(embedder)
        yield StaticRetriever([])

    monkeypatch.setattr(api_main, "open_retriever", retriever)
    monkeypatch.setattr(RemoteEmbedder, "connect", staticmethod(connect))
    monkeypatch.setattr(api_main.FastEmbedEmbedder, "from_settings", no_local_model)
    served: dict[str, Any] = {}
    monkeypatch.setattr(api_main.uvicorn, "run", lambda app, **kw: served.update(app=app))
    get_settings.cache_clear()
    try:
        assert api_main.main() == 0
    finally:
        get_settings.cache_clear()
    assert len(connected) == 1 and isinstance(used[0], TinyEmbedder)
    ready = TestClient(served["app"]).get("/readyz").json()
    assert ready["checks"]["models"] is False


def test_without_models_url_nothing_remote_is_built() -> None:
    assert api_main._models(Settings(_env_file=None)) == (None, None, {})


def test_guard_factory_takes_a_remote_scorer_unless_the_classifier_is_off() -> None:
    def remote(text: str) -> float:
        return 0.7

    chain = build_input_guard(Settings(_env_file=None, guard_input_threshold=0.6), remote)
    assert chain.scorer is remote and chain.threshold == 0.6
    off = build_input_guard(Settings(_env_file=None, guard_classifier="off"), remote)
    assert off.scorer is None
