"""Build-time export of the deployed dense model, for the image and for the CI.

    python -m vigie.deploy.dense_export <work dir>

Exports the model of the settings at its pinned revision to ONNX fp32, quantizes it to
int8 with one scale per output channel (the export measured as run o of
docs/evaluation.md), then copies only the int8 file and the tokenizer to the folder the
runtime reads, `<VIGIE_QUANT_DIR>/<model slug>/`. The fp32 file (1.1 GB for e5-base)
stays in the work dir, a build cache, and never reaches an image.

torch is needed here and nowhere else: the models stage of the Dockerfile and the CI
install a CPU build of it for this step only.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from vigie.config import Settings, get_settings
from vigie.quant.export import ExportedModel, export_fp32, quantize_int8, variant_paths
from vigie.retrieval.onnx_dense import model_dir, model_slug

Exporter = Callable[[str, str, Path], ExportedModel]
Quantizer = Callable[[ExportedModel], Path]


def _per_channel(paths: ExportedModel) -> Path:
    return quantize_int8(paths, per_channel=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def export_dense(
    settings: Settings,
    work_dir: Path,
    out: TextIO,
    exporter: Exporter = export_fp32,
    quantizer: Quantizer = _per_channel,
) -> Path:
    """The int8 file in the runtime folder; exported only when the work dir lacks it."""
    revision = settings.dense_model_revision
    # EN: the revision is in the folder name, so a new pin never reuses an old export.
    # FR : la révision est dans le nom du dossier, un nouvel épinglage ne reprend jamais l'ancien.
    work = work_dir / f"{model_slug(settings.dense_model)}-{revision[:12]}"
    paths = variant_paths(work)
    if not (paths.int8.is_file() and paths.tokenizer.is_file()):
        paths = exporter(settings.dense_model, revision, work)
        quantizer(paths)
    target = model_dir(settings.quant_dir, settings.dense_model)
    target.mkdir(parents=True, exist_ok=True)
    for source in (paths.int8, paths.tokenizer):
        shutil.copyfile(source, target / source.name)
    int8 = target / paths.int8.name
    out.write(f"{settings.dense_model}@{revision[:12]} int8 sha256={sha256(int8)}\n")
    return int8


def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m vigie.deploy.dense_export <work dir>", file=sys.stderr)
        return 2
    export_dense(get_settings(), Path(args[0]), out)
    return 0


if __name__ == "__main__":  # pragma: no cover - thin entry point
    raise SystemExit(main())
