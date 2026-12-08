"""Focused leakage and weak-label preparation checks."""

import unittest

from retrieval.preprocess import prepare_job
from retrieval.train_encoder import validated_rows
from retrieval.training_data import duplicate_groups, query_for, split_groups


def job(job_id, title, description, date='2026-01-01', company='Example'):
    return prepare_job({'id': job_id, 'title': title, 'description': description,
                        'company': company, 'date_posted': date, 'skills': ['Python']})


class TrainingPreparationTests(unittest.TestCase):
    def test_query_uses_task_sentence(self):
        posting = job(4, 'Backend Engineer',
                      'We are looking for candidates to build APIs at our company. '
                      'Develop and maintain Python REST API services for customer transactions.',
                      company='Alpha')
        query = query_for(posting)
        self.assertIn('Develop and maintain Python REST API', query)
        self.assertNotIn('We are looking', query)

    def test_query_skips_qualification_sentence(self):
        posting = job(5, 'Backend Engineer',
                      'Strong knowledge of REST API design and experience with databases. '
                      'Build and maintain Python REST API services for customer transactions.')
        query = query_for(posting)
        self.assertIn('Build and maintain Python REST API', query)
        self.assertNotIn('Strong knowledge', query)

    def test_exact_duplicate_group_cannot_cross_split(self):
        text = 'Build Python services and maintain reliable API systems. ' * 8
        jobs = [job(1, 'Backend Engineer', text, '2026-01-01'),
                job(2, 'Backend Engineer', text, '2026-12-01'),
                job(3, 'Data Analyst', 'Analyze reports and build dashboards. ' * 8)]
        groups, stats = duplicate_groups(jobs)
        self.assertEqual(groups[1], groups[2])
        self.assertGreaterEqual(stats['extra_records'], 1)
        self.assertGreaterEqual(stats['groups_spanning_30_days'], 1)
        parts, _ = split_groups(jobs, groups, {1})
        self.assertEqual(parts[groups[2]], 'protected')

    def test_shared_careers_url_does_not_merge_different_roles(self):
        base = {'company': 'Example', 'posting_url': 'https://example.com/careers',
                'date_posted': '2026-01-01', 'skills': ['Python']}
        left = prepare_job({**base, 'id': 10, 'title': 'Backend Engineer',
                            'description': 'Build Python API services and databases. ' * 8})
        right = prepare_job({**base, 'id': 11, 'title': 'Data Analyst',
                             'description': 'Analyze reporting dashboards and metrics. ' * 8})
        groups, _ = duplicate_groups([left, right])
        self.assertNotEqual(groups[10], groups[11])

    def test_approved_only_and_protected_job_rejected(self):
        jobs = {i: job(i, title, ('Build Python services. ' if i == 1 else 'Analyze dashboards. ') * 12)
                for i, title in ((1, 'Backend Engineer'), (2, 'Data Analyst'))}
        dataset = {'schema': 'weak-triplets-v1', 'snapshot_sha256': 'abc',
                   'examples': [{'id': 'e1', 'split': 'train', 'query': 'Backend Python services',
                                 'positive_id': 1, 'negative_id': 2,
                                 'positive_group': 1, 'negative_group': 2}]}
        review = {'source': 'human_training_review', 'snapshot_sha256': 'abc',
                  'judgments': {'e1': 'uncertain'}}
        train, validation, summary = validated_rows(dataset, review, jobs, set())
        self.assertEqual((train, validation), ([], []))
        self.assertEqual(summary['reviewed'], 1)
        review['judgments']['e1'] = 'approve'
        train, _, _ = validated_rows(dataset, review, jobs, set())
        self.assertEqual(len(train), 1)
        with self.assertRaisesRegex(ValueError, 'benchmark-protected'):
            validated_rows(dataset, review, jobs, {2})
        with self.assertRaisesRegex(ValueError, 'Stored duplicate group'):
            validated_rows(dataset, review, jobs, set(), groups={1: 99, 2: 2},
                           group_splits={99: 'train', 2: 'train'})
        with self.assertRaisesRegex(ValueError, 'temporal split'):
            validated_rows(dataset, review, jobs, set(), groups={1: 1, 2: 2},
                           group_splits={1: 'train', 2: 'validation'})


if __name__ == '__main__':
    unittest.main()
