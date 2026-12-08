"""Read-only plan for refreshing a local snapshot index after a future scrape."""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3

from retrieval.model import MODELS
from retrieval.source import read_snapshot


def plan_refresh(jobs, cached: dict[int, str], *, previous: dict[int, tuple[str, str]] | None = None,
                 stale_before: str | None = None) -> dict:
    current = {job.job_id: job for job in jobs}
    new = [job_id for job_id in current if job_id not in cached]
    changed = [job_id for job_id, job in current.items()
               if job_id in cached and cached[job_id] != job.content_hash]
    removed = sorted(set(cached) - current.keys())
    metadata_only = [job_id for job_id, job in current.items()
                     if previous and job_id in previous
                     and previous[job_id][0] == job.content_hash
                     and previous[job_id][1] != job.source_hash]
    old_dates = [job.job_id for job in current.values()
                 if stale_before and job.date_posted and job.date_posted < stale_before]
    return {"snapshot_records": len(current), "new_embeddings": len(new),
            "changed_embeddings": len(changed),
            "cached_unchanged": len(current) - len(new) - len(changed),
            "metadata_only_changes": len(metadata_only) if previous is not None else None,
            "missing_from_snapshot": len(removed), "missing_from_snapshot_ids": removed,
            "older_than_cutoff": len(old_dates) if stale_before else None,
            "older_than_cutoff_is_not_expiry": True,
            "new_id_examples": new[:20], "changed_id_examples": changed[:20]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--previous-snapshot", type=Path)
    parser.add_argument("--model", choices=tuple(MODELS), default="bge-small")
    parser.add_argument("--stale-before", help="ISO date; age signal only, not proof of expiry")
    args = parser.parse_args()
    if args.stale_before:
        date.fromisoformat(args.stale_before)
    if not args.cache.exists():
        parser.error("Cache does not exist; build a new staging cache")
    previous = ({job.job_id: (job.content_hash, job.source_hash)
                 for batch in read_snapshot(args.previous_snapshot) for job in batch}
                if args.previous_snapshot else None)
    current = [job for batch in read_snapshot(args.snapshot) for job in batch]
    manifest = json.loads(args.snapshot.with_suffix(args.snapshot.suffix + ".manifest.json").read_text(encoding="utf-8"))
    if manifest["canada_only"] or manifest["limit"] is not None:
        parser.error("Removal detection requires a full, unfiltered export")
    if args.previous_snapshot:
        old_manifest = json.loads(args.previous_snapshot.with_suffix(args.previous_snapshot.suffix + ".manifest.json").read_text(encoding="utf-8"))
        if old_manifest["canada_only"] or old_manifest["limit"] is not None:
            parser.error("Previous export must also be full and unfiltered")
    connection = sqlite3.connect(args.cache.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        model_id = MODELS[args.model].model_id
        cached = dict(connection.execute("""
            SELECT job_id, content_hash FROM job_embeddings
            WHERE model_id=? AND preprocess_version=?
        """, (model_id, manifest["preprocess_version"])))
        available_models = [row[0] for row in connection.execute(
            "SELECT DISTINCT model_id FROM job_embeddings")]
    finally:
        connection.close()
    report = {"snapshot": args.snapshot.name, "model_id": model_id,
              "available_models": available_models,
              "rebuild_in_staging_cache": model_id not in available_models,
              **plan_refresh(current, cached, previous=previous, stale_before=args.stale_before),
              "next_action": "Build against a new cache path for a new model; verify full coverage before switching readers. For the same model, embed only new or changed content. Remove IDs only after confirming a compatible full export. No cache writes occurred."}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
