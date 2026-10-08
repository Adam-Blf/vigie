"""Split the locked quant requirements into a CPU-only install, for build steps only.

    python scripts/quant_requirements.py <uv export> <out: locked deps> <out: torch cpu>

The lock resolves torch from PyPI, whose Linux wheels pull about 3 GB of CUDA libraries a
CPU build step never uses. This keeps every other pin and hash of `uv export`, drops the
GPU packages and torch itself, and writes torch as the CPU build of the same version,
pinned by the hashes of download.pytorch.org. Used by the models stage of
deploy/docker/api.Dockerfile and by the dense-model action of the CI.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# EN: CPU build of the torch version of uv.lock, hashes read from download.pytorch.org/whl/cpu.
# FR : build CPU de la version de torch de uv.lock, empreintes lues sur download.pytorch.org.
TORCH_VERSION = "2.14.1"
TORCH_CPU_HASHES = (
    # manylinux_2_28_x86_64, cp312
    "5a6363570c753812540a05eb82380e329469cbe668643e88111414c12627711f",
    # manylinux_2_28_aarch64, cp312
    "2af649994b36dffc627175c3f306d9e513a309b58d4619ac7107577613336454",
)
GPU_ONLY = re.compile(r"^(torch|triton|nvidia-[\w-]+|cuda-[\w-]+)==")


def split(exported: str) -> tuple[str, str]:
    """(every locked requirement but torch and the GPU stack, the torch CPU requirement)."""
    kept: list[str] = []
    skipping = False
    torch_seen = ""
    for line in exported.splitlines():
        if line and not line.startswith((" ", "#")):
            skipping = bool(GPU_ONLY.match(line))
            if line.startswith("torch=="):
                torch_seen = line.split("==", 1)[1].split()[0]
        if not skipping:
            kept.append(line)
    if torch_seen != TORCH_VERSION:
        raise SystemExit(
            f"uv.lock pins torch {torch_seen or 'nowhere'}, this script {TORCH_VERSION}"
        )
    hashes = " ".join(f"--hash=sha256:{h}" for h in TORCH_CPU_HASHES)
    return "\n".join(kept) + "\n", f"torch=={TORCH_VERSION}+cpu {hashes}\n"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    locked, torch = split(Path(argv[0]).read_text(encoding="utf-8"))
    Path(argv[1]).write_text(locked, encoding="utf-8")
    Path(argv[2]).write_text(torch, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
