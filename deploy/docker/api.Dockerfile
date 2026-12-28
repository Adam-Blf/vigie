# syntax=docker/dockerfile:1.12
# The two Python images of Vigie, built from the same stages (ADR 0004):
#
#   docker build -f deploy/docker/api.Dockerfile --target api -t vigie-api:dev .
#   docker build -f deploy/docker/api.Dockerfile --target models -t vigie-models:dev .
#
# `models` (vigie-models) carries every model: e5-base
# int8 per channel, BM25 and the DeBERTa guard. `api` (the API and the ingestion job)
# carries none and asks vigie-models over HTTP. Stages: the locked dependencies, the model files (downloaded, exported and
# quantized at build time, with network), and slim runtimes that carry neither uv nor
# torch nor the build-only tools. The models runtime loads every model again as the
# non-root user with no network at all, so an image that would need the internet to answer
# is never produced.
# Base images are pinned by multi-architecture index digest: amd64 and arm64 (Oracle Ampere).

ARG PYTHON_IMAGE=docker.io/library/python:3.12-slim-bookworm@sha256:7753c33391fc9f01d1984375bf375eb6686d52ba10db6043a86634a5ccf90dcf

# uv is copied straight from its pinned image in both stages that need it. A FROM stage
# holding only uv, with --platform=$BUILDPLATFORM, crashed the dockerfile:1.12 frontend.
FROM ${PYTHON_IMAGE} AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
# Dependencies first, in their own layer: a code change does not reinstall them.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-editable
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-editable

# Build-only stage: the guard-model and quant extras (huggingface-hub, onnx, torch) never
# reach a runtime. It runs on the builder's own platform: ONNX files are the same for amd64
# and arm64, and quantizing under QEMU took more than 20 minutes on its own. The models
# runtime still loads every model on the target platform, so a model arm64 could not run
# fails the build there.
FROM --platform=$BUILDPLATFORM ${PYTHON_IMAGE} AS model-files
COPY --from=ghcr.io/astral-sh/uv:0.11.32@sha256:df4cae8f3a96d175e2e5f992e597550000edbe78fdc2594d5cd8de1a217f504c /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-editable --extra guard-model
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-editable --extra guard-model
# The dense model is exported from PyTorch at its pinned revision, then quantized per
# channel (python -m vigie.deploy.dense_export). torch exists in this stage only, as its
# CPU build: the locked PyPI wheel would pull 3 GB of CUDA libraries a CPU export never
# loads. Every other quant dependency keeps the pin and the hash of uv.lock.
COPY scripts/quant_requirements.py /tmp/quant_requirements.py
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-emit-project --extra guard-model --extra quant \
       --format requirements.txt -o /tmp/quant-locked.txt \
    && python /tmp/quant_requirements.py /tmp/quant-locked.txt /tmp/quant.txt /tmp/torch-cpu.txt \
    && uv pip install --python /opt/venv/bin/python --no-deps --require-hashes -r /tmp/quant.txt \
    && uv pip install --python /opt/venv/bin/python --no-deps --require-hashes \
       --index-url https://download.pytorch.org/whl/cpu -r /tmp/torch-cpu.txt
# Downloads go through cache mounts so a code change does not fetch a gigabyte again;
# only the copies under /opt/models end up in the image. Which models: the settings say,
# read from config.py at build time, so nothing here names one.
ENV PATH=/opt/venv/bin:$PATH \
    HF_HOME=/cache/hf \
    VIGIE_GUARD_MODEL_DIR=/opt/models/guard \
    VIGIE_QUANT_DIR=/opt/models/quant \
    VIGIE_EMBEDDING_CACHE_DIR=/cache/fastembed
