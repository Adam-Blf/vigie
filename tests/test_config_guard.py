import pytest
from pydantic import ValidationError

from vigie.config import Settings


def test_guard_targets_match_the_brief() -> None:
    settings = Settings(_env_file=None)
    assert settings.guard_target_recall_direct == 0.90
    assert settings.guard_target_fpr_benign == 0.02
    assert settings.guard_target_fpr_benign_tricky == 0.10
    assert settings.guard_target_p95_ms == 200.0
    assert len(settings.guard_classifier_revision) == 40


def test_classifier_window_cannot_exceed_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIGIE_GUARD_CLASSIFIER_MAX_LENGTH", "1024")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
