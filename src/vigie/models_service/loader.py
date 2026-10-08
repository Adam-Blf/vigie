"""Load the models vigie-models serves, once, at startup, and prove each one answers.

A service that announces itself ready before a first inference has gone through would
take traffic with a broken model file; the warm-up call also moves the slow first run of
ONNX Runtime out of the first real question.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from vigie.config import Settings
from vigie.guard.chain import Scorer
from vigie.guard.classifier import InjectionClassifier
from vigie.retrieval.embeddings import Embedder, FastEmbedEmbedder

log = logging.getLogger("vigie.models_service")

WARM_UP = "Qui porte la responsabilité ultime du risque lié aux TIC selon DORA ?"


@dataclass(frozen=True)
class LoadedModels:
    embedder: Embedder
    # EN: None when the guard classifier is switched off: screening then answers 503.
    # FR : None quand le classifieur est coupé : le contrôle répond alors 503.
    scorer: Scorer | None


EmbedderFactory = Callable[[Settings], Embedder]
ScorerFactory = Callable[[Settings], "Scorer | None"]


def _classifier(settings: Settings) -> Scorer | None:
    if settings.guard_classifier == "off":
        return None
    classifier = InjectionClassifier.load(
        settings.guard_model_dir, settings.guard_max_tokens, settings.guard_threads
    )
    return classifier.score


def load_models(
    settings: Settings,
    embedder_factory: EmbedderFactory = FastEmbedEmbedder.from_settings,
    scorer_factory: ScorerFactory = _classifier,
) -> LoadedModels:
    # EN: a model that cannot load or answer stops the process here, never at the first question.
    # FR : un modèle qui ne charge pas ou ne répond pas arrête le processus ici, pas en production.
    embedder = embedder_factory(settings)
    embedder.embed_query(WARM_UP)
    scorer = scorer_factory(settings)
    if scorer is not None:
        scorer(WARM_UP)
    log.info("models loaded: %s, guard=%s", embedder.embedding_id, scorer is not None)
    return LoadedModels(embedder, scorer)
