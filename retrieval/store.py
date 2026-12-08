"""Small local persistent cache for offline development and benchmarks."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import re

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
        self.connection.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS job_texts USING fts5(
                content_hash UNINDEXED, preprocess_version UNINDEXED,
                title, search_text
            )
        """)
        self.connection.commit()
        self._text_count: int | None = None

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

    def upsert_texts(self, jobs: list[JobDocument]) -> int:
        """Refresh only changed FTS rows, keyed by the stable source ID."""
        if not jobs:
            return 0
        placeholders = ",".join("?" for _ in jobs)
        previous = {row[0]: row[1:] for row in self.connection.execute(
            f"SELECT rowid, content_hash, preprocess_version FROM job_texts WHERE rowid IN ({placeholders})",
            [job.job_id for job in jobs],
        )}
        changed = [job for job in jobs if previous.get(job.job_id) !=
                   (job.content_hash, job.preprocess_version)]
        with self.connection:
            self.connection.executemany("DELETE FROM job_texts WHERE rowid=?",
                                        [(job.job_id,) for job in changed])
            self.connection.executemany("""
                INSERT INTO job_texts(rowid, content_hash, preprocess_version, title, search_text)
                VALUES (?, ?, ?, ?, ?)
            """, [(job.job_id, job.content_hash, job.preprocess_version,
                     job.title, job.search_text) for job in changed])
        if changed:
            self._text_count = None
        return len(changed)

    def keyword_ranks(self, query: str, eligible: dict[int, tuple[str, str]],
                      limit: int) -> list[tuple[int, float]]:
        """FTS5 BM25 ranks; quote terms so user text cannot become FTS syntax."""
        terms = list(dict.fromkeys(re.findall(r"\w+", query.casefold())))
        if not terms or not eligible:
            return []
        expression = " OR ".join('"' + term + '"' for term in terms)
        sql = """
            SELECT rowid, content_hash, preprocess_version,
                   bm25(job_texts, 0, 0, 3, 1) AS rank
            FROM job_texts WHERE job_texts MATCH ? ORDER BY rank, rowid
        """
        if self._text_count is None:
            self._text_count = self.connection.execute("SELECT COUNT(*) FROM job_texts").fetchone()[0]
        if len(eligible) == self._text_count:
            # SQL top-k avoids sorting/materializing every broad match in Python.
            # Expand when stale rows are skipped so the valid ranked prefix stays exact.
            depth = min(limit, self._text_count)
            while depth:
                rows = self.connection.execute(sql + " LIMIT ?", (expression, depth)).fetchall()
                matches = [(job_id, -float(rank)) for job_id, content_hash, version, rank in rows
                           if eligible.get(job_id) == (content_hash, version)]
                if len(matches) >= limit or len(rows) < depth or depth == self._text_count:
                    return matches[:limit]
                depth = min(self._text_count, depth * 2)
            return []
        rows = self.connection.execute(sql, (expression,))
        matches = []
        for job_id, content_hash, version, rank in rows:
            if eligible.get(job_id) == (content_hash, version):
                matches.append((job_id, -float(rank)))
                if len(matches) >= limit:
                    break
        return matches

    def keyword_coverage(self, jobs: list[JobDocument]) -> int:
        covered = 0
        for offset in range(0, len(jobs), 500):
            part = jobs[offset:offset + 500]
            placeholders = ",".join("?" for _ in part)
            hashes = {row[0]: row[1:] for row in self.connection.execute(
                f"SELECT rowid, content_hash, preprocess_version FROM job_texts WHERE rowid IN ({placeholders})",
                [job.job_id for job in part],
            )}
            covered += sum(hashes.get(job.job_id) == (job.content_hash, job.preprocess_version)
                           for job in part)
        return covered

    def prune_jobs(self, removed_ids: list[int]) -> int:
        """Explicitly remove IDs confirmed absent from a compatible full source export."""
        if not removed_ids:
            return 0
        with self.connection:
            for offset in range(0, len(removed_ids), 500):
                part = removed_ids[offset:offset + 500]
                placeholders = ",".join("?" for _ in part)
                self.connection.execute(f"DELETE FROM job_texts WHERE rowid IN ({placeholders})", part)
                self.connection.execute(f"DELETE FROM job_embeddings WHERE job_id IN ({placeholders})", part)
        self._text_count = None
        return len(removed_ids)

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
