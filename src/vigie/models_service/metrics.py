"""Prometheus metrics of vigie-models, served on their own port.

The inference port only answers the API pods (NetworkPolicy); Prometheus scrapes this
second port, which carries counters and never a model.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

LATENCY_BUCKETS = (0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class ModelsMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "vigie_models_requests",
            "Requests to vigie-models by endpoint and status",
            ["endpoint", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "vigie_models_latency_seconds",
            "Time spent answering, inference included",
            ["endpoint"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.texts = Counter(
            "vigie_models_texts",
            "Texts embedded or screened",
            ["endpoint"],
            registry=self.registry,
        )
        self.ready = Gauge(
            "vigie_models_ready", "1 once every model answered", registry=self.registry
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
