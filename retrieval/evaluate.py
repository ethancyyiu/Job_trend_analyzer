"""Offline retrieval comparison on a frozen posting snapshot."""

from __future__ import annotations

import argparse
from datetime import date
import json
from math import ceil, log2
import os
from pathlib import Path
import platform
from statistics import mean, median
from time import perf_counter

from api.job_catalog import JobRecord
from api.job_retrieval import score_candidate_job
from api.resume import JobPreferences
from retrieval.index import filter_jobs, fuse_results, keyword_search, search
from retrieval.model import LocalEmbedder, MODELS
from retrieval.rerank import LocalReranker
from retrieval.source import read_balanced_sample, read_snapshot
from retrieval.store import SQLiteEmbeddingStore


QUERIES = Path(__file__).with_name("eval_queries.json")
METHODS = ("baseline", "keyword", "semantic", "hybrid")


def baseline(query: dict, jobs: list[JobRecord], *, limit: int = 10) -> list[int]:
    preferences = JobPreferences(target_job_titles=[query["target_title"]],
                                 prioritized_skills=query["skills"])
    scores = [(score_candidate_job(query["text"], preferences, job).retrieval_score,
               job.id) for job in jobs]
    scores.sort(key=lambda item: (-item[0], item[1]))
    return [job_id for _, job_id in scores[:limit]]


def metric(ids: list[int], judgments: dict[int, int], *, k: int) -> dict:
    """Pooled metrics require every pooled top-k candidate to have a grade."""
    if set(ids) - judgments.keys():
        raise ValueError("Ranked results contain unjudged jobs")
    grades = [judgments[job_id] for job_id in ids[:k]]
    dcg = sum((2 ** grade - 1) / log2(rank + 2) for rank, grade in enumerate(grades))
    ideal_grades = sorted(judgments.values(), reverse=True)[:k]
    ideal = sum((2 ** grade - 1) / log2(rank + 2)
                for rank, grade in enumerate(ideal_grades))
    relevant = [grade >= 2 for grade in grades]
    known_relevant = sum(grade >= 2 for grade in judgments.values())
    return {f"precision_at_{k}": round(sum(relevant) / k, 3),
            f"recall_at_{k}_known_pool": round(sum(relevant) / known_relevant, 3)
            if known_relevant else None,
            f"mrr_at_{k}": round(next((1 / (i + 1) for i, hit in enumerate(relevant) if hit), 0), 3),
            f"ndcg_at_{k}": round(dcg / ideal if ideal else 0, 3)}


def human_labels(path: Path | None, fixture: dict, query_file: Path,
                 snapshot: Path | None) -> dict[str, dict[int, int]]:
    if path is None:
        return {}
    if not path.exists():
        raise FileNotFoundError(f"Human labels not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if (data.get("snapshot_max_id") != fixture["max_id"] or data.get("source") != "human"
            or data.get("query_set") != query_file.name
            or (snapshot and data.get("snapshot_name") != snapshot.name)):
        raise ValueError("Human labels belong to another snapshot cohort")
    labels = {query: {int(job_id): int(grade) for job_id, grade in entries.items()}
              for query, entries in data["judgments"].items()}
    if any(grade not in (0, 1, 2, 3) for entries in labels.values() for grade in entries.values()):
        raise ValueError("Human labels must be 0, 1, 2, or 3")
    return labels


def rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1048576, 1)
    except ImportError:
        return None


