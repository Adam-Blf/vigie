"""Builds the input chain from the settings.

With the classifier switched on (the default), a missing model is a startup error, not a
silent fallback to the regex: an API that quietly lost half its guard would look healthy
while letting paraphrased attacks through. With vigie-models (ADR 0004) the score comes
from the shared service instead, through the scorer the caller passes.
"""

from __future__ import annotations

from vigie.config import Settings
from vigie.guard.chain import InputChain, Scorer
from vigie.guard.classifier import InjectionClassifier


def build_input_guard(settings: Settings, scorer: Scorer | None = None) -> InputChain:
    if settings.guard_classifier == "off":
        return InputChain()
    if scorer is not None:
        # EN: a remote scorer raises when vigie-models is gone; the API refuses (fail closed).
        # FR : un score distant lève une erreur sans vigie-models ; l'API refuse la question.
        return InputChain(scorer=scorer, threshold=settings.guard_input_threshold)
    classifier = InjectionClassifier.load(
        settings.guard_model_dir, settings.guard_max_tokens, settings.guard_threads
    )
    return InputChain(scorer=classifier.score, threshold=settings.guard_input_threshold)
