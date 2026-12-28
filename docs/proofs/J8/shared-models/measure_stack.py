"""Memory of the whole Compose stack after 20 warm questions, judged by the rule of ADR 0004.

    python docs/proofs/J8/shared-models/measure_stack.py [compose project]

Waits for /readyz of the API (127.0.0.1:8710), issues a throwaway token inside the API
container (never printed), sends 20 questions through POST /v1/ask to warm every model,
then 20 more, and reads `docker stats --no-stream` plus the cgroup v2 files
(memory.current, memory.peak) of every running container of the project. The verdict
applies `dense_embedding.memory` of eval/thresholds.yaml, written before this run:

- the API container at rest under api_pod_max_mib, its cgroup peak under api_pod_limit_mib;
- vigie-models at rest under models_pod_max_mib, its peak under models_pod_limit_mib;
- the stack, api_pods API pods and models_replicas vigie-models pods plus every other
  component, under stack_peak_max_gb. Components Compose does not run (k3s, Prometheus,
  Argo Rollouts and Flux, estimated; Ollama, measured at the J7) come from
  docs/architecture.md. MiB are counted as MB, the convention of docs/memory-options.md.

Fake LLM, no question of the sealed test split. Prints a report and writes result.json
next to this file.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
BASE = "http://127.0.0.1:8710"
QUESTIONS = [
    "Quelles obligations DORA impose-t-il pour le registre des prestataires tiers ?",
    "Which AI systems are prohibited under the AI Act?",
    "Quel délai pour notifier une violation de données personnelles ?",
    "Qui supervise la lutte contre le blanchiment selon l'AMLR ?",
    "What must a financial entity test in its digital operational resilience programme?",
] * 4
# Not in Compose: (MiB, source). Ollama is the J7 measurement, the others the estimates
# of brief 11.7 kept by docs/architecture.md until the cluster measures them (J13).
OUTSIDE_COMPOSE = {
    "k3s, Traefik, CoreDNS, metrics-server": (1200, "estimate, brief 11.7"),
    "ollama (Ministral 3B Q4, loaded)": (3500, "measured, docs/proofs/J7"),
    "prometheus": (400, "estimate, brief 11.7"),
    "argo rollouts, flux": (200, "estimate, brief 11.7"),
}


def sh(*args: str) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout  # noqa: S603


def wait_ready(limit_s: int = 900) -> float:
    start = time.perf_counter()
    while time.perf_counter() - start < limit_s:
        try:
            with urllib.request.urlopen(f"{BASE}/readyz", timeout=3) as r:  # noqa: S310
                if r.status == 200:
                    return time.perf_counter() - start
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(2)
    raise SystemExit("the API never became ready")


def ask(secret: str, question: str) -> tuple[int, float]:
    request = urllib.request.Request(  # noqa: S310 - local URL
        f"{BASE}/v1/ask",
        data=json.dumps({"question": question}).encode(),
        headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
    )
    begin = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=120) as r:  # noqa: S310
            r.read()
            status = r.status
    except urllib.error.HTTPError as error:
        status = error.code
    return status, (time.perf_counter() - begin) * 1000


def mib_of(text: str) -> float:
    value, unit = float(text[:-3]), text[-3:]
    return value * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[unit]


def cgroup(container: str) -> dict[str, float]:
    out = sh(
        "docker",
        "exec",
        container,
        "cat",
        "/sys/fs/cgroup/memory.current",
        "/sys/fs/cgroup/memory.peak",
    ).split()
    return {"current_mib": int(out[0]) / 2**20, "peak_mib": int(out[1]) / 2**20}


def issue(api: str, name: str) -> str:
    created = sh("docker", "exec", api, "python", "-m", "vigie.api.tokens", "create", name)
    return next(w for w in created.split() if w.startswith("vig_"))


def main() -> int:
    project = sys.argv[1] if len(sys.argv) > 1 else "vigie"
    rule = yaml.safe_load((ROOT / "eval/thresholds.yaml").read_text("utf-8"))
    memory_rule = rule["dense_embedding"]["memory"]
    ready_s = wait_ready()
    api, models = f"{project}-api-1", f"{project}-models-1"
    # One token per pass: the API admits 20 questions per minute and per token, so a single
    # token answers the second pass with 429 and the run would measure refusals, not models.
    warm_token, measure_token = issue(api, "measure-warm"), issue(api, "measure")
    warm_up = [ask(warm_token, q) for q in QUESTIONS]
    measured = [ask(measure_token, q) for q in QUESTIONS]
    names = sh(
        "docker",
        "ps",
        "--filter",
        f"label=com.docker.compose.project={project}",
        "--format",
        "{{.Names}}",
    ).split()
    stats = {}
    for line in (
        sh("docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.MemUsage}}", *names)
        .strip()
        .splitlines()
    ):
        name, usage = line.split("|")
        stats[name] = {
            "docker_stats_mib": round(mib_of(usage.split("/")[0].strip()), 1),
            **{k: round(v, 1) for k, v in cgroup(name).items()},
        }
    rest = {name: s["docker_stats_mib"] for name, s in stats.items()}
    api_rest, models_rest = rest[api], rest[models]
    compose_others = sum(v for n, v in rest.items() if n not in (api, models))
    outside = sum(v for v, _ in OUTSIDE_COMPOSE.values())
    total_mb = (
        outside
        + compose_others
        + memory_rule["api_pods"] * api_rest
        + memory_rule["models_replicas"] * models_rest
    )
    total_peak_mb = (
        outside
        + compose_others
        + memory_rule["api_pods"] * stats[api]["peak_mib"]
        + memory_rule["models_replicas"] * stats[models]["peak_mib"]
    )
    checks = {
        "api_rest_under_max": api_rest < memory_rule["api_pod_max_mib"],
        "api_peak_under_limit": stats[api]["peak_mib"] < memory_rule["api_pod_limit_mib"],
        "models_rest_under_max": models_rest < memory_rule["models_pod_max_mib"],
        "models_peak_under_limit": stats[models]["peak_mib"] < memory_rule["models_pod_limit_mib"],
        "stack_under_cap": total_mb / 1000 < memory_rule["stack_peak_max_gb"],
        # A pass with a refused or failed question measured something else than the models.
        "every_question_answered": {s for s, _ in warm_up + measured} == {200},
    }
    latencies = sorted(ms for _, ms in measured)
    result = {
        "ready_after_s": round(ready_s),
        "statuses_warm_up": sorted({s for s, _ in warm_up}),
        "statuses_measured": sorted({s for s, _ in measured}),
        "ask_ms_median": round(statistics.median(latencies)),
        "ask_ms_p95": round(latencies[int(0.95 * len(latencies)) - 1]),
        "containers": stats,
        "outside_compose_mib": OUTSIDE_COMPOSE,
        "rule": memory_rule,
        "stack_gb_at_rest": round(total_mb / 1000, 2),
        "stack_gb_with_cgroup_peaks": round(total_peak_mb / 1000, 2),
        "checks": checks,
        "verdict": "pass" if all(checks.values()) else "fail",
    }
    (HERE / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"ready after {ready_s:.0f} s; statuses {result['statuses_measured']}; "
        f"ask median {result['ask_ms_median']} ms, p95 {result['ask_ms_p95']} ms (fake LLM)"
    )
    for name, s in sorted(stats.items()):
        print(
            f"  {name:<24} stats {s['docker_stats_mib']:>7.1f} MiB  "
            f"cgroup {s['current_mib']:>7.1f}  peak {s['peak_mib']:>7.1f}"
        )
    print(
        f"stack at rest {result['stack_gb_at_rest']} GB, with cgroup peaks "
        f"{result['stack_gb_with_cgroup_peaks']} GB, cap {memory_rule['stack_peak_max_gb']}"
    )
    for name, ok in checks.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print(f"verdict: {result['verdict']}")
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
