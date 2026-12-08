"""Validate reviewed triplets; train BGE only with an explicit --train flag."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from retrieval.model import MODELS, local_model_spec
from retrieval.source import read_snapshot
from retrieval.training_data import duplicate_groups, protection, split_groups


def file_hash(path: Path) -> str:
    digest = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def validated_rows(dataset: dict, review: dict, jobs: dict, protected: set[int],
                   model_key: str = 'bge-small', *, groups: dict | None = None,
                   group_splits: dict | None = None) -> tuple[list[dict], list[dict], dict]:
    if dataset.get('schema') != 'weak-triplets-v1' or review.get('source') != 'human_training_review':
        raise ValueError('Unexpected training dataset or review schema')
    if review.get('snapshot_sha256') != dataset.get('snapshot_sha256'):
        raise ValueError('Review belongs to another snapshot')
    statuses = review.get('judgments', {})
    examples = dataset['examples']
    if len({row['id'] for row in examples}) != len(examples):
        raise ValueError('Duplicate training example IDs')
    if set(statuses) - {row['id'] for row in examples}:
        raise ValueError('Review contains unknown example IDs')
    if any(value not in ('approve', 'reject', 'uncertain') for value in statuses.values()):
        raise ValueError('Invalid review disposition')
    partitions = {}
    for row in examples:
        if (row['positive_id'] in protected or row['negative_id'] in protected or
                row['positive_id'] not in jobs or row['negative_id'] not in jobs):
            raise ValueError('Missing or benchmark-protected training job')
        if row['split'] not in ('train', 'validation') or row['positive_group'] == row['negative_group']:
            raise ValueError('Invalid partition or duplicate group')
        if groups is not None:
            for side in ('positive', 'negative'):
                if groups[row[f'{side}_id']] != row[f'{side}_group']:
                    raise ValueError('Stored duplicate group differs from frozen corpus')
                if group_splits[groups[row[f'{side}_id']]] != row['split']:
                    raise ValueError('Posting crosses temporal split or newly protected group')
        for group_key in ('positive_group', 'negative_group'):
            group = row[group_key]
            if group in partitions and partitions[group] != row['split']:
                raise ValueError('Duplicate group crosses train and validation')
            partitions[group] = row['split']
    selected = [row for row in examples if statuses.get(row['id']) == 'approve']
    spec = MODELS[model_key]
    converted = {split: [{'anchor': spec.query_prefix + row['query'],
                          'positive': spec.passage_prefix + jobs[row['positive_id']].search_text,
                          'negative': spec.passage_prefix + jobs[row['negative_id']].search_text}
                         for row in selected if row['split'] == split]
                 for split in ('train', 'validation')}
    return converted['train'], converted['validation'], {
        'candidate_count': len(examples), 'reviewed': len(statuses),
        'decisions': dict(Counter(statuses.values())),
        'approved_train': len(converted['train']), 'approved_validation': len(converted['validation'])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path('.retrieval-cache/training-preparation.json'))
    parser.add_argument('--review', type=Path, default=Path('.retrieval-cache/training-review.json'))
    parser.add_argument('--snapshot', type=Path, default=Path('.retrieval-cache/jobs-2026-12-07.jsonl'))
    parser.add_argument('--output', type=Path, default=Path('.retrieval-cache/encoder-experiment'))
    parser.add_argument('--seed', type=int, default=17)
    parser.add_argument('--model', choices=tuple(MODELS), default='bge-small')
    parser.add_argument('--epochs', type=int, default=2)
    parser.add_argument('--batch-size', type=int, default=16)
    parser.add_argument('--learning-rate', type=float, default=2e-5)
    parser.add_argument('--margin', type=float, default=.2)
    parser.add_argument('--min-approved', type=int, default=2000)
    parser.add_argument('--train', action='store_true', help='Explicitly start weight updates')
    args = parser.parse_args()
    if not 1 <= args.epochs <= 3 or not 1 <= args.batch_size <= 64 or not 0 < args.learning_rate <= 1e-4:
        parser.error('epochs 1-3, batch-size 1-64, learning-rate (0, 1e-4] required')
    dataset = json.loads(args.dataset.read_text(encoding='utf-8'))
    if dataset.get('snapshot_sha256') != file_hash(args.snapshot):
        raise ValueError('Frozen snapshot bytes differ from dataset manifest')
    review = (json.loads(args.review.read_text(encoding='utf-8')) if args.review.exists() else
              {'source': 'human_training_review', 'snapshot_sha256': dataset['snapshot_sha256'], 'judgments': {}})
    if args.review.exists() and review.get('dataset_sha256') != file_hash(args.dataset):
        raise ValueError('Review belongs to another training dataset')
    jobs = {job.job_id: job for batch in read_snapshot(args.snapshot) for job in batch}
    protected, _, _ = protection(Path.cwd())
    groups = group_splits = None
    if args.train:
        groups, _ = duplicate_groups(list(jobs.values()))
        group_splits, _ = split_groups(list(jobs.values()), groups, protected)
    train, validation, summary = validated_rows(dataset, review, jobs, protected, args.model,
                                                groups=groups, group_splits=group_splits)
    plan = {'dataset_sha256': file_hash(args.dataset), 'snapshot_sha256': dataset['snapshot_sha256'],
            'model_id': MODELS[args.model].model_id,
            'mining_model_id': MODELS['bge-small'].model_id,
            'preprocess_version': dataset['manifest']['preprocess_version'],
            'loss': 'TripletLoss cosine distance', 'seed': args.seed, 'epochs': args.epochs,
            'batch_size': args.batch_size, 'learning_rate': args.learning_rate,
            'margin': args.margin, 'group_leakage_rechecked': bool(args.train), **summary}
    print(json.dumps(plan, indent=2))
    if not args.train:
        return
    if len(train) < args.min_approved or not validation:
        raise ValueError(f'Need at least {args.min_approved} approved train triplets and one approved validation triplet')
    if args.output.exists() and any(args.output.iterdir()):
        raise FileExistsError('Training output directory must be new and empty')

    from datasets import Dataset
    from sentence_transformers import (SentenceTransformer, SentenceTransformerTrainer,
                                       SentenceTransformerTrainingArguments, losses)
    from sentence_transformers.losses import TripletDistanceMetric
    import accelerate
    import torch
    import transformers

    spec = MODELS[args.model]
    model = SentenceTransformer(spec.name, revision=spec.revision, trust_remote_code=False,
                                local_files_only=True)
    model.max_seq_length = 512
    args.output.mkdir(parents=True, exist_ok=True)
    plan.update({'started_utc': datetime.now(timezone.utc).isoformat(),
                 'torch_version': torch.__version__, 'sentence_transformers_version': __import__('sentence_transformers').__version__,
                 'transformers_version': transformers.__version__, 'datasets_version': __import__('datasets').__version__,
                 'accelerate_version': accelerate.__version__,
                 'device': 'cuda' if torch.cuda.is_available() else 'cpu'})
    (args.output / 'experiment.json').write_text(json.dumps(plan, indent=2) + '\n', encoding='utf-8')
    trainer = SentenceTransformerTrainer(
        model=model,
        args=SentenceTransformerTrainingArguments(
            output_dir=str(args.output / 'checkpoints'), seed=args.seed, data_seed=args.seed,
            full_determinism=True, num_train_epochs=args.epochs,
            per_device_train_batch_size=args.batch_size, per_device_eval_batch_size=args.batch_size,
            learning_rate=args.learning_rate, eval_strategy='epoch', save_strategy='epoch',
            save_total_limit=2, logging_strategy='steps', logging_steps=10,
            report_to='none', push_to_hub=False),
        train_dataset=Dataset.from_list(train), eval_dataset=Dataset.from_list(validation),
        loss=losses.TripletLoss(model, distance_metric=TripletDistanceMetric.COSINE,
                                triplet_margin=args.margin))
    trainer.train()
    model.save(str(args.output / 'final'))
    plan['trained_model_id'] = local_model_spec(args.output / 'final').model_id
    plan['finished_utc'] = datetime.now(timezone.utc).isoformat()
    plan['training_log'] = trainer.state.log_history
    (args.output / 'experiment.json').write_text(json.dumps(plan, indent=2, default=str) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
