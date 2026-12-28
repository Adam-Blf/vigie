"""The API side of vigie-models: one retry, then a clear refusal; no silent model swap."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from models_fakes import TOKEN
from vigie.config import Settings
from vigie.models_service.client import (
    EmbeddingMismatchError,
    ModelsClient,
    ModelsUnavailableError,
    RemoteEmbedder,
    expected_embedding_id,
)
from vigie.retrieval.embeddings import FastEmbedEmbedder

Handler = Callable[[httpx.Request], httpx.Response]
ITEM = {"dense": [0.5, 0.5], "indices": [7], "values": [1.5]}


def make(handler: Handler) -> ModelsClient:
    return ModelsClient("http://models:8720/", TOKEN, transport=httpx.MockTransport(handler))


def scripted(*responses: httpx.Response | Exception) -> tuple[Handler, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        nxt = queue.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    return handler, seen


def settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_screen_sends_the_token_and_reads_the_score() -> None:
    handler, seen = scripted(httpx.Response(200, json={"score": 0.75}))
    assert make(handler).screen("hello") == 0.75
    assert seen[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert seen[0].url.path == "/v1/guard/screen"
    assert json.loads(seen[0].content) == {"text": "hello"}


@pytest.mark.parametrize(
    "first", [httpx.Response(503), httpx.ConnectError("refused"), httpx.ReadTimeout("slow")]
)
def test_one_failure_is_retried_once(first: httpx.Response | Exception) -> None:
    handler, seen = scripted(first, httpx.Response(200, json={"score": 0.1}))
    assert make(handler).screen("x") == 0.1
    assert len(seen) == 2


def test_two_failures_raise_without_leaking_the_host() -> None:
    handler, seen = scripted(httpx.ConnectError("models:8720 refused"), httpx.Response(502))
    with pytest.raises(ModelsUnavailableError) as caught:
        make(handler).screen("x")
    assert len(seen) == 2
    assert "HTTP 502" in str(caught.value) and "models:8720" not in str(caught.value)


def test_a_client_error_is_not_retried() -> None:
    handler, seen = scripted(httpx.Response(401))
    with pytest.raises(ModelsUnavailableError, match="401"):
        make(handler).screen("x")
    assert len(seen) == 1


def test_embed_maps_items_back_to_vectors() -> None:
    handler, seen = scripted(httpx.Response(200, json={"embedding_id": "e", "items": [ITEM]}))
    [item] = make(handler).embed(["q"], "query")
    assert item.dense == (0.5, 0.5) and item.sparse.indices == (7,)
    assert json.loads(seen[0].content) == {"texts": ["q"], "kind": "query"}


def test_wait_info_retries_until_the_service_answers() -> None:
    info = {"embedding_id": "e", "dense_size": 2, "guard": True}
    handler, _ = scripted(httpx.Response(503), httpx.Response(503), httpx.Response(200, json=info))
    pauses: list[float] = []
    assert make(handler).wait_info(60, sleep=pauses.append) == info
    assert pauses == [2.0]


def test_wait_info_gives_up_at_the_deadline() -> None:
    handler, _ = scripted(httpx.Response(503), httpx.Response(503))
    with pytest.raises(ModelsUnavailableError):
        make(handler).wait_info(0, sleep=lambda _: None)


def test_ready_never_raises() -> None:
    assert make(lambda _: httpx.Response(200)).ready() is True
    assert make(lambda _: httpx.Response(503)).ready() is False

    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    client = make(down)
    assert client.ready() is False
    client.close()


def test_from_settings_needs_url_and_token() -> None:
    with pytest.raises(ValueError, match="VIGIE_MODELS_URL"):
        ModelsClient.from_settings(settings(models_url="http://models:8720"))
    client = ModelsClient.from_settings(
        settings(models_url="http://models:8720", models_token=SecretStr(TOKEN))
    )
    client.close()


@pytest.mark.parametrize("variant", ["int8", "fp32"])
def test_expected_id_matches_the_local_embedder(variant: str) -> None:
    config = settings(dense_variant=variant)

    def dense(model: str, cache: str | None) -> Any:
        return object()

    local = FastEmbedEmbedder(
        config.dense_model,
        config.sparse_model,
        config.sparse_language,
        dense_factory=dense,
        sparse_factory=lambda *a: object(),
        variant=variant,
        window=config.dense_max_tokens if variant == "int8" else None,
    )
    assert expected_embedding_id(config) == local.embedding_id


def test_connect_refuses_a_service_with_another_model() -> None:
    info = {"embedding_id": "other-model-000000", "dense_size": 2, "guard": True}
    client = make(lambda _: httpx.Response(200, json=info))
    with pytest.raises(EmbeddingMismatchError, match="other-model"):
        RemoteEmbedder.connect(client, settings())


def test_remote_embedder_batches_passages_and_embeds_queries_one_by_one() -> None:
    config = settings(models_max_texts=2)
    info = {"embedding_id": expected_embedding_id(config), "dense_size": 2, "guard": True}
    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/info":
            return httpx.Response(200, json=info)
        texts = json.loads(request.content)["texts"]
        sizes.append(len(texts))
        return httpx.Response(200, json={"embedding_id": "e", "items": [ITEM] * len(texts)})

    embedder = RemoteEmbedder.connect(make(handler), config)
    assert embedder.embedding_id == info["embedding_id"] and embedder.dense_size == 2
    assert len(embedder.embed_documents(["a", "b", "c"])) == 3
    assert embedder.embed_query("q").sparse.values == (1.5,)
    assert sizes == [2, 1, 1]


def test_search_embedder_is_remote_only_when_the_service_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from vigie.models_service import client as module

    monkeypatch.setattr(module.FastEmbedEmbedder, "from_settings", lambda s: "local")
    monkeypatch.setattr(module.RemoteEmbedder, "connect", lambda c, s: "remote")
    assert module.search_embedder(settings()) == "local"
    remote = settings(models_url="http://models:8720", models_token=SecretStr(TOKEN))
    assert module.search_embedder(remote) == "remote"
