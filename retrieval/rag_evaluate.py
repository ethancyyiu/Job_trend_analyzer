"""Development checks for the offline RAG prototype; human grounding review remains separate."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter

from retrieval.providers import GeminiProvider, MockProvider
from retrieval.rag import OfflineRAG
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


def summary(values: list[float]) -> dict | None:
    if not values:
        return None
    values = sorted(values)
    return {"p50": round(median(values), 1), "p95": values[ceil(.95 * len(values)) - 1]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("retrieval/rag_eval_cases.json"))
    parser.add_argument("--snapshot", type=Path, default=Path(".retrieval-cache/jobs-2026-12-07.jsonl"))
    parser.add_argument("--cache", type=Path, default=Path(".retrieval-cache/full-corpus.sqlite3"))
    parser.add_argument("--provider", choices=("mock", "gemini"), default="mock")
    parser.add_argument("--method", choices=("keyword", "semantic", "hybrid", "reranked"), default="keyword")
    parser.add_argument("--max-calls", type=int, default=0,
                        help="Required positive cap for real Gemini calls; mock runs all cases")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.provider == "gemini" and not 1 <= args.max_calls <= 3:
        parser.error("Real Gemini evaluation requires --max-calls 1, 2, or 3")
    fixture = json.loads(args.cases.read_text(encoding="utf-8"))
    manifest = json.loads(args.snapshot.with_suffix(args.snapshot.suffix + ".manifest.json").read_text(encoding="utf-8"))
    if fixture["snapshot_max_id"] != manifest["max_id"]:
        parser.error("Answer benchmark and snapshot do not match")
    started = perf_counter()
    jobs = [job for batch in read_snapshot(args.snapshot) for job in batch]
    load_ms = round((perf_counter() - started) * 1000, 1)
    provider = GeminiProvider() if args.provider == "gemini" else MockProvider()
    cases = fixture["cases"][:args.max_calls] if args.provider == "gemini" else fixture["cases"]
    store = SQLiteEmbeddingStore(args.cache)
    try:
        rag = OfflineRAG(jobs, store, provider, method=args.method)
        rows = []
        for case in cases:
            result = rag.ask(case["question"])
            citation_ids = [entry["id"] for entry in result["citations"]]
            checks = {"intent": result["intent"] == case["intent"],
                      "status": result["status"] == case["expect_status"],
                      "citation_shape": (bool(citation_ids) if result["status"] == "answered"
                                         else not citation_ids),
                      "citation_validity": set(citation_ids).issubset(result["evidence_ids"]),
                      "statistic": all(result["statistics"] and result["statistics"].get(key) == value
                                       for key, value in case.get("expected_stat", {}).items())}
            rows.append({"id": case["id"], "checks": checks, "status": result["status"],
                         "intent": result["intent"], "citations": citation_ids,
                         "latency_ms": result["latency_ms"], "usage": result["usage"],
                         "answer": result["answer"]})
    finally:
        store.close()
    report = {"benchmark": fixture["benchmark"], "generated_at": datetime.now(timezone.utc).isoformat(),
              "provider": args.provider, "method": args.method, "snapshot": args.snapshot.name,
              "catalog_load_ms": load_ms, "case_count": len(rows),
              "automated_checks_passed": sum(all(row["checks"].values()) for row in rows),
              "latency_ms": summary([row["latency_ms"] for row in rows]),
              "input_tokens": sum(row["usage"]["input_tokens"] for row in rows),
              "output_tokens": sum(row["usage"]["output_tokens"] for row in rows),
              "paid_tier_equivalent_usd": sum(row["usage"]["paid_tier_equivalent_usd"] or 0 for row in rows),
              "actual_charge_usd": 0.0 if args.provider == "mock" else None,
              "factual_grounding_human_review": "pending",
              "limitations": "Automated checks verify routing, citation IDs, deterministic expected statistics, and abstention; they do not prove the generated prose is factually grounded.",
              "cases": rows}
    try:
        import psutil
        report["process_rss_mb"] = round(psutil.Process().memory_info().rss / 1048576, 1)
    except ImportError:
        report["process_rss_mb"] = None
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
