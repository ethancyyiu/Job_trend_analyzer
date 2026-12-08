"""Build a verified local staging index and atomically publish its pointer."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from retrieval.index import embed_missing
from retrieval.model import LocalEmbedder, MODELS, local_model_spec
from retrieval.refresh_plan import plan_refresh
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


def _manifest(path: Path) -> dict:
    data = json.loads(path.with_suffix(path.suffix + ".manifest.json").read_text(encoding="utf-8"))
    if data.get("canada_only") or data.get("limit") is not None or data.get("records", 0) < 1:
        raise ValueError("Index refresh requires a complete, unfiltered source export")
    return data


def _hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".tmp")
    with pending.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, path)


def refresh_snapshot(snapshot: Path, staging: Path, embedder: LocalEmbedder,
                     *, active: Path | None = None, previous_snapshot: Path | None = None,
                     prune_removed: bool = False, pointer: Path | None = None,
                     batch_size: int = 16) -> dict:
    snapshot, staging = snapshot.resolve(), staging.resolve()
    manifest = _manifest(snapshot)
    if staging.exists():
        raise FileExistsError(f"Staging index already exists: {staging}")
    if active is not None and not active.is_file():
        raise FileNotFoundError(f"Active cache is missing: {active}")
    if prune_removed and previous_snapshot is None:
        raise ValueError("Pruning requires the previous complete snapshot")
    previous = None
    if previous_snapshot:
        _manifest(previous_snapshot)
        previous = {j.job_id: j for batch in read_snapshot(previous_snapshot) for j in batch}
    jobs = [j for batch in read_snapshot(snapshot) for j in batch]
    if len(jobs) != manifest["records"] or len({j.job_id for j in jobs}) != len(jobs):
        raise ValueError("Snapshot count or job IDs are invalid")
    if any(j.preprocess_version != manifest["preprocess_version"] for j in jobs):
        raise ValueError("Mixed preprocessing versions in snapshot")
    current_ids = {j.job_id for j in jobs}
    removed = sorted(set(previous or ()) - current_ids)
    if prune_removed and len(removed) > max(1, int(.02 * len(previous))):
        raise ValueError("More than 2% of previous postings disappeared; investigate before pruning")
    staging.parent.mkdir(parents=True, exist_ok=True)
    if active is not None:
        source = sqlite3.connect(active.resolve().as_uri() + "?mode=ro", uri=True)
        destination = sqlite3.connect(staging)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
    store = SQLiteEmbeddingStore(staging)
    try:
        cached = store.cached_hashes(embedder.spec.model_id, manifest["preprocess_version"])
        plan = plan_refresh(jobs, cached,
                            previous={i: (j.content_hash, j.source_hash) for i, j in previous.items()}
                            if previous is not None else None)
        build = embed_missing(jobs, store, embedder, batch_size=batch_size)
        if prune_removed:
            store.prune_jobs(removed)
        available, _ = store.vectors_for(jobs, embedder.spec.model_id)
        keyword_count = store.keyword_coverage(jobs)
        if len(available) != len(jobs) or keyword_count != len(jobs):
            raise RuntimeError("Staging index failed full snapshot coverage validation")
    finally:
        store.close()
    result = {"snapshot": str(snapshot), "snapshot_sha256": _hash(snapshot),
              "cache": str(staging), "model_id": embedder.spec.model_id,
              "preprocess_version": manifest["preprocess_version"],
              "records": len(jobs), "plan": plan, "build": build,
              "removed_ids_pruned": len(removed) if prune_removed else 0,
              "removed_ids_retained": 0 if prune_removed else len(removed),
              "expiry_status": "unknown; posting age is not proof of expiry",
              "keyword_coverage": keyword_count, "semantic_coverage": len(available),
              "completed_utc": datetime.now(timezone.utc).isoformat()}
    _atomic_json(staging.with_suffix(staging.suffix + ".report.json"), result)
    if pointer:
        _atomic_json(pointer, {key: result[key] for key in
                             ("snapshot", "snapshot_sha256", "cache", "model_id",
                              "preprocess_version", "records", "completed_utc")})
    return result


def post_scrape_refresh() -> dict | None:
    """Opt-in hook for a scraper running on a machine with persistent index storage."""
    workdir = os.getenv("MARKET_PULSE_INDEX_DIR")
    if not workdir:
        return None
    folder = Path(workdir).resolve()
    pointer = folder / "current.json"
    prior = json.loads(pointer.read_text(encoding="utf-8")) if pointer.is_file() else {}
    model_dir = os.getenv("MARKET_PULSE_INDEX_MODEL_DIR")
    spec = local_model_spec(model_dir) if model_dir else MODELS[os.getenv("MARKET_PULSE_INDEX_MODEL", "bge-small")]
    if (prior and prior["model_id"] != spec.model_id and
            os.getenv("MARKET_PULSE_ALLOW_MODEL_SWITCH") != "1"):
        raise ValueError("Model changed; set MARKET_PULSE_ALLOW_MODEL_SWITCH=1 for a staged full rebuild")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    snapshot = folder / f"jobs-{stamp}.jsonl"
    staging = folder / f"index-{stamp}.sqlite3"
    subprocess.run([sys.executable, "-m", "retrieval.export", "--output", str(snapshot)], check=True)
    return refresh_snapshot(snapshot, staging, LocalEmbedder(spec),
                            active=Path(prior["cache"]) if prior else None,
                            previous_snapshot=Path(prior["snapshot"]) if prior else None,
                            prune_removed=bool(prior), pointer=pointer)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--active", type=Path)
    parser.add_argument("--previous-snapshot", type=Path)
    parser.add_argument("--pointer", type=Path)
    parser.add_argument("--model", choices=tuple(MODELS), default="bge-small")
    parser.add_argument("--model-dir", type=Path, help="Local fine-tuned Sentence Transformers final model")
    parser.add_argument("--prune-removed", action="store_true",
                        help="Only IDs absent from the previous and current complete exports")
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("Batch size must be positive")
    spec = local_model_spec(args.model_dir) if args.model_dir else MODELS[args.model]
    result = refresh_snapshot(args.snapshot, args.staging, LocalEmbedder(spec),
                              active=args.active, previous_snapshot=args.previous_snapshot,
                              prune_removed=args.prune_removed, pointer=args.pointer,
                              batch_size=args.batch_size)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
