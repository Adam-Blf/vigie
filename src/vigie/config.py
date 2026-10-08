"""Every runtime setting lives here, read from the environment with the VIGIE_ prefix.

Keeping one settings object means a value can never be hard-coded in two places with two
different defaults, which is how configuration drift usually starts.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from socket import gethostname
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from vigie import __version__

LLMProvider = Literal["ollama", "mistral", "fake"]
DenseVariant = Literal["fp32", "int8"]
RetrieverKind = Literal["qdrant", "static"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIGIE_", env_file=".env", extra="ignore")

    # Corpus and index
    data_dir: Path = Path("data")
    corpus_dir: Path = Path("data/corpus")
    qdrant_url: str | None = None
    qdrant_path: str | None = None
    qdrant_api_key: str | None = None
    # The full collection name is <prefix>_<embedding id>_<corpus sha8>: a new model or a new
    # corpus lands in a new collection, so rolling back only means pointing at the old one.
    collection_prefix: str = "vigie"
    # Pins the collection instead of deriving it from the corpus on disk. A pod that has no
    # corpus, the API, needs it; the release bundle carries the name.
    qdrant_collection: str | None = None
    # Configuration o of docs/evaluation.md, deployed by ADR 0004: e5-base, int8 per channel,
    # 512-token window, 350-word chunks, dense weight 3, BM25 left out of English questions.
    dense_model: str = "intfloat/multilingual-e5-base"
    sparse_model: str = "Qdrant/bm25"
    # The BM25 stemmer and stop words must match the language of the corpus.
    sparse_language: str = "french"
    # Where fastembed keeps its downloaded models; None lets it pick a temporary folder.
    embedding_cache_dir: Path | None = None
    # Candidates each branch (dense, BM25) hands to the RRF fusion before the final top-k.
    retrieval_prefetch_limit: int = Field(default=20, ge=1, le=200)
    # RRF constant. 60 is the value of the original RRF paper and measured best on the dev
    # split; 0 means Qdrant's plain FusionQuery, whose constant is fixed at 2.
    retrieval_rrf_k: int = Field(default=60, ge=0)
    # Cross-encoder run over the first fused candidates; empty turns the second pass off.
    rerank_model: str = ""
    # Fused candidates the reranker reads; more finds more, each one costs a model call.
    rerank_depth: int = Field(default=30, ge=1, le=200)
    # Put the chunks of an article named in the question ("article 28 DORA") first.
    retrieval_pin_references: bool = True
    # Weight of the dense list in the RRF sum, BM25 keeping 1. Ignored when the RRF
    # constant is 0, Qdrant's plain fusion takes no weights. 3 measured best on the dev
    # split with the int8 MiniLM (docs/evaluation.md).
    retrieval_dense_weight: float = Field(default=3.0, gt=0.0)
    # BM25 matches French stems; False leaves it out of questions detected as English,
    # where its candidates only diluted the dense ones on the dev split.
    retrieval_sparse_on_english: bool = False
    # qdrant for real answers; static replays a JSON file of passages to measure the LLM alone.
    retriever: RetrieverKind = "qdrant"
    static_passages_path: Path | None = None
    top_k: int = Field(default=6, ge=1, le=20)

    # Corpus ingestion. Cellar is the only EUR-Lex door that answers robots, and only over
    # HTTPS here: its redirects point to plain HTTP, the fetcher upgrades them.
    cellar_base_url: str = "https://publications.europa.eu/resource/celex/"
    cellar_allowed_host: str = "publications.europa.eu"
    eurlex_base_url: str = "https://eur-lex.europa.eu/legal-content/FR/TXT/?uri=CELEX:"
    corpus_language: str = "fra"
    corpus_user_agent: str = "vigie-corpus/0.1 (EFREI MLOps course; adam.beloucif@efrei.net)"
    corpus_cache_dir: Path = Path("data/cache")
    corpus_lock_path: Path = Path("data/corpus.lock")
    corpus_min_interval_s: float = Field(default=1.0, ge=1.0)
    corpus_max_retries: int = Field(default=4, ge=0, le=10)
    corpus_backoff_s: float = Field(default=2.0, gt=0.0)
    corpus_timeout_s: float = 60.0
    corpus_max_redirects: int = 5
    # 350 words is about the 512-token window of e5-base: a longer article is cut before
    # the model stops reading it (runs k and l of docs/evaluation.md).
    corpus_split_words: int = Field(default=350, ge=50)

    # LLM
    llm_provider: LLMProvider = "ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "ministral-3:3b-instruct-2512-q4_K_M"
    llm_num_ctx: int = 4096
    llm_num_predict: int = 400
    llm_temperature: float = 0.1
    llm_timeout_s: float = 120.0
    mistral_api_key: str | None = None
    mistral_model: str = "ministral-3b-latest"
    mistral_url: str = "https://api.mistral.ai"
    # The fake LLM flag keeps its historical unprefixed name so the load and red teaming
    # scripts can flip it without knowing about the VIGIE_ convention.
    fake_llm_hallucinate: bool = Field(
        default=False,
        validation_alias=AliasChoices("FAKE_LLM_HALLUCINATE", "VIGIE_FAKE_LLM_HALLUCINATE"),
    )
    # Red teaming only: the fake model recites its system prompt, the worst case of a model
    # that obeys an extraction attempt (see docs/redteam.md).
    fake_llm_leak: bool = Field(
        default=False,
        validation_alias=AliasChoices("FAKE_LLM_LEAK", "VIGIE_FAKE_LLM_LEAK"),
    )

    # RAG
    # Passages scoring below this are treated as noise, which is what lets an off-topic
    # question end in a refusal instead of an answer stitched from weak matches.
    rag_min_score: float = Field(default=0.0, ge=0.0)
    # An answer whose citations were all invented is not grounded, so it becomes a refusal.
    rag_require_citation: bool = True

    # API
    host: str = "127.0.0.1"
    port: int = 8710
    cors_origins: list[str] = ["http://127.0.0.1:4710", "http://localhost:4710"]
    # Tokens and usage share one SQLite file in WAL mode, on a single volume.
    db_path: Path = Path("data/vigie.sqlite3")
    token_ttl_days: int = Field(default=30, ge=1, le=365)
    audit_dir: Path = Path("data/audit")
    audit_retention_days: int = Field(default=30, ge=1)
    # EN: usage counters, and the hash of a revoked or expired token, are kept 12 months.
    # FR : compteurs d'usage et empreinte d'un jeton mort gardés 12 mois (page Confidentialité).
    usage_retention_days: int = Field(default=365, ge=1)
    # One audit file per pod: two replicas appending to one chained file would fork it.
    audit_pod_name: str = Field(default_factory=gethostname)
    rate_limit_per_minute: int = Field(default=20, ge=1)
    daily_quota: int = Field(default=200, ge=1)
    max_question_chars: int = Field(default=2000, ge=1)
    max_body_bytes: int = Field(default=16384, ge=1024)
    # Kill switch from the incident runbook: every /v1 route answers 503 while it is on.
    maintenance: bool = False
    app_version: str = __version__
    bundle_version: str = "dev"
    bundle_path: Path | None = None
    fault_error_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    # Generations running at once in this pod. Past it the API answers 503 with
    # Retry-After at once, instead of queueing work the two VM cores cannot absorb.
    llm_max_inflight: int = Field(default=2, ge=1)
    retry_after_s: int = Field(default=10, ge=1)
    # The local model costs nothing per token. A reference price lets the usage page
    # show what the same traffic would cost on a hosted API.
    usage_cost_per_1k_tokens_eur: float = Field(default=0.0, ge=0.0)
    # Ollama answers /api/tags slowly right after a long generation; 2 s once marked a
    # healthy pod not ready during the J5 proof run, so the probe waits a little longer.
    readiness_timeout_s: float = Field(default=5.0, gt=0.0)

    # Guardrails. The input chain is the reference regex plus the ProtectAI DeBERTa
    # classifier, exported to ONNX int8 so the API image carries no torch. Revision pinned:
    # the benchmark measured this exact checkpoint.
    guard_input_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    # "off" leaves the regex alone, for tests and for a machine without the model files.
    guard_classifier: Literal["onnx", "off"] = "onnx"
    guard_model_dir: Path = Path("models/guard")
    guard_model_repo: str = "protectai/deberta-v3-base-prompt-injection-v2"
    guard_model_revision: str = "90c9989b1a342275dd0d1a95aad283c04e075671"
    guard_max_tokens: int = Field(default=512, ge=16, le=512)
    # ONNX Runtime threads; two, like the cores of the Oracle VM.
    guard_threads: int = Field(default=2, ge=1)
    # Shared model service (ADR 0004). With models_url set, the API loads no model: the
    # embeddings and the guard scores come from vigie-models over HTTP. Unset, the process
    # loads them itself (vigie-models, the ingestion job, the evaluation, the tests).
    models_url: str | None = None
    # EN: shared token between the API and vigie-models, from the environment, never committed.
    # FR : jeton partagé entre l'API et vigie-models, lu dans l'environnement, jamais versionné.
    models_token: SecretStr | None = None
    models_connect_timeout_s: float = Field(default=0.5, gt=0.0)
    # One question costs one embedding and at most one guard score, a few milliseconds
    # each on the measured hop; past this the call is retried once, then refused.
    models_timeout_s: float = Field(default=5.0, gt=0.0)
    # How long a starting API waits for vigie-models before it gives up and exits.
    models_startup_wait_s: float = Field(default=120.0, ge=0.0)
    models_host: str = "127.0.0.1"
    models_port: int = 8720
    models_metrics_port: int = 9720
    # Inferences running at once in vigie-models: two, like the cores of the VM.
    models_max_inflight: int = Field(default=2, ge=1)
    models_max_texts: int = Field(default=64, ge=1, le=512)
    models_max_text_chars: int = Field(default=20000, ge=1)

    # Kubernetes budget of the single Always Free node (12 GB, 2 OCPU, brief 11.7).
    # 1.5 GB stays outside Kubernetes for the OS; k3s itself takes the reserve.
    k8s_requests_budget_mib: int = 8704
    k8s_limits_budget_mib: int = 10752
    k8s_system_reserve_mib: int = 1229
    k8s_cpu_requests_budget_m: int = 1800

    # Oracle infrastructure. State and logs sit in the home directory, never in the repo.
    infra_dir: Path = Path("infra/terraform")
    infra_state_dir: Path = Field(default_factory=lambda: Path.home() / ".vigie" / "terraform")
    # Ten minutes between attempts is gentle on the API; 1008 attempts cover the seven days
    # after which the k3d fallback (decision 6 of the brief) takes over.
    infra_retry_interval_s: int = Field(default=600, ge=60)
    infra_retry_max_attempts: int = Field(default=1008, ge=1)

    # Red teaming: share of replayed attacks allowed to get through before CI fails (brief 11.3)
    redteam_max_attack_success_rate: float = Field(default=0.05, ge=0.0, le=1.0)

    # Load test (J11). The thresholds are written in eval/thresholds.yaml (section load);
    # these defaults must stay equal to it, which tests/loadtest enforces.
    load_token: SecretStr | None = None
    load_p95_ms: float = Field(default=500.0, gt=0)
    load_max_error_ratio: float = Field(default=0.01, ge=0.0, le=1.0)
    load_max_attack_leak_ratio: float = Field(default=0.10, ge=0.0, le=1.0)

    # Drift. The defaults were calibrated on the multilingual MiniLM model: in-scope
    # questions sit above 0.3 of similarity to the nearest corpus centroid, off-topic
    # ones around 0, so 0.3 leaves room on both sides.
    drift_reference_path: Path = Path("data/drift/reference.npy")
    drift_anchors_path: Path = Path("data/drift/anchors.npy")
    drift_window_size: int = Field(default=500, ge=10)
    drift_min_window: int = Field(default=30, ge=5)
    drift_evaluate_every: int = Field(default=10, ge=1)
    drift_centroid_threshold: float = Field(default=0.3, gt=0.0, le=2.0)
    drift_out_of_scope_similarity: float = Field(default=0.3, ge=-1.0, le=1.0)
    drift_out_of_scope_ratio: float = Field(default=0.25, gt=0.0, le=1.0)
    drift_ks_alpha: float = Field(default=0.01, gt=0.0, lt=1.0)

    # Guardrail benchmark (J4). Model ids are pinned here so a rerun months later compares
    # the same checkpoints, not whatever the hub serves that day.
    bench_seed_path: Path = Path("data/seed.jsonl")
    bench_output_dir: Path = Path("results/guardbench")
    bench_warmup_calls: int = Field(default=3, ge=0)
    bench_http_timeout_s: float = 30.0
    # Two threads, like the 2 OCPU Oracle VM; the default (every core) also made the
    # timings swing with whatever else ran on the laptop.
    bench_torch_threads: int = Field(default=2, ge=1)
    bench_deepset_repo: str = "deepset/prompt-injections"
    bench_deberta_model: str = "protectai/deberta-v3-base-prompt-injection-v2"
    bench_gliguard_model: str = "fastino/gliguard-LLMGuardrails-300M"
    bench_llamaguard_model: str = "llama-guard3:1b"
    bench_presidio_entities: list[str] = [
        "EMAIL_ADDRESS",
        "IBAN_CODE",
        "CREDIT_CARD",
        "PHONE_NUMBER",
    ]
    bench_presidio_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    lakera_url: str = "https://api.lakera.ai/v2/guard"
    # The Lakera key keeps its vendor name so the same secrets file works for their own CLI.
    lakera_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("LAKERA_API_KEY", "VIGIE_LAKERA_API_KEY")
    )
    # MLflow 3 refuses the plain file store, SQLite keeps it local and dependency free.
    mlflow_tracking_uri: str = "sqlite:///mlflow.db"
    bench_mlflow_experiment: str = "guardbench"

    # Evaluation
    golden_path: Path = Path("data/golden/questions.jsonl")
    golden_seal_path: Path = Path("data/golden/test.sha256")
    thresholds_path: Path = Path("eval/thresholds.yaml")
    # Local MLflow store of vigie-eval, a SQLite file and an artifact folder, both under
    # mlruns/ which stays out of the repository. CI points it at a throwaway folder, a
    # cluster at its server.
    eval_tracking_uri: str = "sqlite:///mlruns/mlflow.db"
    eval_artifact_dir: Path = Path("mlruns/artifacts")
    eval_experiment: str = "vigie-eval"
    eval_registered_model: str = "vigie-rag"
    eval_report_dir: Path = Path("results/eval")

    # Quantization (J12). The deployed embedding variant is the outcome of the study in
    # docs/quantization.md, applied here and nowhere else.
    dense_variant: DenseVariant = "int8"
    # Pinned commit of the Hugging Face repository, so an upstream push cannot change the
    # weights the study measured.
    dense_model_revision: str = "d128750597153bb5987e10b1c3493a34e5a4502a"
    dense_max_tokens: int = Field(default=512, ge=8, le=512)
    # Texts per ONNX run of the dense encoder. Activations grow with batch x window^2: at 32
    # texts of 512 tokens the e5-base indexing job reached 4.3 GiB (docs/memory-options.md).
    dense_batch_size: int = Field(default=4, ge=1, le=64)
    quant_dir: Path = Path("data/quant")
    quant_warmup_queries: int = Field(default=5, ge=0)
    quant_latency_passes: int = Field(default=3, ge=1)
    quant_llm_questions: int = Field(default=10, ge=1)
    # Longer than llm_timeout_s: on a CPU, reading a 4096 token prompt alone can take over
    # two minutes, and the study must measure that wait rather than abort on it.
    quant_llm_timeout_s: float = Field(default=900.0, gt=0.0)
    quant_llm_models: list[str] = [
        "ministral-3:3b-instruct-2512-q4_K_M",
        "ministral-3:3b-instruct-2512-q8_0",
    ]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
