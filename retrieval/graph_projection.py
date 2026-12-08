"""Fit a versioned 3D UMAP on cached vectors; run this fitting command manually."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import random
from time import perf_counter

import numpy as np

from retrieval.graph_artifact import SQLiteEmbeddingView
from retrieval.model import MODELS
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


def neighborhood_recall(original: np.ndarray, reduced: np.ndarray, k: int = 10) -> float:
    """Fraction of original-space neighbours retained within a bounded check set."""
    if len(original) <= k:
        raise ValueError("Need more check points than neighbours")
    high = original @ original.T
    low = np.sum((reduced[:, None, :] - reduced[None, :, :]) ** 2, axis=2)
    np.fill_diagonal(high, -np.inf)
    np.fill_diagonal(low, np.inf)
    high_ids = np.argsort(-high, axis=1)[:, :k]
    low_ids = np.argsort(low, axis=1)[:, :k]
    return round(float(np.mean([len(set(a) & set(b)) / k for a, b in zip(high_ids, low_ids)])), 4)


def representative_sample(jobs, count: int, seed: int):
    """Uniform seeded sample preserves the snapshot's observed role mix."""
    return random.Random(seed).sample(jobs, count)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--pointer", type=Path)
    parser.add_argument("--model-id", default=MODELS["bge-small"].model_id)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample-size", type=int, default=2500)
    parser.add_argument("--check-size", type=int, default=300)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--neighbors", type=int, default=15)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output path; projection artifacts are immutable")
    if args.sample_size < 100 or args.check_size < 20 or args.neighbors < 2:
        parser.error("Need at least 100 fit jobs, 20 check jobs, and 2 neighbours")
    if args.pointer:
        pointer = json.loads(args.pointer.read_text(encoding="utf-8"))
        if Path(pointer["snapshot"]).resolve() != args.snapshot.resolve():
            parser.error("Pointer and snapshot differ")
        args.cache, args.model_id = Path(pointer["cache"]), pointer["model_id"]
    if args.cache is None:
        parser.error("Pass --cache or --pointer")

    import joblib
    import umap
    import sklearn
    from sklearn.manifold import trustworthiness

    started = perf_counter()
    jobs = [j for batch in read_snapshot(args.snapshot) for j in batch]
    if args.sample_size + args.check_size > len(jobs):
        parser.error("Fit and check samples exceed snapshot size")
    selected = representative_sample(jobs, args.sample_size + args.check_size, args.seed)
    store = SQLiteEmbeddingStore(args.cache)
    try:
        view = SQLiteEmbeddingView(store, args.model_id)
        matrix = view.vectors_for(selected)
    finally:
        store.close()
    train, check = matrix[:args.sample_size], matrix[args.sample_size:]
    reducer = umap.UMAP(n_components=3, n_neighbors=args.neighbors,
                        metric="cosine", min_dist=.1, random_state=args.seed,
                        transform_seed=args.seed)
    fitted = reducer.fit_transform(train)
    fit_seconds = round(perf_counter() - started, 2)
    transformed = reducer.transform(check)
    center = np.median(fitted, axis=0).astype(float)
    scale = float(np.percentile(np.linalg.norm(fitted - center, axis=1), 95))
    if scale <= 0 or not np.isfinite(transformed).all():
        raise ValueError("Invalid UMAP projection")
    identity = sha256(json.dumps({"model_id": args.model_id, "seed": args.seed,
                                  "fit_records": [(j.job_id, j.content_hash)
                                                  for j in selected[:args.sample_size]],
                                  "neighbors": args.neighbors, "metric": "cosine",
                                  "min_dist": .1, "umap_version": umap.__version__,
                                  "sklearn_version": sklearn.__version__}, sort_keys=True).encode()).hexdigest()
    bundle = {"projection_id": identity, "model_id": args.model_id,
              "reducer": reducer, "center": center.tolist(), "scale": scale,
              "seed": args.seed, "fit_job_ids": [j.job_id for j in selected[:args.sample_size]]}
    report = {"projection_id": identity, "model_id": args.model_id,
              "snapshot": args.snapshot.name,
              "fit_count": len(train), "held_out_check_count": len(check),
              "seed": args.seed, "n_neighbors": args.neighbors,
              "umap_version": umap.__version__, "sklearn_version": sklearn.__version__,
              "held_out_neighborhood_recall_at_10": neighborhood_recall(check, transformed),
              "held_out_trustworthiness_at_10": round(float(trustworthiness(
                  check, transformed, n_neighbors=10, metric="cosine")), 4),
              "fit_seconds_including_load": fit_seconds,
              "total_seconds": round(perf_counter() - started, 2),
              "limitation": "Check metrics compare only the bounded held-out subset; UMAP distances are approximate and not calibrated job relevance."}
    try:
        import psutil
        report["process_rss_mb"] = round(psutil.Process().memory_info().rss / 1048576, 1)
    except ImportError:
        report["process_rss_mb"] = None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    pending = args.output.with_suffix(args.output.suffix + ".tmp")
    joblib.dump(bundle, pending)
    pending.replace(args.output)
    args.output.with_suffix(args.output.suffix + ".report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
