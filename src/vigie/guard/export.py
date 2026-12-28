"""Fetch the pinned ONNX export of the classifier and quantize it to int8.

Run once at image build time (`vigie-guard export`), in a builder stage that has the
`quant` extra; the runtime image only receives the three files written here.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from vigie.config import Settings
from vigie.guard.classifier import LABELS_FILE, MODEL_FILE, TOKENIZER_FILE

MANIFEST_FILE = "manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def labels_from_config(config: dict[str, Any]) -> dict[str, int]:
    return {str(label): int(index) for index, label in config["id2label"].items()}


def export_classifier(settings: Settings, out_dir: Path) -> dict[str, Any]:
    from huggingface_hub import hf_hub_download
    from onnxruntime.quantization import QuantType, quantize_dynamic

    repo, revision = settings.guard_classifier_repo, settings.guard_classifier_revision

    def fetch(name: str) -> Path:
        return Path(hf_hub_download(repo, f"onnx/{name}", revision=revision))

    out_dir.mkdir(parents=True, exist_ok=True)
    source = fetch("model.onnx")
    # Dynamic quantization needs no calibration set: weights go to int8, activations
    # are quantized on the fly. It is the variant that keeps accuracy on small encoders.
    quantize_dynamic(str(source), str(out_dir / MODEL_FILE), weight_type=QuantType.QInt8)
    shutil.copyfile(fetch("tokenizer.json"), out_dir / TOKENIZER_FILE)
    config = json.loads(fetch("config.json").read_text(encoding="utf-8"))
    labels = labels_from_config(config)
    (out_dir / LABELS_FILE).write_text(json.dumps(labels, indent=2), encoding="utf-8")
    manifest = {
        "repo": repo,
        "revision": revision,
        "source_bytes": source.stat().st_size,
        "files": {
            name: {"sha256": sha256(out_dir / name), "bytes": (out_dir / name).stat().st_size}
            for name in (MODEL_FILE, TOKENIZER_FILE, LABELS_FILE)
        },
    }
    (out_dir / MANIFEST_FILE).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
