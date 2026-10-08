"""Build-time export of the deployed dense model: export once, copy only int8 and tokenizer."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from vigie.config import Settings
from vigie.deploy import dense_export
from vigie.quant.export import ExportedModel, variant_paths


def fake_exporter(calls: list[str]) -> dense_export.Exporter:
    def export(model: str, revision: str, out_dir: Path) -> ExportedModel:
        calls.append(f"{model}@{revision}")
        paths = variant_paths(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        paths.fp32.write_bytes(b"fp32 weights")
        paths.tokenizer.write_text("{}", encoding="utf-8")
        return paths

    return export


def quantize(paths: ExportedModel) -> Path:
    paths.int8.write_bytes(b"int8 weights")
    return paths.int8


def test_export_copies_int8_and_tokenizer_only_then_reuses_the_cache(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, quant_dir=tmp_path / "runtime")
    calls: list[str] = []
    out = io.StringIO()
    for _ in range(2):
        int8 = dense_export.export_dense(
            settings, tmp_path / "work", out, fake_exporter(calls), quantize
        )
    assert calls == [f"{settings.dense_model}@{settings.dense_model_revision}"]
    assert sorted(p.name for p in int8.parent.iterdir()) == ["model-int8.onnx", "tokenizer.json"]
    assert int8.parent.name == "intfloat-multilingual-e5-base"
    assert dense_export.sha256(int8) in out.getvalue()


def test_main_needs_exactly_one_work_dir(capsys: pytest.CaptureFixture[str]) -> None:
    assert dense_export.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_exports_into_the_given_work_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Path] = []

    def export(settings: Settings, work: Path, out: io.StringIO) -> Path:
        seen.append(work)
        return work

    monkeypatch.setattr(dense_export, "export_dense", export)
    assert dense_export.main([str(tmp_path)]) == 0
    assert seen == [tmp_path]


def test_per_channel_is_the_quantization_used(monkeypatch: pytest.MonkeyPatch) -> None:
    flags: list[bool] = []
    monkeypatch.setattr(
        dense_export, "quantize_int8", lambda paths, per_channel: flags.append(per_channel)
    )
    dense_export._per_channel(variant_paths(Path("x")))
    assert flags == [True]
