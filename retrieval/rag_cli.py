"""Offline RAG prototype over the frozen snapshot: python -m retrieval.rag_cli --help."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter

from retrieval.providers import GeminiProvider, MockProvider
from retrieval.rag import OfflineRAG
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", required=True)
    parser.add_argument("--snapshot", type=Path, default=Path(".retrieval-cache/jobs-2026-12-07.jsonl"))
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/full-corpus.sqlite3"))
    parser.add_argument("--provider", choices=("mock", "gemini"), default="mock")
    parser.add_argument("--gemini-model", default="gemini-3.5-flash-lite")
    parser.add_argument("--method", choices=("keyword", "semantic", "hybrid", "reranked"), default="hybrid")
    parser.add_argument("--context-chars", type=int, default=7000)
    parser.add_argument("--max-jobs", type=int, default=5)
    parser.add_argument("--resume-file", type=Path, help="Read locally; only extracted skill names enter evidence")
    args = parser.parse_args()
    started = perf_counter()
    jobs = [job for batch in read_snapshot(args.snapshot) for job in batch]
    catalog_load_ms = round((perf_counter() - started) * 1000, 1)
    provider = GeminiProvider(args.gemini_model) if args.provider == "gemini" else MockProvider()
    store = SQLiteEmbeddingStore(args.cache)
    try:
        rag = OfflineRAG(jobs, store, provider, method=args.method,
                         context_chars=args.context_chars, max_jobs=args.max_jobs)
        resume_text = args.resume_file.read_text(encoding="utf-8") if args.resume_file else None
        result = rag.ask(args.question, resume_text=resume_text)
        result["catalog_load_ms"] = catalog_load_ms
        try:
            import psutil
            result["process_rss_mb"] = round(psutil.Process().memory_info().rss / 1048576, 1)
        except ImportError:
            result["process_rss_mb"] = None
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
