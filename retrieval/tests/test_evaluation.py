"""Focused checks for pooled metrics, benchmark isolation, and reranking."""

from __future__ import annotations

from pathlib import Path
import unittest

from retrieval.annotate import save_labels
from retrieval.evaluate import metric
from retrieval.index import SearchHit
from retrieval.prepare_benchmark import build
from retrieval.preprocess import prepare_job
from retrieval.rerank import LocalReranker


class EvaluationTests(unittest.TestCase):
    def test_pooled_metrics_require_grades_and_use_known_relevant_denominator(self):
        grades = {1: 3, 2: 0, 3: 2, 4: 1}
        scores = metric([1, 2, 3], grades, k=3)
        self.assertEqual(scores["precision_at_3"], 0.667)
        self.assertEqual(scores["recall_at_3_known_pool"], 1.0)
        self.assertEqual(scores["mrr_at_3"], 1.0)
        self.assertGreater(scores["ndcg_at_3"], 0)
        with self.assertRaises(ValueError):
            metric([1, 5], grades, k=2)
        self.assertIsNone(metric([2], {2: 0}, k=1)["recall_at_1_known_pool"])

    def test_human_label_save_replaces_file_and_preserves_previous_scores(self):
        path = Path(".retrieval-cache/test-human-labels.json")
        try:
            labels = {"source": "human", "snapshot_max_id": 231941,
                      "judgments": {"query": {"1": 2}}}
            save_labels(path, labels)
            labels["judgments"]["query"]["2"] = 0
            save_labels(path, labels)
            self.assertIn('"1": 2', path.read_text(encoding="utf-8"))
            self.assertIn('"2": 0', path.read_text(encoding="utf-8"))
        finally:
            path.unlink(missing_ok=True)

    def test_grouped_benchmark_is_disjoint_and_unlabeled(self):
        development, validation, held_out = build()
        self.assertEqual((len(development["queries"]), len(validation["queries"]),
                          len(held_out["queries"])), (130, 30, 40))
        groups = [{row["group_id"] for row in fixture["queries"]}
                  for fixture in (development, validation, held_out)]
        self.assertFalse(groups[0] & groups[1])
        self.assertFalse(groups[0] & groups[2])
        self.assertFalse(groups[1] & groups[2])
        rows = development["queries"] + validation["queries"] + held_out["queries"]
        self.assertEqual(len({row["id"] for row in rows}), 200)
        self.assertEqual(len({row["text"] for row in rows}), 200)
        self.assertTrue(all("judgments" not in row for fixture in (development, validation, held_out)
                            for row in fixture["queries"]))

    def test_reranker_uses_bounded_candidates_and_scores(self):
        class FakeModel:
            def predict(self, pairs, **kwargs):
                self_pairs.extend(pairs)
                return [0.1, 0.9]

        self_pairs = []
        reranker = LocalReranker(candidate_count=2)
        reranker._model = FakeModel()
        hits = [SearchHit(prepare_job({"id": index, "title": f"Job {index}",
                                       "description": f"Description {index}"}), 1.0)
                for index in (1, 2, 3)]
        ranked, timing = reranker.rerank("search", hits)
        self.assertEqual([hit.job.job_id for hit in ranked], [2, 1])
        self.assertEqual(len(self_pairs), 2)
        self.assertGreaterEqual(timing.inference_ms, 0)


if __name__ == "__main__":
    unittest.main()
