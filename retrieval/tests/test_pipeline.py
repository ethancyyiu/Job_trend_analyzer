"""Focused checks for source preservation, cache invalidation, and filtering."""

from __future__ import annotations

from dataclasses import replace
import unittest

import numpy as np

from retrieval.index import embed_missing, filter_jobs
from retrieval.preprocess import prepare_job
from retrieval.refresh_plan import plan_refresh
from retrieval.store import SQLiteEmbeddingStore


class FakeEmbedder:
    class spec:
        model_id = "test-model@revision"

    def __init__(self):
        self.calls = 0

    def encode(self, texts, *, batch_size=16):
        self.calls += len(texts)
        return np.tile(np.array([[1.0, 0.0]], dtype=np.float32), (len(texts), 1))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.source = {
            "id": 7, "title": "Data Analyst", "company": "ExampleCo",
            "location": "Toronto, Canada", "job_category": "data analyst",
            "description": "Create SQL dashboards. Equal opportunity employer. Build Power BI reports.",
            "skills": ["SQL", "Power BI"], "posting_url": "https://example.test/job/7",
        }

    def test_preparation_preserves_original_and_excludes_legal_sentence(self):
        job = prepare_job(self.source)
        self.assertEqual(job.raw_description, self.source["description"])
        self.assertEqual(job.posting_url, self.source["posting_url"])
        self.assertIn("Create SQL dashboards", job.search_text)
        self.assertIn("Build Power BI reports", job.search_text)
        self.assertNotIn("Equal opportunity", job.search_text)
        self.assertIn("powerbi", job.normalized_skills)
        changed_metadata = prepare_job({**self.source, "company": "DifferentCo"})
        self.assertNotEqual(job.source_hash, changed_metadata.source_hash)
        self.assertEqual(job.content_hash, changed_metadata.content_hash)

    def test_changed_text_reembeds_and_unchanged_text_skips(self):
        job = prepare_job(self.source)
        embedder = FakeEmbedder()
        store = SQLiteEmbeddingStore(":memory:")
        try:
            self.assertEqual(embed_missing([job], store, embedder)["embedded"], 1)
            self.assertEqual(embed_missing([job], store, embedder)["embedded"], 0)
            updated = replace(job, content_hash="changed", search_text="Changed text")
            self.assertEqual(embed_missing([updated], store, embedder)["embedded"], 1)
            self.assertEqual(embedder.calls, 2)
            available, vectors = store.vectors_for([updated], embedder.spec.model_id)
            self.assertEqual(len(available), 1)
            self.assertEqual(vectors.shape, (1, 2))
        finally:
            store.close()

    def test_metadata_filter_uses_normalized_skill_alias(self):
        job = prepare_job(self.source)
        self.assertEqual(filter_jobs([job], category="DATA ANALYST", location="Toronto",
                                     skills=("powerbi",)), [job])
        self.assertEqual(filter_jobs([job], skills=("python",)), [])

    def test_keyword_top_k_preserves_ranking_with_stale_and_filtered_rows(self):
        rows = [prepare_job({**self.source, "id": index, "title": f"Python analyst {index}",
                             "description": "Python SQL dashboards " * index})
                for index in range(1, 6)]
        store = SQLiteEmbeddingStore(":memory:")
        try:
            store.upsert_texts(rows)
            eligible = {job.job_id: (job.content_hash, job.preprocess_version) for job in rows}
            expression = '"python"'
            ranked = store.connection.execute("""
                SELECT rowid, content_hash, preprocess_version, bm25(job_texts, 0, 0, 3, 1) AS rank
                FROM job_texts WHERE job_texts MATCH ? ORDER BY rank, rowid
            """, (expression,)).fetchall()
            for stale, subset in ((False, False), (True, False), (False, True)):
                selected = dict(eligible)
                if stale:
                    selected[ranked[0][0]] = ("stale", rows[0].preprocess_version)
                if subset:
                    selected.pop(ranked[0][0])
                expected = [(job_id, -float(rank)) for job_id, digest, version, rank in ranked
                            if selected.get(job_id) == (digest, version)][:3]
                self.assertEqual(store.keyword_ranks("Python", selected, 3), expected)
        finally:
            store.close()

    def test_refresh_plan_and_explicit_removal(self):
        first = prepare_job(self.source)
        changed = prepare_job({**self.source, "id": 8, "description": "New Python duties"})
        report = plan_refresh([first, changed], {7: first.content_hash, 8: "old", 9: "gone"},
                              previous={7: (first.content_hash, "old metadata")})
        self.assertEqual((report["new_embeddings"], report["changed_embeddings"]), (0, 1))
        self.assertEqual(report["metadata_only_changes"], 1)
        self.assertEqual(report["missing_from_snapshot_ids"], [9])
        store = SQLiteEmbeddingStore(":memory:")
        try:
            store.upsert_texts([first, changed])
            self.assertEqual(store.prune_jobs([8]), 1)
            self.assertEqual(store.keyword_coverage([first, changed]), 1)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
