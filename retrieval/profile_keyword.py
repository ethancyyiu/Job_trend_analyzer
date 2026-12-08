"""Compare exact legacy and bounded FTS ranking on a frozen query fixture."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from statistics import median
from time import perf_counter

from retrieval.index import filter_jobs
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


def legacy(store: SQLiteEmbeddingStore, query: str, eligible: dict, limit: int) -> list[tuple[int, float]]:
    terms = list(dict.fromkeys(re.findall(r"\w+", query.casefold())))
    if not terms or not eligible:
        return []
    expression = " OR ".join('"' + term + '"' for term in terms)
    rows = store.connection.execute("""
        SELECT rowid, content_hash, preprocess_version,
               bm25(job_texts, 0, 0, 3, 1) AS rank
        FROM job_texts WHERE job_texts MATCH ? ORDER BY rank, rowid
    """, (expression,))
    matches = []
    for job_id, digest, version, rank in rows:
        if eligible.get(job_id) == (digest, version):
            matches.append((job_id, -float(rank)))
            if len(matches) >= limit:
                break
    return matches


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=Path, default=Path("retrieval/eval_queries_v2.json"))
    parser.add_argument("--snapshot", type=Path, default=Path(".retrieval-cache/jobs-2026-12-07.jsonl"))
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/full-corpus.sqlite3"))
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--new-first", action="store_true", help="Reverse timing order to check cache effects")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    jobs = [job for batch in read_snapshot(args.snapshot) for job in batch]
    fixture = json.loads(args.queries.read_text(encoding="utf-8"))
    rows = []
    store = SQLiteEmbeddingStore(args.cache)
    try:
        for query in fixture["queries"]:
            cohort = filter_jobs(jobs, **query.get("filters", {}))
            eligible = {job.job_id: (job.content_hash, job.preprocess_version) for job in cohort}
            if args.new_first:
                start = perf_counter()
                new = store.keyword_ranks(query["text"], eligible, args.limit)
                new_ms = (perf_counter() - start) * 1000
                start = perf_counter()
                old = legacy(store, query["text"], eligible, args.limit)
                old_ms = (perf_counter() - start) * 1000
            else:
                start = perf_counter()
                old = legacy(store, query["text"], eligible, args.limit)
                old_ms = (perf_counter() - start) * 1000
                start = perf_counter()
                new = store.keyword_ranks(query["text"], eligible, args.limit)
                new_ms = (perf_counter() - start) * 1000
            if old != new:
                raise AssertionError(f"Keyword rankings changed for {query['id']}")
            rows.append({"query": query["id"], "filtered": bool(query.get("filters")),
                         "old_ms": round(old_ms, 1), "new_ms": round(new_ms, 1),
                         "same_ranking": True})
    finally:
        store.close()
    report = {"snapshot": args.snapshot.name, "queries": len(rows), "limit": args.limit,
              "same_rankings": all(row["same_ranking"] for row in rows),
              "median_old_ms": round(median(row["old_ms"] for row in rows), 1),
              "median_new_ms": round(median(row["new_ms"] for row in rows), 1),
              "conditions": f"single sequential run, {'new' if args.new_first else 'legacy'} first; exploratory CPU timing",
              "results": rows}
    rendered = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
