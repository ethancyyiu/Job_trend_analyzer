"""Small, reproducible development benchmark; no production database writes."""

from __future__ import annotations

import argparse
from datetime import date
import json
from math import log2
from pathlib import Path
from time import perf_counter

from api.job_catalog import JobRecord
from api.job_retrieval import score_candidate_job
from api.resume import JobPreferences
from retrieval.index import search
from retrieval.model import LocalEmbedder, MODELS
from retrieval.source import read_balanced_sample
from retrieval.store import SQLiteEmbeddingStore


QUERIES = Path(__file__).with_name("eval_queries.json")


def baseline(query: dict, jobs: list[JobRecord], *, limit: int = 5) -> list[int]:
    """Adapt the deployed deterministic resume scorer to a job-search query."""
    preferences = JobPreferences(target_job_titles=[query["target_title"]],
                                 prioritized_skills=query["skills"])
    scores = [(score_candidate_job(query["text"], preferences, job).retrieval_score,
               job.id) for job in jobs]
    scores.sort(key=lambda item: (-item[0], item[1]))
    return [job_id for _, job_id in scores[:limit]]


def metric(ids: list[int], judgments: dict[int, bool]) -> dict:
    missing = set(ids) - judgments.keys()
    if missing:
        raise ValueError(f"Missing manual judgments for result IDs: {sorted(missing)}")
    hits = [int(judgments[job_id]) for job_id in ids]
    dcg = sum(hit / log2(rank + 2) for rank, hit in enumerate(hits))
    ideal = sum(1 / log2(rank + 2) for rank in range(min(sum(judgments.values()), len(ids))))
    return {"precision_at_5": round(sum(hits) / len(ids), 3),
            "mrr_at_5": round(next((1 / (i + 1) for i, hit in enumerate(hits) if hit), 0), 3),
            "ndcg_at_5": round(dcg / ideal if ideal else 0, 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/jobs.sqlite3"))
    parser.add_argument("--review", action="store_true", help="Print pooled candidates and text snippets")
    args = parser.parse_args()
    fixture = json.loads(QUERIES.read_text(encoding="utf-8"))
    jobs = read_balanced_sample(per_category=fixture["per_category"],
                                canada_only=True, max_id=fixture["max_id"])
    records = [JobRecord(id=job.job_id, title=job.title, company=job.company,
                         job_category=job.category, location=job.location,
                         requirements=list(job.requirements), nice_to_haves=list(job.nice_to_haves),
                         responsibilities=job.responsibilities, description=job.raw_description,
                         date_posted=date.fromisoformat(job.date_posted) if job.date_posted else None,
                         skills=list(job.skills), salary_min=job.salary_min,
                         salary_max=job.salary_max, salary_type=job.salary_type)
               for job in jobs]
    by_id = {job.job_id: job for job in jobs}
    store = SQLiteEmbeddingStore(args.cache)
    embedder = LocalEmbedder(MODELS["bge-small"])
    output = []
    try:
        for query in fixture["queries"]:
            start = perf_counter()
            baseline_ids = baseline(query, records)
            baseline_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            semantic_ids = [hit.job.job_id for hit in search(query["text"], jobs, store, embedder, limit=5)]
            semantic_ms = (perf_counter() - start) * 1000
            judgments = {int(key): bool(value) for key, value in query.get("judgments", {}).items()}
            row = {"query": query["id"], "baseline_ids": baseline_ids,
                   "semantic_ids": semantic_ids,
                   "baseline_ms": round(baseline_ms, 1),
                   "semantic_ms": round(semantic_ms, 1)}
            if judgments:
                unjudged = (set(baseline_ids) | set(semantic_ids)) - judgments.keys()
                if unjudged:
                    row["unjudged_ids"] = sorted(unjudged)
                else:
                    row["baseline"] = metric(baseline_ids, judgments)
                    row["semantic"] = metric(semantic_ids, judgments)
            if args.review:
                row["review_pool"] = [{"id": job_id, "title": by_id[job_id].title,
                                       "category": by_id[job_id].category,
                                       "description_excerpt": by_id[job_id].raw_description[:700]}
                                      for job_id in dict.fromkeys(baseline_ids + semantic_ids)]
            output.append(row)
    finally:
        store.close()
    print(json.dumps({"pool_size": len(jobs), "model_id": embedder.spec.model_id,
                      "label_type": "author-reviewed" if all("judgments" in q for q in fixture["queries"])
                                    else "unjudged candidate review",
                      "results": output}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
