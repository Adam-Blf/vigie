"""Startup of vigie-models: refuse without a token, load and warm every model, then serve."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from models_fakes import TOKEN, TinyEmbedder, scorer
from vigie.config import Settings
from vigie.models_service import __main__ as entry
from vigie.models_service import loader
from vigie.models_service.loader import LoadedModels, load_models


def settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_no_token_no_service(capsys: pytest.CaptureFixture[str]) -> None:
    def never(_: Settings) -> LoadedModels:
        raise AssertionError("models must not load without a token")

    assert entry.main(settings(), loader=never) == 1
    assert "VIGIE_MODELS_TOKEN" in capsys.readouterr().err


def test_main_loads_then_serves_on_the_configured_ports() -> None:
    served: dict[str, Any] = {}

    def serve(app: FastAPI, **kwargs: Any) -> None:
        served["app"], served["kwargs"] = app, kwargs

    def serve_metrics(port: int, **kwargs: Any) -> None:
        served["metrics_port"] = port

    config = settings(models_token=SecretStr(TOKEN), models_port=8799, models_metrics_port=9799)
    code = entry.main(
        config,
        loader=lambda _: LoadedModels(TinyEmbedder(), scorer),
        serve=serve,
        serve_metrics=serve_metrics,
    )
    assert code == 0
    assert isinstance(served["app"], FastAPI)
    assert served["kwargs"]["port"] == 8799 and served["kwargs"]["server_header"] is False
    assert served["metrics_port"] == 9799


def test_load_models_warms_up_both_models() -> None:
    embedder = TinyEmbedder()
    seen: list[str] = []

    def score(text: str) -> float:
        seen.append(text)
        return 0.0

    models = load_models(settings(), lambda _: embedder, lambda _: score)
    assert models.embedder is embedder and models.scorer is score
    assert embedder.calls == [("query", 1)] and len(seen) == 1


def test_classifier_off_means_no_scorer() -> None:
    assert loader._classifier(settings(guard_classifier="off")) is None


def test_classifier_on_loads_the_onnx_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Path, int, int]] = []

    class Fake:
        def score(self, text: str) -> float:
            return 0.5

    def load(directory: Path, max_tokens: int, threads: int) -> Fake:
        calls.append((directory, max_tokens, threads))
        return Fake()

    monkeypatch.setattr(loader.InjectionClassifier, "load", staticmethod(load))
    score = loader._classifier(settings(guard_model_dir=Path("m"), guard_threads=1))
    assert score is not None and score("x") == 0.5
    assert calls == [(Path("m"), 512, 1)]
