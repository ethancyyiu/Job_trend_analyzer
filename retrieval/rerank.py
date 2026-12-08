"""Optional, local CPU cross-encoder reranking of a bounded hybrid pool."""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter

from retrieval.index import SearchHit


MODELS = {
    "tinybert-l2": "cross-encoder/ms-marco-TinyBERT-L2-v2",
    "minilm-l6": "cross-encoder/ms-marco-MiniLM-L6-v2",
}
REVISIONS = {"tinybert-l2": "81d1926f67cb8eee2c2be17ca9f793c7c3bd20cc"}


@dataclass
class RerankTiming:
    load_ms: float = 0.0
    inference_ms: float = 0.0


def _rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1048576, 1)
    except ImportError:
        return None


class LocalReranker:
    def __init__(self, model_name: str = "tinybert-l2", *, revision: str | None = None,
                 batch_size: int = 8, candidate_count: int = 20,
                 local_files_only: bool = True):
        if model_name not in MODELS:
            raise ValueError(f"Unknown reranker: {model_name}")
        if batch_size < 1 or candidate_count < 1:
            raise ValueError("batch size and candidate count must be positive")
        self.model_name = model_name
        self.revision = revision or REVISIONS.get(model_name)
        self.batch_size = batch_size
        self.candidate_count = candidate_count
        self.local_files_only = local_files_only
        self._model = None
        self.load_ms = 0.0
        self.rss_before_load_mb = None
        self.rss_after_load_mb = None
        self.rss_after_inference_mb = None

    def load(self) -> None:
        if self._model is not None:
            return
        start = perf_counter()
        self.rss_before_load_mb = _rss_mb()
        from sentence_transformers import CrossEncoder
        self._model = CrossEncoder(
            MODELS[self.model_name], revision=self.revision, device="cpu",
            trust_remote_code=False, local_files_only=self.local_files_only,
            max_length=512,
        )
        self.load_ms = (perf_counter() - start) * 1000
        self.rss_after_load_mb = _rss_mb()

    def rerank(self, query: str, hits: list[SearchHit], *, limit: int = 10) -> tuple[list[SearchHit], RerankTiming]:
        if limit < 1:
            raise ValueError("limit must be positive")
        selected = hits[:self.candidate_count]
        if not selected:
            return [], RerankTiming()
        self.load()
        pairs = [(query, hit.job.search_text) for hit in selected]
        start = perf_counter()
        scores = self._model.predict(pairs, batch_size=self.batch_size,
                                     show_progress_bar=False)
        inference_ms = (perf_counter() - start) * 1000
        self.rss_after_inference_mb = _rss_mb()
        ranked = sorted(zip(selected, scores),
                        key=lambda pair: (-float(pair[1]), pair[0].job.job_id))
        return ([SearchHit(hit.job, float(score)) for hit, score in ranked[:limit]],
                RerankTiming(self.load_ms, inference_ms))
