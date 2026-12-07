"""Small local persistent cache for offline development and benchmarks."""

from __future__ import annotations

from pathlib import Path
import sqlite3

import numpy as np

from retrieval.preprocess import JobDocument


class SQLiteEmbeddingStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute("""
            CREATE TABLE IF NOT EXISTS job_embeddings (
                job_id INTEGER NOT NULL,
                model_id TEXT NOT NULL,
                preprocess_version TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                dimensions INTEGER NOT NULL,
                vector BLOB NOT NULL,
                embedded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (job_id, model_id, preprocess_version)
            )
        """)
        self.connection.commit()

    def close(self):
        self.connection.close()

    def cached_hashes(self, model_id: str, preprocess_version: str) -> dict[int, str]:
        return dict(self.connection.execute(
            "SELECT job_id, content_hash FROM job_embeddings WHERE model_id=? AND preprocess_version=?",
            (model_id, preprocess_version),
        ).fetchall())

    def upsert(self, jobs: list[JobDocument], vectors: np.ndarray, model_id: str):
        if len(jobs) != len(vectors):
            raise ValueError("Job and vector counts differ")
        rows = [(job.job_id, model_id, job.preprocess_version, job.content_hash,
                 len(vector), np.asarray(vector, dtype="<f4").tobytes())
                for job, vector in zip(jobs, vectors)]
        with self.connection:
            self.connection.executemany("""
                INSERT INTO job_embeddings
                    (job_id, model_id, preprocess_version, content_hash, dimensions, vector)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, model_id, preprocess_version) DO UPDATE SET
                    content_hash=excluded.content_hash, dimensions=excluded.dimensions,
                    vector=excluded.vector, embedded_at=CURRENT_TIMESTAMP
            """, rows)

    def vectors_for(self, jobs: list[JobDocument], model_id: str) -> tuple[list[JobDocument], np.ndarray]:
        if not jobs:
            return [], np.empty((0, 0), dtype=np.float32)
        cached = {}
        for offset in range(0, len(jobs), 500):
            part = jobs[offset:offset + 500]
            placeholders = ",".join("?" for _ in part)
            rows = self.connection.execute(
                f"SELECT job_id, content_hash, dimensions, vector FROM job_embeddings "
                f"WHERE model_id=? AND preprocess_version=? AND job_id IN ({placeholders})",
                (model_id, part[0].preprocess_version, *[job.job_id for job in part]),
            )
            cached.update({row[0]: row[1:] for row in rows})
        available, vectors = [], []
        for job in jobs:
            row = cached.get(job.job_id)
            if row is None or row[0] != job.content_hash:
                continue
            vector = np.frombuffer(row[2], dtype="<f4")
            if len(vector) != row[1]:
                continue
            available.append(job)
            vectors.append(vector)
        if not vectors:
            return [], np.empty((0, 0), dtype=np.float32)
        return available, np.stack(vectors)
