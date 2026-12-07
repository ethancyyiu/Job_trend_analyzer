"""Read-only source and local cache commands: python -m retrieval.cli --help."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from retrieval.index import embed_missing, search
from retrieval.model import LocalEmbedder, MODELS
from retrieval.source import read_balanced_sample, read_jobs
from retrieval.store import SQLiteEmbeddingStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "search"))
    parser.add_argument("--model", choices=tuple(MODELS), default="bge-small")
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/jobs.sqlite3"))
    parser.add_argument("--sample-per-category", type=int)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--max-id", type=int)
    parser.add_argument("--canada-only", action="store_true")
    parser.add_argument("--query")
    parser.add_argument("--category")
    parser.add_argument("--company")
    parser.add_argument("--location")
    parser.add_argument("--skill", action="append", default=[])
    parser.add_argument("--posted-after")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.sample_per_category:
        jobs = read_balanced_sample(per_category=args.sample_per_category,
                                    canada_only=args.canada_only, max_id=args.max_id)
    else:
        jobs = [job for batch in read_jobs(canada_only=args.canada_only,
                                          max_id=args.max_id) for job in batch]
    embedder = LocalEmbedder(MODELS[args.model])
    store = SQLiteEmbeddingStore(args.cache)
    try:
        if args.command == "build":
            print(json.dumps({"model_id": embedder.spec.model_id,
                              "preprocess_version": jobs[0].preprocess_version if jobs else None,
                              **embed_missing(jobs, store, embedder)}, indent=2))
        else:
            if not args.query:
                parser.error("search requires --query")
            hits = search(args.query, jobs, store, embedder, limit=args.limit,
                          category=args.category, company=args.company,
                          location=args.location, skills=tuple(args.skill),
                          posted_after=args.posted_after)
            print(json.dumps([{"id": hit.job.job_id, "title": hit.job.title,
                               "company": hit.job.company, "location": hit.job.location,
                               "category": hit.job.category, "score": round(hit.score, 4),
                               "posting_url": hit.job.posting_url} for hit in hits], indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
