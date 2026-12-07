"""Incremental local embedding and exact cosine search over a development pool."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from time import perf_counter

import numpy as np

from retrieval.model import LocalEmbedder
from retrieval.preprocess import JobDocument
from retrieval.store import SQLiteEmbeddingStore


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchHit:
    job: JobDocument
    score: float


def embed_missing(jobs: list[JobDocument], store: SQLiteEmbeddingStore,
                  embedder: LocalEmbedder, *, batch_size: int = 16) -> dict:
    """Only changed text is encoded; each successful batch is committed."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    if not jobs:
        return {"total": 0, "embedded": 0, "cached": 0, "seconds": 0.0}
    cached = store.cached_hashes(embedder.spec.model_id, jobs[0].preprocess_version)
    missing = [job for job in jobs if cached.get(job.job_id) != job.content_hash]
    started = perf_counter()
    for offset in range(0, len(missing), batch_size):
        batch = missing[offset:offset + batch_size]
        try:
            vectors = embedder.encode([job.search_text for job in batch], batch_size=batch_size)
            store.upsert(batch, vectors, embedder.spec.model_id)
        except Exception:
            logger.exception("Embedding batch failed: job IDs %s", [job.job_id for job in batch])
            raise
        logger.info("Embedded %d/%d changed jobs", min(offset + batch_size, len(missing)), len(missing))
    return {"total": len(jobs), "embedded": len(missing),
            "cached": len(jobs) - len(missing), "seconds": round(perf_counter() - started, 3)}


def filter_jobs(jobs: list[JobDocument], *, category: str | None = None,
                company: str | None = None, location: str | None = None,
                skills: tuple[str, ...] = (), posted_after: str | None = None) -> list[JobDocument]:
    from api.job_retrieval import normalize_skill
    normalized = {normalize_skill(skill) for skill in skills}
    return [job for job in jobs
            if (category is None or (job.category or "").casefold() == category.casefold())
            and (company is None or company.casefold() in (job.company or "").casefold())
            and (location is None or location.casefold() in (job.location or "").casefold())
            and normalized.issubset(job.normalized_skills)
            and (posted_after is None or (job.date_posted or "") >= posted_after)]


def search(query: str, jobs: list[JobDocument], store: SQLiteEmbeddingStore,
           embedder: LocalEmbedder, *, limit: int = 10,
           category: str | None = None, company: str | None = None,
           location: str | None = None, skills: tuple[str, ...] = (),
           posted_after: str | None = None) -> list[SearchHit]:
    """Exact cosine search; vectors are L2 normalized on insertion and query."""
    if not query.strip() or limit < 1:
        raise ValueError("query must be nonempty and limit positive")
    candidates = filter_jobs(jobs, category=category, company=company,
                             location=location, skills=skills, posted_after=posted_after)
    available, matrix = store.vectors_for(candidates, embedder.spec.model_id)
    if not available:
        return []
    query_vector = embedder.encode([query], query=True)[0]
    scores = matrix @ query_vector
    order = np.argsort(-scores, kind="stable")[:limit]
    return [SearchHit(available[int(i)], float(scores[i])) for i in order]
