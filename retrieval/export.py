"""Export versioned source-preserving JSONL to local ignored storage."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from retrieval.preprocess import PREPROCESS_VERSION, RECORD_VERSION
from retrieval.source import read_jobs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".retrieval-cache/jobs.jsonl"))
    parser.add_argument("--canada-only", action="store_true")
    parser.add_argument("--max-id", type=int, help="Freeze the upper source ID for a repeatable cohort")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with args.output.open("w", encoding="utf-8", newline="\n") as output:
        for batch in read_jobs(limit=args.limit, canada_only=args.canada_only,
                               max_id=args.max_id):
            for job in batch:
                output.write(json.dumps(asdict(job), ensure_ascii=False) + "\n")
                count += 1
    manifest = {"record_version": RECORD_VERSION,
                "preprocess_version": PREPROCESS_VERSION,
                "max_id": args.max_id, "canada_only": args.canada_only,
                "limit": args.limit, "records": count,
                "source": "read-only PostgreSQL postings table"}
    args.output.with_suffix(args.output.suffix + ".manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
