"""ONNX cross-encoder reranker for memory retrieval."""

from __future__ import annotations

import numpy as np
from onnxruntime import InferenceSession, SessionOptions

from src.config import get_config


class CrossEncoderReranker:
    """ms-marco-MiniLM-L-6-v2 via ONNX Runtime for fast re-ranking."""

    def __init__(self):
        config = get_config().section("memory.reranker")
        model_path = config.get("model_path", "")
        ep_name = config.get("execution_provider", "CPUExecutionProvider")

        if not model_path or not Path(model_path).exists():
            print(f"[WARN] Cross-encoder model not found at {model_path}, using dummy reranker")
            self._session = None
            return

        session_options = SessionOptions()
        session_options.intra_op_num_threads = 4

        providers = []
        if "CUDA" in ep_name:
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        elif "OpenVINO" in ep_name:
            providers = ["OpenVINOExecutionProvider", "CPUExecutionProvider"]
        else:
            providers = ["CPUExecutionProvider"]

        self._session = InferenceSession(
            model_path,
            sess_options=session_options,
            providers=providers,
        )

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        if not self._session or not documents:
            return [0.5] * len(documents)

        try:
            pairs = [[query, doc] for doc in documents]
            inputs = self._encode_pairs(pairs)
            outputs = self._session.run(None, {self._session.get_inputs()[0].name: inputs})
            scores = outputs[0].flatten().tolist()
            return scores
        except Exception as e:
            print(f"[WARN] Cross-encoder rerank failed: {e}")
            return [0.5] * len(documents)

    def _encode_pairs(self, pairs: list[list[str]]) -> np.ndarray:
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained("sentence-transformers/ms-marco-MiniLM-L-6-v2")
        encoded = tokenizer(
            pairs,
            padding=True,
            truncation=True,
            max_length=512,
            return_tensors="np",
        )
        return encoded["input_ids"].astype(np.int64)


reranker: CrossEncoderReranker | None = None


def get_reranker() -> CrossEncoderReranker:
    global reranker
    if reranker is None:
        reranker = CrossEncoderReranker()
    return reranker
