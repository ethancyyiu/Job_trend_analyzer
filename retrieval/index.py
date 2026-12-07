"""Incremental local embedding and exact cosine search over a development pool."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
import logging
from typing import Iterable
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


def embed_missing(jobs: Iterable[JobDocument], store: SQLiteEmbeddingStore,
                  embedder: LocalEmbedder, *, batch_size: int = 16) -> dict:
    """Stream the corpus; commit each changed text and embedding batch."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    started = perf_counter()
    iterator = iter(jobs)
    first = list(islice(iterator, batch_size))
    if not first:
        return {"total": 0, "embedded": 0, "cached": 0, "keyword_updated": 0, "seconds": 0.0}
    version = first[0].preprocess_version
    cached = store.cached_hashes(embedder.spec.model_id, version)
    total = embedded = keyword_updated = 0
    batch = first
    while batch:
        if any(job.preprocess_version != version for job in batch):
            raise ValueError("Mixed preprocessing versions in one build")
        keyword_updated += store.upsert_texts(batch)
        missing = [job for job in batch if cached.get(job.job_id) != job.content_hash]
        try:
            if missing:
                vectors = embedder.encode([job.search_text for job in missing], batch_size=batch_size)
                store.upsert(missing, vectors, embedder.spec.model_id)
        except Exception:
            logger.exception("Embedding batch failed: job IDs %s", [job.job_id for job in missing])
            raise
        total += len(batch)
        embedded += len(missing)
        logger.info("Indexed %d jobs (%d new embeddings)", total, embedded)
        batch = list(islice(iterator, batch_size))
    return {"total": total, "embedded": embedded, "cached": total - embedded,
            "keyword_updated": keyword_updated, "seconds": round(perf_counter() - started, 3)}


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


def keyword_search(query: str, jobs: list[JobDocument], store: SQLiteEmbeddingStore,
                   *, limit: int = 10, **filters) -> list[SearchHit]:
    if not query.strip() or limit < 1:
        raise ValueError("query must be nonempty and limit positive")
    candidates = filter_jobs(jobs, **filters)
    by_id = {job.job_id: job for job in candidates}
    return [SearchHit(by_id[job_id], score) for job_id, score in
            store.keyword_ranks(query, {job.job_id: (job.content_hash, job.preprocess_version)
                                        for job in candidates}, limit)]


def hybrid_search(query: str, jobs: list[JobDocument], store: SQLiteEmbeddingStore,
                  embedder: LocalEmbedder, *, limit: int = 10, **filters) -> list[SearchHit]:
    depth = max(100, limit)
    keyword = keyword_search(query, jobs, store, limit=depth, **filters)
    semantic = search(query, jobs, store, embedder, limit=depth, **filters)
    return fuse_results(keyword, semantic, limit=limit)


def fuse_results(keyword: list[SearchHit], semantic: list[SearchHit],
                 *, limit: int) -> list[SearchHit]:
    """Reciprocal rank fusion over already ranked candidate lists."""
    combined: dict[int, SearchHit] = {}
    scores: dict[int, float] = {}
    for ranked in (keyword, semantic):
        for rank, hit in enumerate(ranked, 1):
            job_id = hit.job.job_id
            combined[job_id] = hit
            scores[job_id] = scores.get(job_id, 0.0) + 1 / (60 + rank)
    ordered = sorted(scores, key=lambda job_id: (-scores[job_id], job_id))[:limit]
    return [SearchHit(combined[job_id].job, scores[job_id]) for job_id in ordered]
