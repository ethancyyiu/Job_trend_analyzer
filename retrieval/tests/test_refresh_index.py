"""Small snapshot checks for staged incremental refresh and safe publication."""

from dataclasses import asdict
from contextlib import contextmanager
import json
from pathlib import Path
import unittest
from uuid import uuid4

import numpy as np

from retrieval.preprocess import prepare_job
from retrieval.refresh_index import refresh_snapshot
from retrieval.store import SQLiteEmbeddingStore


class FakeEmbedder:
    def __init__(self, model_id="fake@one", fail=False):
        self.spec = type("Spec", (), {"model_id": model_id})()
        self.calls = 0
        self.fail = fail

    def encode(self, texts, *, batch_size=16):
        if self.fail:
            raise RuntimeError("simulated encoding failure")
        self.calls += len(texts)
        return np.array([[1.0, float(len(text) % 7)] for text in texts], dtype=np.float32)


def write_snapshot(path: Path, rows):
    jobs = [prepare_job(row) for row in rows]
    path.write_text("".join(json.dumps(asdict(job)) + "\n" for job in jobs), encoding="utf-8")
    path.with_suffix(path.suffix + ".manifest.json").write_text(json.dumps({
        "record_version": jobs[0].record_version, "preprocess_version": jobs[0].preprocess_version,
        "max_id": max(job.job_id for job in jobs), "canada_only": False, "limit": None,
        "records": len(jobs)}), encoding="utf-8")


@contextmanager
def test_folder():
    root = Path(".retrieval-cache") / f"test-refresh-{uuid4().hex}"
    root.mkdir()
    try:
        yield root
    finally:
        for file in root.iterdir():
            file.unlink()
        root.rmdir()


class RefreshTests(unittest.TestCase):
    def test_incremental_change_removal_and_new_model(self):
        with test_folder() as root:
            first, second = root / "first.jsonl", root / "second.jsonl"
            base = {"title": "Backend Engineer", "company": "Alpha", "description": "Build Python APIs."}
            write_snapshot(first, [{**base, "id": 1}, {**base, "id": 2}, {**base, "id": 4}])
            write_snapshot(second, [{**base, "id": 1, "company": "Beta"},
                                    {**base, "id": 2, "description": "Build new Python services."},
                                    {**base, "id": 3}])
            pointer = root / "current.json"
            initial = FakeEmbedder()
            a = root / "a.sqlite3"
            refresh_snapshot(first, a, initial, pointer=pointer)
            self.assertEqual(initial.calls, 3)
            later = FakeEmbedder()
            b = root / "b.sqlite3"
            result = refresh_snapshot(second, b, later, active=a, previous_snapshot=first,
                                      prune_removed=True, pointer=pointer)
            self.assertEqual(later.calls, 2)
            self.assertEqual(result["removed_ids_pruned"], 1)
            self.assertEqual(result["semantic_coverage"], 3)
            self.assertEqual(Path(json.loads(pointer.read_text())["cache"]), b.resolve())
            store = SQLiteEmbeddingStore(b)
            try:
                self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM job_embeddings WHERE job_id=4").fetchone()[0], 0)
            finally:
                store.close()
            newer = FakeEmbedder("fake@two")
            c = root / "c.sqlite3"
            refresh_snapshot(second, c, newer, active=b, previous_snapshot=second, pointer=pointer)
            self.assertEqual(newer.calls, 3)
            self.assertTrue(a.exists())

    def test_failure_does_not_switch_pointer(self):
        with test_folder() as root:
            snapshot = root / "jobs.jsonl"
            write_snapshot(snapshot, [{"id": 1, "title": "Analyst", "description": "Build reports."}])
            pointer = root / "current.json"
            first = root / "first.sqlite3"
            refresh_snapshot(snapshot, first, FakeEmbedder(), pointer=pointer)
            before = pointer.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                refresh_snapshot(snapshot, root / "failed.sqlite3", FakeEmbedder("fake@two", fail=True),
                                 active=first, pointer=pointer)
            self.assertEqual(pointer.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
