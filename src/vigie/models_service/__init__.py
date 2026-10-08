"""vigie-models, the shared model service of ADR 0004.

One process loads the dense embedding (e5-base int8 per channel), its BM25 companion and
the DeBERTa guard classifier, all ONNX, no torch, and serves them over HTTP to the API
pods, which then carry no model at all. Internal to the cluster, behind a shared token.

    python -m vigie.models_service

`client` is the API side: timeouts, one retry, and a refusal when the service is gone.
"""
