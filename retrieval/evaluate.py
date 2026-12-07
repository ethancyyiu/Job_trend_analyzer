"""Small, reproducible development benchmark; no production database writes."""

from __future__ import annotations

import argparse
from datetime import date
import json
from math import ceil, log2
from pathlib import Path
from statistics import median
from time import perf_counter

from api.job_catalog import JobRecord
from api.job_retrieval import score_candidate_job
from api.resume import JobPreferences
from retrieval.index import filter_jobs, fuse_results, keyword_search, search
from retrieval.model import LocalEmbedder, MODELS
from retrieval.source import read_balanced_sample, read_snapshot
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


def metric(ids: list[int], judgments: dict[int, int]) -> dict:
    missing = set(ids) - judgments.keys()
    if missing:
        raise ValueError(f"Missing manual judgments for result IDs: {sorted(missing)}")
    grades = [judgments[job_id] for job_id in ids]
    dcg = sum((2 ** grade - 1) / log2(rank + 2) for rank, grade in enumerate(grades))
    ideal_grades = sorted(judgments.values(), reverse=True)[:len(ids)]
    ideal = sum((2 ** grade - 1) / log2(rank + 2)
                for rank, grade in enumerate(ideal_grades))
    relevant = [grade >= 2 for grade in grades]
    return {"precision_at_5": round(sum(relevant) / len(ids), 3),
            "mrr_at_5": round(next((1 / (i + 1) for i, hit in enumerate(relevant) if hit), 0), 3),
            "ndcg_at_5": round(dcg / ideal if ideal else 0, 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/jobs.sqlite3"))
    parser.add_argument("--queries", type=Path, default=QUERIES)
    parser.add_argument("--snapshot", type=Path, help="Frozen JSONL catalog used for indexing")
    parser.add_argument("--output", type=Path, help="Write reviewable JSON instead of printing it")
    parser.add_argument("--review", action="store_true", help="Print pooled candidates and text snippets")
    args = parser.parse_args()
    fixture = json.loads(args.queries.read_text(encoding="utf-8"))
    if fixture.get("pool") == "full" and not args.snapshot:
        parser.error("full-corpus evaluation requires --snapshot")
    if args.snapshot:
        manifest = json.loads(args.snapshot.with_suffix(args.snapshot.suffix + ".manifest.json").read_text(encoding="utf-8"))
        if (manifest["max_id"] != fixture["max_id"] or manifest["canada_only"] or
                manifest["limit"] is not None):
            parser.error("snapshot cohort does not match the query fixture")
        jobs = [job for batch in read_snapshot(args.snapshot) for job in batch]
    else:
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
    records_by_id = {record.id: record for record in records}
    by_id = {job.job_id: job for job in jobs}
    store = SQLiteEmbeddingStore(args.cache)
    embedder = LocalEmbedder(MODELS["bge-small"])
    output = []
    try:
        available, _ = store.vectors_for(jobs, embedder.spec.model_id)
        keyword_covered = store.keyword_coverage(jobs)
        if len(available) != len(jobs) or keyword_covered != len(jobs):
            raise RuntimeError(f"Build the selected cohort first: semantic {len(available)}/{len(jobs)}, "
                               f"keyword {keyword_covered}/{len(jobs)}")
        for query in fixture["queries"]:
            filters = query.get("filters", {})
            candidates = filter_jobs(jobs, **filters)
            start = perf_counter()
            baseline_ids = baseline(query, [records_by_id[job.job_id] for job in candidates])
            baseline_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            keyword = keyword_search(query["text"], jobs, store, limit=100, **filters)
            keyword_ids = [hit.job.job_id for hit in keyword[:5]]
            keyword_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            semantic = search(query["text"], jobs, store, embedder, limit=100, **filters)
            semantic_ids = [hit.job.job_id for hit in semantic[:5]]
            semantic_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            hybrid_ids = [hit.job.job_id for hit in
                          fuse_results(keyword, semantic, limit=5)]
            hybrid_ms = keyword_ms + semantic_ms + (perf_counter() - start) * 1000
            judgments = {int(key): (3 if value is True else 0 if value is False else int(value))
                         for key, value in query.get("judgments", {}).items()}
            if any(grade not in (0, 1, 2, 3) for grade in judgments.values()):
                raise ValueError(f"Invalid relevance grade for query {query['id']}")
            row = {"query": query["id"], "candidate_count": len(candidates),
                   "filters": filters, "baseline_ids": baseline_ids,
                   "keyword_ids": keyword_ids, "semantic_ids": semantic_ids,
                   "hybrid_ids": hybrid_ids,
                   "baseline_ms": round(baseline_ms, 1), "keyword_ms": round(keyword_ms, 1),
                   "semantic_ms": round(semantic_ms, 1), "hybrid_ms": round(hybrid_ms, 1)}
            ranked = {name: row[f"{name}_ids"] for name in
                      ("baseline", "keyword", "semantic", "hybrid")}
            unjudged = set().union(*(set(ids) for ids in ranked.values())) - judgments.keys()
            if unjudged:
                row["unjudged_ids"] = sorted(unjudged)
            for name, ids in ranked.items():
                if ids and set(ids).issubset(judgments):
                    row[name] = metric(ids, judgments)
            if args.review:
                row["review_pool"] = [{"id": job_id, "title": by_id[job_id].title,
                                       "company": by_id[job_id].company,
                                       "location": by_id[job_id].location,
                                       "category": by_id[job_id].category,
                                       "posting_url": by_id[job_id].posting_url,
                                       "judgment": judgments.get(job_id),
                                       "description_excerpt": by_id[job_id].raw_description[:700]}
                                      for job_id in dict.fromkeys(
                                          baseline_ids + keyword_ids + semantic_ids + hybrid_ids)]
            output.append(row)
    finally:
        store.close()
    latency = {}
    for name in ("baseline", "keyword", "semantic", "hybrid"):
        values = sorted(row[f"{name}_ms"] for row in output)
        if values:
            latency[name] = {"p50": round(median(values), 1),
                             "p95": values[ceil(.95 * len(values)) - 1]}
    report = {"pool_size": len(jobs), "model_id": embedder.spec.model_id,
              "indexed_jobs": {"semantic": len(available), "keyword": keyword_covered},
              "latency_ms": latency,
              "relevance_scale": "0 irrelevant, 1 marginal, 2 relevant, 3 highly relevant",
              "label_type": "partially author-reviewed" if any(q.get("judgments") for q in fixture["queries"])
                            else "unjudged candidate review", "results": output}
    rendered = json.dumps(report, ensure_ascii=True, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
