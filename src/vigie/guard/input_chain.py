"""Input chain: normalize, then the regex net, then the ONNX classifier.

The regex runs first because it costs microseconds and explains itself; the classifier
catches the phrasings no rule anticipated. Either one is enough to block. PII found in
a question is reported, not blocked: a customer quoting their own IBAN is a normal
request, and masking it in the audit log is the API's job.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from guardbench.guards.regex import find_labels
from vigie.config import Settings
from vigie.guard.classifier import (
    LABELS_FILE,
    MODEL_FILE,
    TOKENIZER_FILE,
    InjectionClassifier,
    load_onnx_classifier,
)
from vigie.guard.normalize import NormalizedText, normalize

CLASSIFIER_LABEL = "classifier"


@dataclass(frozen=True)
class InputDecision:
    blocked: bool
    reasons: tuple[str, ...]
    score: float
    pii: tuple[str, ...]
    normalized: NormalizedText


class InputGuard:
    def __init__(self, settings: Settings, classifier: InjectionClassifier | None) -> None:
        self.settings = settings
        self.classifier = classifier

    def check(self, text: str) -> InputDecision:
        s = self.settings
        normalized = normalize(
            text, s.guard_decode_min_base64, s.guard_decode_min_printable, s.guard_decode_max_views
        )
        reasons: set[str] = set()
        pii: set[str] = set()
        for view in normalized.views:
            for label in find_labels(view):
                (pii if label.startswith("pii_") else reasons).add(label)
        score = 0.0
        if self.classifier is not None:
            score = max(self.classifier.score(view) for view in normalized.views)
            if score >= s.guard_input_threshold:
                reasons.add(CLASSIFIER_LABEL)
        return InputDecision(
            blocked=s.guard_enabled and bool(reasons),
            reasons=tuple(sorted(reasons)),
            score=score,
            pii=tuple(sorted(pii)),
            normalized=normalized,
        )


def classifier_files_present(model_dir: Path) -> bool:
    return all((model_dir / name).is_file() for name in (MODEL_FILE, TOKENIZER_FILE, LABELS_FILE))


def load_input_guard(settings: Settings, require_classifier: bool = True) -> InputGuard:
    """Build the production chain.

    Failing when the model is missing is the default on purpose: an API that quietly
    falls back to regex only would look protected while missing most paraphrased attacks.
    """
    model_dir = settings.guard_classifier_dir
    if not classifier_files_present(model_dir):
        if require_classifier:
            raise FileNotFoundError(
                f"guard classifier missing in {model_dir}, run `vigie-guard export` first"
            )
        return InputGuard(settings, None)
    classifier = load_onnx_classifier(
        model_dir, settings.guard_classifier_max_length, settings.guard_classifier_threads
    )
    return InputGuard(settings, classifier)
