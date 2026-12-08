"""Build Job Network payloads from versioned local encoder vectors."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
from time import perf_counter
from typing import Protocol

import numpy as np

from retrieval.model import MODELS
from retrieval.preprocess import JobDocument
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


class EmbeddingView(Protocol):
    model_id: str

    def vectors_for(self, jobs: list[JobDocument]) -> np.ndarray: ...


@dataclass
class SQLiteEmbeddingView:
    store: SQLiteEmbeddingStore
    model_id: str

    def vectors_for(self, jobs: list[JobDocument]) -> np.ndarray:
        available, matrix = self.store.vectors_for(jobs, self.model_id)
        if [j.job_id for j in available] != [j.job_id for j in jobs]:
            raise ValueError("Every graph job needs a matching current model/content-hash vector")
        if not np.isfinite(matrix).all() or matrix.shape[0] != len(jobs):
            raise ValueError("Graph vectors are invalid")
        norms = np.linalg.norm(matrix, axis=1)
        if np.any(norms <= 0):
            raise ValueError("Zero-length graph vector")
        return matrix / norms[:, None]


def recent_unique(jobs: list[JobDocument], limit: int) -> list[JobDocument]:
    seen, chosen = set(), []
    for job in sorted(jobs, key=lambda j: (j.date_posted or "", j.job_id), reverse=True):
        identity = tuple(re.sub(r"\W+", "", (value or "").casefold())
                         for value in (job.title, job.company, job.location))
        if identity in seen:
            continue
        seen.add(identity)
        chosen.append(job)
        if len(chosen) >= limit:
            break
    return chosen


def _overlap(left: set[str], right: set[str]) -> float:
    return len(left & right) / len(left | right) if left and right else 0.0


def build_graph(jobs: list[JobDocument], view: EmbeddingView, *, limit: int = 60,
                min_cosine: float = .70, max_neighbours: int = 5,
                projection: dict | None = None) -> dict:
    if not 0 <= min_cosine <= 1 or not 1 <= max_neighbours <= 10:
        raise ValueError("Invalid cosine threshold or neighbour limit")
    selected = recent_unique(jobs, limit)
    if not selected:
        return {"nodes": [], "links": [], "mode": "local-encoder", "model_id": view.model_id}
    matrix = view.vectors_for(selected)
    similarity = matrix @ matrix.T
    np.fill_diagonal(similarity, -1)
    choices = set()
    for i in range(len(selected)):
        order = sorted((j for j in range(len(selected)) if j != i),
                       key=lambda j: (-float(similarity[i, j]), selected[j].job_id))
        for j in order[:max_neighbours]:
            if similarity[i, j] >= min_cosine:
                choices.add((min(i, j), max(i, j)))
    candidates = sorted(choices, key=lambda pair: (-float(similarity[pair]),
                                                    selected[pair[0]].job_id, selected[pair[1]].job_id))
    degrees = [0] * len(selected)
    links = []
    for i, j in candidates:
        if degrees[i] >= max_neighbours or degrees[j] >= max_neighbours:
            continue
        left, right = selected[i], selected[j]
        left_skills, right_skills = set(left.normalized_skills), set(right.normalized_skills)
        left_title = set(re.findall(r"[a-z0-9]+", left.title.casefold()))
        right_title = set(re.findall(r"[a-z0-9]+", right.title.casefold()))
        cosine = round(float(similarity[i, j]), 4)
        links.append({"source": left.job_id, "target": right.job_id, "score": cosine,
                      "description_similarity": cosine,
                      "skill_overlap": round(_overlap(left_skills, right_skills), 4),
                      "title_similarity": round(_overlap(left_title, right_title), 4),
                      "shared_skills": sorted(left_skills & right_skills)[:12], "bridge": False})
        degrees[i] += 1
        degrees[j] += 1
    coordinates = None
    if projection:
        if projection["model_id"] != view.model_id:
            raise ValueError("Projection was fitted to another embedding model")
        coordinates = np.asarray(projection["reducer"].transform(matrix), dtype=np.float32)
        coordinates = (coordinates - np.asarray(projection["center"])) / projection["scale"] * 120
        if coordinates.shape != (len(selected), 3) or not np.isfinite(coordinates).all():
            raise ValueError("Projection coordinates are invalid")
    nodes = []
    for index, job in enumerate(selected):
        node = {"id": job.job_id, "title": job.title, "company": job.company,
                "category": job.category, "location": job.location,
                "date_posted": job.date_posted, "posting_url": job.posting_url,
                "skills": list(job.skills), "requirements": list(job.requirements),
                "responsibilities": job.responsibilities,
                "role_summary": job.search_text[:700], "salary_min": job.salary_min,
                "salary_max": job.salary_max, "salary_type": job.salary_type}
        if coordinates is not None:
            node.update(zip(("x", "y", "z"), (round(float(v), 3) for v in coordinates[index])))
        nodes.append(node)
    return {"nodes": nodes, "links": links, "mode": "local-encoder",
            "model_id": view.model_id, "layout": "umap-3d" if projection else "force",
            "projection_id": projection["projection_id"] if projection else None,
            "weights": {"description": 1.0, "skills": 0.0, "title": 0.0},
            "threshold": min_cosine,
            "diagnostics": {"node_count": len(nodes), "link_count": len(links),
                            "isolated_nodes": sum(degree == 0 for degree in degrees),
                            "median_link_cosine": round(float(np.median([link["score"] for link in links])), 4)
                            if links else None,
                            "cosine_is_not_probability": True,
                            "projected_distance_is_approximate": True}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--pointer", type=Path)
    parser.add_argument("--model-id", default=MODELS["bge-small"].model_id)
    parser.add_argument("--projection", type=Path, help="Trusted local UMAP joblib artifact")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--min-cosine", type=float, default=.70)
    parser.add_argument("--max-neighbours", type=int, default=5)
    args = parser.parse_args()
    if args.pointer:
        pointer = json.loads(args.pointer.read_text(encoding="utf-8"))
        if Path(pointer["snapshot"]).resolve() != args.snapshot.resolve():
            parser.error("Pointer and snapshot differ")
        args.cache, args.model_id = Path(pointer["cache"]), pointer["model_id"]
    if args.cache is None:
        parser.error("Pass --cache or --pointer")
    started = perf_counter()
    jobs = [j for batch in read_snapshot(args.snapshot) for j in batch]
    load_ms = round((perf_counter() - started) * 1000, 1)
    projection = None
    if args.projection:
        import joblib
        projection = joblib.load(args.projection)  # Trust only a locally created artifact.
    if args.output_dir.exists():
        raise FileExistsError("Choose a new graph artifact directory for a safe rebuild")
    store = SQLiteEmbeddingStore(args.cache)
    try:
        view = SQLiteEmbeddingView(store, args.model_id)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        summary = {}
        for limit in (60, 75, 90, 200):
            payload = build_graph(jobs, view, limit=limit,
                                  min_cosine=args.min_cosine,
                                  max_neighbours=args.max_neighbours, projection=projection)
            output = args.output_dir / f"{limit}.json"
            pending = output.with_suffix(".json.tmp")
            pending.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
            pending.replace(output)
            summary[limit] = payload["diagnostics"]
    finally:
        store.close()
    try:
        import psutil
        rss_mb = round(psutil.Process().memory_info().rss / 1048576, 1)
    except ImportError:
        rss_mb = None
    print(json.dumps({"model_id": args.model_id, "snapshot_load_ms": load_ms,
                      "total_ms": round((perf_counter() - started) * 1000, 1),
                      "process_rss_mb": rss_mb, "graphs": summary}, indent=2))


if __name__ == "__main__":
    main()