# fastembed 0.8 lists two files for BM25 that the Qdrant/bm25 repository does not hold:
# the placeholder "mock.file" and the Tamil stop words. Online it never checks them, but
# its offline lookup requires every listed file, so the offline check below would fail
# on BM25 alone. Empty placeholders, created only when missing, satisfy it; the French
# stop words the index uses are the real ones.
RUN --mount=type=cache,target=/cache \
    python -m vigie.guard.prepare \
    && python -m vigie.deploy.dense_export /cache/dense \
    && python -m vigie.deploy.models \
    && for snapshot in /cache/fastembed/models--Qdrant--bm25/snapshots/*/; do \
         for name in mock.file tamil.txt; do \
           [ -e "${snapshot}${name}" ] || : > "${snapshot}${name}"; \
         done; \
       done \
    && cp -a /cache/fastembed /opt/models/fastembed

FROM ${PYTHON_IMAGE} AS runtime
# Same uid and gid as the pod securityContext of deploy/k8s. /data belongs to that user so
# a fresh Docker volume mounted there starts with the right owner.
RUN groupadd --system --gid 10001 vigie \
    && useradd --system --uid 10001 --gid vigie --no-create-home \
       --home-dir /nonexistent --shell /usr/sbin/nologin vigie \
    && install -d -o 10001 -g 10001 -m 0750 /data
WORKDIR /app
# The ingestion job checks downloads against the lock and builds the drift reference from
# the golden questions; both files are read-only inputs.
COPY data/corpus.lock data/corpus.lock
COPY data/golden/questions.jsonl data/golden/questions.jsonl
# Everything written at runtime goes to /data (a volume) or /tmp (a tmpfs), so the
# containers run with a read-only root filesystem.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HUB_OFFLINE=1 \
    HF_HOME=/tmp/hf \
    VIGIE_DATA_DIR=/data \
    VIGIE_CORPUS_DIR=/data/corpus \
    VIGIE_CORPUS_CACHE_DIR=/tmp/vigie-cache \
    VIGIE_CORPUS_LOCK_PATH=/app/data/corpus.lock \
    VIGIE_DB_PATH=/data/vigie.sqlite3 \
    VIGIE_AUDIT_DIR=/data/audit \
    VIGIE_DRIFT_REFERENCE_PATH=/data/drift/reference.npy \
    VIGIE_DRIFT_ANCHORS_PATH=/data/drift/anchors.npy

# vigie-models: every model, loaded once for the whole stack.
FROM runtime AS models
# Models first: they change far less often than the code, so this layer stays cached.
COPY --from=model-files /opt/models /opt/models
COPY --from=builder /opt/venv /opt/venv
# MALLOC_TRIM_THRESHOLD_: loading the guard classifier leaves about 270 MiB of freed
# memory that glibc keeps by default; a fixed 128 KiB threshold hands it back to the OS
# (measured in docs/proofs/J7/08-api-memory-by-model.txt).
ENV MALLOC_TRIM_THRESHOLD_=131072 \
    FASTEMBED_CACHE_PATH=/opt/models/fastembed \
    VIGIE_EMBEDDING_CACHE_DIR=/opt/models/fastembed \
    VIGIE_GUARD_MODEL_DIR=/opt/models/guard \
    VIGIE_QUANT_DIR=/opt/models/quant \
    VIGIE_MODELS_HOST=0.0.0.0 \
    VIGIE_MODELS_PORT=8720 \
    VIGIE_MODELS_METRICS_PORT=9720
USER 10001:10001
# The offline load test of brief 11.11: non-root, no network, every model answers once.
RUN --network=none python -m vigie.deploy.models
EXPOSE 8720 9720
HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8720/readyz', timeout=4)"]
CMD ["python", "-m", "vigie.models_service"]

# The API, also the one-shot ingestion job: no model at all, embeddings and guard scores
# come from vigie-models. Last stage, so a build without --target still gives the API.
FROM runtime AS api
COPY --from=builder /opt/venv /opt/venv
ENV MALLOC_TRIM_THRESHOLD_=131072 \
    VIGIE_HOST=0.0.0.0 \
    VIGIE_PORT=8710
USER 10001:10001
# Offline import check: the whole request path imports without a network or a model.
RUN --network=none python -c "import vigie.api.__main__"
EXPOSE 8710
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8710/healthz', timeout=4)"]
CMD ["python", "-m", "vigie.api"]