def latency_summary(values: list[float]) -> dict | None:
    values = sorted(values)
    return {"p50": round(median(values), 1),
            "p95": values[ceil(.95 * len(values)) - 1]} if values else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/jobs.sqlite3"))
    parser.add_argument("--queries", type=Path, default=QUERIES)
    parser.add_argument("--snapshot", type=Path, help="Frozen JSONL catalog used for indexing")
    parser.add_argument("--output", type=Path, help="Write reviewable JSON instead of printing it")
    parser.add_argument("--review", action="store_true", help="Include pooled candidate excerpts")
    parser.add_argument("--labels", type=Path, help="Separate human annotation JSON")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--reranker", choices=("none", "tinybert-l2", "minilm-l6"), default="none")
    parser.add_argument("--rerank-candidates", type=int, default=20)
    parser.add_argument("--rerank-batch-size", type=int, default=8)
    parser.add_argument("--rerank-revision")
    parser.add_argument("--allow-model-download", action="store_true")
    parser.add_argument("--skip-baseline", action="store_true",
                        help="Omit the slow deterministic resume scorer")
    parser.add_argument("--max-queries", type=int, help="Development smoke benchmark only")
    args = parser.parse_args()
    if args.k < 1 or (args.max_queries is not None and args.max_queries < 1):
        parser.error("k and max-queries must be positive")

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
               for job in jobs] if not args.skip_baseline else []
    records_by_id = {record.id: record for record in records}
    by_id = {job.job_id: job for job in jobs}
    store = SQLiteEmbeddingStore(args.cache)
    embedder = LocalEmbedder(MODELS["bge-small"])
    reranker = (LocalReranker(args.reranker, revision=args.rerank_revision,
                              candidate_count=args.rerank_candidates,
                              batch_size=args.rerank_batch_size,
                              local_files_only=not args.allow_model_download)
                if args.reranker != "none" else None)
    labels = human_labels(args.labels, fixture, args.queries, args.snapshot)
    memory_before = rss_mb()
    output = []
    try:
        available, _ = store.vectors_for(jobs, embedder.spec.model_id)
        keyword_covered = store.keyword_coverage(jobs)
        if len(available) != len(jobs) or keyword_covered != len(jobs):
            raise RuntimeError(f"Build the selected cohort first: semantic {len(available)}/{len(jobs)}, "
                               f"keyword {keyword_covered}/{len(jobs)}")
        for query in fixture["queries"][:args.max_queries]:
            filters = query.get("filters", {})
            candidates = filter_jobs(jobs, **filters)
            baseline_ids = []
            baseline_ms = None
            if not args.skip_baseline:
                start = perf_counter()
                baseline_ids = baseline(query, [records_by_id[job.job_id] for job in candidates], limit=args.k)
                baseline_ms = (perf_counter() - start) * 1000
            depth = max(100, args.k, args.rerank_candidates)
            start = perf_counter()
            keyword = keyword_search(query["text"], jobs, store, limit=depth, **filters)
            keyword_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            semantic = search(query["text"], jobs, store, embedder, limit=depth, **filters)
            semantic_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            hybrid = fuse_results(keyword, semantic, limit=depth)
            fusion_ms = (perf_counter() - start) * 1000
            row = {"query": query["id"], "query_text": query["text"],
                   "query_type": query.get("type"),
                   "candidate_count": len(candidates), "filters": filters,
                   "baseline_ids": baseline_ids,
                   "keyword_ids": [hit.job.job_id for hit in keyword[:args.k]],
                   "semantic_ids": [hit.job.job_id for hit in semantic[:args.k]],
                   "hybrid_ids": [hit.job.job_id for hit in hybrid[:args.k]],
                   "keyword_ms": round(keyword_ms, 1),
                   "semantic_ms": round(semantic_ms, 1),
                   "hybrid_ms": round(keyword_ms + semantic_ms + fusion_ms, 1)}
            if not args.skip_baseline:
                row["baseline_ids"] = baseline_ids
                row["baseline_ms"] = round(baseline_ms, 1)
            else:
                del row["baseline_ids"]
            methods = METHODS[1:] if args.skip_baseline else METHODS
            if reranker:
                reranked, timing = reranker.rerank(query["text"], hybrid, limit=args.k)
                row["reranked_ids"] = [hit.job.job_id for hit in reranked]
                row["reranked_ms"] = round(row["hybrid_ms"] + timing.inference_ms, 1)
                row["rerank_inference_ms"] = round(timing.inference_ms, 1)
                methods += ("reranked",)
            ranked = {name: row[f"{name}_ids"] for name in methods}
            if filters:
                eligible = {job.job_id for job in candidates}
                row["filter_violations"] = {name: sorted(set(ids) - eligible)
                                            for name, ids in ranked.items()}
            pool = list(dict.fromkeys(job_id for ids in ranked.values() for job_id in ids))
            authored = {int(key): (3 if value is True else 0 if value is False else int(value))
                        for key, value in query.get("judgments", {}).items()}
            human = labels.get(query["id"], {})
            judgments = {**authored, **human}
            if any(grade not in (0, 1, 2, 3) for grade in judgments.values()):
                raise ValueError(f"Invalid relevance grade for query {query['id']}")
            unjudged = set(pool) - judgments.keys()
            row["pool_size"] = len(pool)
            row["judged_count"] = len(pool) - len(unjudged)
            row["unjudged_ids"] = sorted(unjudged)
            if not unjudged:
                pool_labels = {job_id: judgments[job_id] for job_id in pool}
                for name, ids in ranked.items():
                    if ids:
                        row[name] = metric(ids, pool_labels, k=args.k)
            if args.review:
                row["review_pool"] = [{"id": job_id, "title": by_id[job_id].title,
                                       "company": by_id[job_id].company,
                                       "location": by_id[job_id].location,
                                       "category": by_id[job_id].category,
                                       "posting_url": by_id[job_id].posting_url,
                                       "judgment": judgments.get(job_id),
                                       "judgment_source": ("human" if job_id in human else
                                                           "fixture" if job_id in authored else None),
                                       "description_excerpt": by_id[job_id].raw_description[:700]}
                                      for job_id in pool]
            output.append(row)
    finally:
        store.close()
    latency = {}
    warm_latency = {}
    report_methods = (METHODS[1:] if args.skip_baseline else METHODS) + (("reranked",) if reranker else ())
    for name in report_methods:
        latency[name] = latency_summary([row[f"{name}_ms"] for row in output])
        warm_latency[name] = latency_summary([row[f"{name}_ms"] for row in output[1:]])
    metrics = {}
    for name in report_methods:
        rows = [row[name] for row in output if name in row]
        if rows:
            metrics[name] = {key: round(mean(row[key] for row in rows if row[key] is not None), 3)
                             if any(row[key] is not None for row in rows) else None
                             for key in rows[0]}
    report = {"pool_size": len(jobs), "query_count": len(output), "k": args.k,
              "query_set": args.queries.name,
              "snapshot_name": args.snapshot.name if args.snapshot else None,
              "hardware": {"platform": platform.platform(),
                           "processor": platform.processor(), "logical_cpus": os.cpu_count()},
              "benchmark_split": fixture.get("split", "legacy"),
              "model_id": embedder.spec.model_id,
              "indexed_jobs": {"semantic": len(available), "keyword": keyword_covered},
              "latency_ms": latency, "warm_latency_ms_excluding_first_query": warm_latency,
              "rerank_inference_ms": (latency_summary([row["rerank_inference_ms"] for row in output])
                                      if reranker else None),
              "metrics_complete_queries_only": metrics,
              "complete_query_count": sum(not row["unjudged_ids"] for row in output),
              "filter_check": {"filtered_queries": sum(bool(row["filters"]) for row in output),
                               "violating_hits": sum(len(ids) for row in output
                                                     for ids in row.get("filter_violations", {}).values()),
                               "convention": "Checks rank IDs against the implemented metadata predicate, not independently verified geography or employment eligibility."},
              "relevance_scale": "0 irrelevant, 1 marginal, 2 relevant, 3 highly relevant",
              "judgment_convention": "Quality metrics require every pooled top-k candidate for a query to be judged. Recall uses known relevant pooled candidates, not all relevant jobs in the corpus. Unjudged jobs are never grade 0.",
              "label_sources": {"fixture": "author labels in query file", "human": "separate annotation file"},
              "reranker": ({"model": reranker.model_name, "revision": reranker.revision,
                             "candidate_count": reranker.candidate_count,
                             "batch_size": reranker.batch_size,
                             "load_ms": round(reranker.load_ms, 1),
                             "rss_before_load_mb": reranker.rss_before_load_mb,
                             "rss_after_load_mb": reranker.rss_after_load_mb,
                             "rss_after_inference_mb": reranker.rss_after_inference_mb,
                             "process_rss_start_mb": memory_before,
                             "process_rss_end_mb": rss_mb()}
                            if reranker else None),
              "results": output}
    rendered = json.dumps(report, ensure_ascii=True, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
