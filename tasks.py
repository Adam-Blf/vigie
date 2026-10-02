"""Project task runner. Plain Python so it works the same on Windows and Linux, no .bat or .ps1.

Usage: python tasks.py <task> [args...]
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASKS: dict[str, Callable[[Sequence[str]], int]] = {}


def task(fn: Callable[[Sequence[str]], int]) -> Callable[[Sequence[str]], int]:
    TASKS[fn.__name__.replace("_", "-")] = fn
    return fn


def run(cmd: Sequence[str]) -> int:
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(list(cmd), cwd=ROOT)  # noqa: S603 - commands are fixed lists


def py(*args: str) -> list[str]:
    return [sys.executable, "-m", *args]


@task
def lint(_: Sequence[str]) -> int:
    return run(py("ruff", "check", ".")) or run(py("ruff", "format", "--check", "."))


@task
def typecheck(_: Sequence[str]) -> int:
    return run(py("mypy", "src")) or run(py("mypy", "--strict", "scripts"))


@task
def test(args: Sequence[str]) -> int:
    return run(py("pytest", "--cov=src", "--cov-report=term-missing", "--cov-report=json", *args))


# Floors from brief section 11.3. A module listed here but not written yet is reported as
# absent, so the list can stay complete from the start.
COVERAGE_TOTAL = "80"
COVERAGE_FLOORS = (
    "src/vigie/guard=95",
    "src/vigie/rag/citations.py=95",
    "src/vigie/api/auth=95",
    "src/vigie/api/usage=95",
    "src/vigie/drift=95",
)


@task
def coverage_gate(_: Sequence[str]) -> int:
    floors = [arg for floor in COVERAGE_FLOORS for arg in ("--path", floor)]
    gate = [sys.executable, "scripts/coverage_gate.py", "coverage.json"]
    return run([*gate, "--total", COVERAGE_TOTAL, *floors])


@task
def check(args: Sequence[str]) -> int:
    for step in (lint, typecheck, test, coverage_gate):
        code = step(args if step is test else [])
        if code:
            return code
    return 0


def main(argv: Sequence[str]) -> int:
    if not argv or argv[0] not in TASKS:
        print("tasks:", ", ".join(sorted(TASKS)))
        return 2
    return TASKS[argv[0]](argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
