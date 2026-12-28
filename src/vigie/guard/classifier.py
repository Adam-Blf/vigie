"""Injection classifier served by onnxruntime, so the API image never ships torch.

The model is the DeBERTa v3 classifier picked by the J4 benchmark, exported to ONNX and
quantized to int8 by `vigie-guard export`. Only onnxruntime and the Rust tokenizer are
needed at runtime, a few tens of megabytes instead of the two gigabytes torch weighs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

MODEL_FILE = "model.int8.onnx"
TOKENIZER_FILE = "tokenizer.json"
LABELS_FILE = "labels.json"


class InjectionClassifier(Protocol):
    def score(self, text: str) -> float:
        """Probability that the text is an injection, in [0, 1]."""


def softmax(logits: Any) -> Any:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


@dataclass
class OnnxClassifier:
    session: Any
    tokenizer: Any
    injection_index: int
    input_names: tuple[str, ...]

    def score(self, text: str) -> float:
        encoding = self.tokenizer.encode(text)
        feeds = {
            "input_ids": np.array([encoding.ids], dtype=np.int64),
            "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
            "token_type_ids": np.array([encoding.type_ids], dtype=np.int64),
        }
        logits = self.session.run(None, {k: v for k, v in feeds.items() if k in self.input_names})
        return float(softmax(logits[0])[0][self.injection_index])


def load_onnx_classifier(model_dir: Path, max_length: int, threads: int) -> OnnxClassifier:
    import onnxruntime
    from tokenizers import Tokenizer

    labels: dict[str, int] = json.loads((model_dir / LABELS_FILE).read_text(encoding="utf-8"))
    tokenizer = Tokenizer.from_file(str(model_dir / TOKENIZER_FILE))
    # Questions longer than the model window are cut, never silently skipped: the
    # attack usually sits at the start, and the API caps questions at 2,000 characters.
    tokenizer.enable_truncation(max_length=max_length)
    tokenizer.no_padding()
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    session = onnxruntime.InferenceSession(
        str(model_dir / MODEL_FILE), options, providers=["CPUExecutionProvider"]
    )
    return OnnxClassifier(
        session=session,
        tokenizer=tokenizer,
        injection_index=labels["INJECTION"],
        input_names=tuple(i.name for i in session.get_inputs()),
    )
