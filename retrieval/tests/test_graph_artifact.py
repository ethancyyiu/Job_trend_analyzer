"""Graph links use original-space cosine and do not force weak connections."""

import unittest

import numpy as np

from retrieval.graph_artifact import build_graph
from retrieval.graph_projection import neighborhood_recall
from retrieval.preprocess import prepare_job


class FakeView:
    model_id = "fake@one"

    def __init__(self, vectors):
        self.vectors = vectors

    def vectors_for(self, jobs):
        return np.asarray([self.vectors[j.job_id] for j in jobs], dtype=np.float32)


class FakeProjection:
    def transform(self, vectors):
        return np.column_stack((vectors, np.zeros(len(vectors))))


class GraphTests(unittest.TestCase):
    def test_cosine_links_no_forced_bridges_and_fixed_coordinates(self):
        jobs = [prepare_job({"id": i, "title": f"Role {i}", "company": "Alpha",
                             "location": "Toronto", "date_posted": "2026-01-01",
                             "description": "Build useful software."}) for i in range(1, 5)]
        view = FakeView({1: [1, 0], 2: [.98, .2], 3: [0, 1], 4: [.2, .98]})
        payload = build_graph(jobs, view, limit=4, min_cosine=.9, max_neighbours=2)
        self.assertEqual(len(payload["links"]), 2)
        self.assertEqual({frozenset((link["source"], link["target"])) for link in payload["links"]},
                         {frozenset((1, 2)), frozenset((3, 4))})
        self.assertTrue(all(link["bridge"] is False and link["score"] >= .9 for link in payload["links"]))
        projection = {"model_id": "fake@one", "projection_id": "test-projection",
                      "reducer": FakeProjection(), "center": [0, 0, 0], "scale": 1}
        projected = build_graph(jobs, view, limit=4, min_cosine=.9, projection=projection)
        self.assertEqual(projected["layout"], "umap-3d")
        self.assertTrue(all(all(axis in node for axis in ("x", "y", "z"))
                            for node in projected["nodes"]))
        with self.assertRaisesRegex(ValueError, "another embedding model"):
            build_graph(jobs, view, limit=4, projection={**projection, "model_id": "fake@two"})

    def test_bounded_neighborhood_metric(self):
        original = np.eye(4, dtype=np.float32)
        reduced = original[:, :3]
        self.assertTrue(0 <= neighborhood_recall(original, reduced, k=1) <= 1)


if __name__ == "__main__":
    unittest.main()
