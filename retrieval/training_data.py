"""Read-only corpus audit and weak triplet preparation for future encoder training."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import re
from urllib.parse import urlsplit
import zlib

import numpy as np

from retrieval.analytics import INTERNSHIP, QueryFilters, select_jobs
from retrieval.model import LocalEmbedder, MODELS
from retrieval.source import read_snapshot
from retrieval.store import SQLiteEmbeddingStore


SNAPSHOT = Path('.retrieval-cache/jobs-2026-12-07.jsonl')
CACHE = Path('.retrieval-cache/full-corpus.sqlite3')
WORDS = re.compile(r'[a-z0-9+#.]+')
TASK = re.compile(r'\b(?:build|develop|design|implement|maintain|deploy|analy[sz]e|'
                  r'create|optimi[sz]e|train|test|automate|integrate|manage|deliver)\b', re.I)
INTRO = re.compile(r'\b(?:about us|about the company|who we are|who you.ll work with|'
                   r'we are looking|our company|equal opportunity|benefits|apply now)\b', re.I)
QUALIFICATION = re.compile(r'^[\W_]*(?:strong knowledge|proven experience|familiarity with|'
                           r'experience (?:with|in)|we are seeking|we.re transforming|'
                           r'you.ll play|you will have a unique opportunity)', re.I)
ROLE_WORDS = {
    'backend': re.compile(r'\bback[ -]?end\b', re.I),
    'frontend': re.compile(r'\bfront[ -]?end\b', re.I),
    'data_engineer': re.compile(r'\bdata engineer|\betl engineer', re.I),
    'data_analyst': re.compile(r'\bdata analyst|\bbusiness intelligence analyst', re.I),
    'data_scientist': re.compile(r'\bdata scien(?:tist|ce)\b', re.I),
    'security': re.compile(r'\b(?:cyber)?security\b', re.I),
    'machine_learning': re.compile(r'\bmachine learning|\bml engineer\b', re.I),
}
CONTRAST = {
    'backend': {'frontend', 'data_analyst', 'data_scientist'},
    'frontend': {'backend', 'data_engineer', 'data_analyst'},
    'data_engineer': {'frontend', 'data_analyst', 'data_scientist'},
    'data_analyst': {'backend', 'frontend', 'data_engineer', 'machine_learning'},
    'data_scientist': {'backend', 'data_engineer', 'security'},
    'security': {'frontend', 'data_analyst', 'data_scientist'},
    'machine_learning': {'data_analyst', 'frontend'},
}
ROLE_DUTY = {
    'backend': re.compile(r'api|service|server|microservice|database|back[ -]?end', re.I),
    'frontend': re.compile(r'\bui\b|interface|web app|react|angular|vue|front[ -]?end', re.I),
    'data_engineer': re.compile(r'pipeline|\betl\b|warehouse|ingest|transform|data platform|orchestrat|stream', re.I),
    'data_analyst': re.compile(r'report|dashboard|analy|visuali[sz]|insight|metric|business intelligence', re.I),
    'data_scientist': re.compile(r'model|predict|experiment|statistic|machine learning|forecast', re.I),
    'security': re.compile(r'threat|vulnerab|security|incident|compliance', re.I),
    'machine_learning': re.compile(r'model|inference|training|deep learning|computer vision|\bnlp\b', re.I),
}


def norm(value: str | None) -> str:
    return ' '.join(WORDS.findall((value or '').casefold()))


def role(job) -> str | None:
    matches = [name for name, pattern in ROLE_WORDS.items() if pattern.search(job.title)]
    return matches[0] if len(matches) == 1 else None


def shingles(text: str) -> set[int]:
    tokens = WORDS.findall(text.casefold()[:5000])
    return {zlib.crc32(' '.join(tokens[i:i + 5]).encode('utf-8'))
            for i in range(max(0, len(tokens) - 4))}


def duplicate_groups(jobs) -> tuple[dict[int, int], dict]:
    """Conservative blocking: exact text globally; URL/near text within company and title."""
    parent = {j.job_id: j.job_id for j in jobs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[max(a, b)] = min(a, b)

    exact, urls, signatures = {}, {}, defaultdict(list)
    texts = {}
    counts = Counter()
    for job in jobs:
        desc = norm(job.raw_description)
        if len(desc) >= 100:
            digest = sha256(desc.encode('utf-8')).hexdigest()
            if digest in exact:
                union(job.job_id, exact[digest]); counts['exact_description_links'] += 1
            else:
                exact[digest] = job.job_id
        url = urlsplit(job.posting_url or '')
        if url.hostname and url.path:
            key = (url.hostname.casefold(), url.path.rstrip('/').casefold(),
                   norm(job.company), norm(job.title))
            if key in urls:
                union(job.job_id, urls[key]); counts['same_url_links'] += 1
            else:
                urls[key] = job.job_id
        block = (norm(job.company), norm(job.title))
        if len(desc) < 200 or not all(block):
            continue
        sig = shingles(job.raw_description)
        if len(sig) < 20:
            continue
        texts[job.job_id] = sig
        for value in sorted(sig)[:6]:
            signatures[(block, value)].append(job.job_id)
    pairs = set()
    for ids in signatures.values():
        if len(ids) > 80:  # common boilerplate signature: leave unresolved, do not merge blindly
            counts['oversized_signature_buckets'] += 1
            continue
        for i, left in enumerate(ids):
            for right in ids[i + 1:]:
                pairs.add((min(left, right), max(left, right)))
    for left, right in sorted(pairs):
        a, b = texts[left], texts[right]
        if len(a & b) / len(a | b) >= .85:
            union(left, right); counts['near_description_links'] += 1
    groups = {job_id: find(job_id) for job_id in parent}
    sizes = Counter(groups.values())
    dates = defaultdict(list)
    for job in jobs:
        if job.date_posted:
            dates[groups[job.job_id]].append(job.date_posted)
    spans = [(date.fromisoformat(max(values)) - date.fromisoformat(min(values))).days
             for values in dates.values() if len(values) > 1]
    return groups, {**counts, 'candidate_pairs_checked': len(pairs),
                    'duplicate_groups': sum(n > 1 for n in sizes.values()),
                    'extra_records': sum(n - 1 for n in sizes.values()),
                    'largest_group': max(sizes.values()),
                    'groups_spanning_7_days': sum(n >= 7 for n in spans),
                    'groups_spanning_30_days': sum(n >= 30 for n in spans)}


def protection(root: Path) -> tuple[set[int], set[str], dict]:
    """Fail closed when an expected benchmark artifact is unavailable."""
    query_files = [root / 'retrieval' / name for name in
                   ('eval_queries.json', 'eval_queries_v2.json',
                    'eval_queries_v3_development.json', 'eval_queries_v3_validation.json',
                    'eval_queries_v3_held-out.json', 'rag_eval_cases.json')]
    reports = [root / '.retrieval-cache' / name for name in
               ('review.json', 'hybrid-review-v1.json', 'hybrid-review-v2.json',
                'reranker-review-v2.json', 'reranker-smoke-v2.json',
                'v3-development-smoke.json', 'rag-evaluation-mock.json')]
    missing = [str(p) for p in query_files + reports if not p.is_file()]
    if missing:
        raise FileNotFoundError(f'Missing benchmark protection files: {missing}')
    job_ids, queries = set(), set()
    for path in query_files:
        data = json.loads(path.read_text(encoding='utf-8'))
        for entry in data.get('queries', data.get('cases', [])):
            queries.add(norm(entry.get('text') or entry.get('question')))
            job_ids.update(int(i) for i in entry.get('judgments', {}))
            job_ids.update(int(i) for i in entry.get('expected_job_ids', []))
    for path in reports:
        with path.open('rb') as stream:
            prefix = stream.read(2)
        data = json.loads(path.read_text(encoding='utf-16' if prefix in (b'\xff\xfe', b'\xfe\xff') else 'utf-8'))
        for row in data.get('results', []):
            for key, value in row.items():
                if key.endswith('_ids') and isinstance(value, list):
                    job_ids.update(int(i) for i in value if isinstance(i, int))
            job_ids.update(int(item['id']) for item in row.get('review_pool', []))
        for row in data.get('cases', []):
            job_ids.update(int(value[1:]) for value in row.get('citations', [])
                           if isinstance(value, str) and re.fullmatch(r'J\d+', value))
    # Human judgment files remain read-only and their IDs are additionally excluded.
    for path in (root / '.retrieval-cache').glob('*human*judgment*.json'):
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('source') == 'human':
            for values in data.get('judgments', {}).values():
                job_ids.update(int(i) for i in values)
    return job_ids, queries, {'query_files': [p.name for p in query_files],
                              'review_files': [p.name for p in reports],
                              'protected_job_ids': len(job_ids), 'protected_query_texts': len(queries)}


def split_groups(jobs, groups, protected_ids) -> tuple[dict[int, str], dict]:
    members = defaultdict(list)
    for job in jobs:
        members[groups[job.job_id]].append(job)
    eligible_dates = sorted(min(j.date_posted for j in rows if j.date_posted)
                            for rows in members.values()
                            if any(j.date_posted for j in rows))
    first, second = (eligible_dates[int(len(eligible_dates) * fraction)] for fraction in (.70, .85))
    blocked_groups = {groups[job_id] for job_id in protected_ids if job_id in groups}
    result = {}
    tally = Counter()
    for group, rows in members.items():
        dates = [j.date_posted for j in rows if j.date_posted]
        if group in blocked_groups:
            label = 'protected'
        elif len(dates) != len(rows):
            label = 'undated'
        elif min(dates) <= first < max(dates) or min(dates) <= second < max(dates):
            label = 'boundary_overlap'
        elif max(dates) <= first:
            label = 'train'
        elif min(dates) > second:
            label = 'test'
        else:
            label = 'validation'
        result[group] = label
        tally[label] += len(rows)
    return result, {'cutoffs': {'train_end': first, 'validation_end': second},
                    'postings_by_partition': dict(tally)}


def audit(jobs, duplicate_stats, group_split) -> dict:
    desc = [len(j.raw_description.strip()) for j in jobs]
    categories = Counter(j.category or 'unknown' for j in jobs)
    roles = Counter(role(j) or 'unclassified_or_ambiguous' for j in jobs)
    cohort = select_jobs(jobs, QueryFilters(role='backend', internship_only=True))
    broad = [j for j in jobs if INTERNSHIP.search(j.title) and
             (j.category == 'software engineer' or role(j) == 'backend')]
    excluded_with_backend_text = [j for j in broad if j not in cohort and
                                  any(term in j.raw_description.casefold()
                                      for term in ('backend', 'back-end', 'rest api'))]
    return {'records': len(jobs), 'category_counts': dict(categories),
            'explicit_title_role_counts': dict(roles), 'duplicates': duplicate_stats,
            'description': {'empty': sum(n == 0 for n in desc),
                            'under_200_chars': sum(n < 200 for n in desc),
                            'median_chars': int(np.median(desc)), 'p10_chars': int(np.percentile(desc, 10)),
                            'p90_chars': int(np.percentile(desc, 90)),
                            'repeated_search_text_hashes': len(jobs) - len({j.content_hash for j in jobs})},
            'field_coverage': {'skills': sum(bool(j.normalized_skills) for j in jobs),
                               'responsibilities': sum(bool(j.responsibilities) for j in jobs),
                               'requirements': sum(bool(j.requirements) for j in jobs),
                               'posting_date': sum(bool(j.date_posted) for j in jobs),
                               'source_url': sum(bool(j.posting_url) for j in jobs)},
            'backend_python_cohort': {
                'strict_backend_title_internships': len(cohort),
                'strict_python_array_matches': sum('python' in j.normalized_skills for j in cohort),
                'broad_software_category_internships': len(broad),
                'broad_python_array_matches': sum('python' in j.normalized_skills for j in broad),
                'excluded_with_backend_or_rest_description_mention': len(excluded_with_backend_text),
                'excluded_mention_with_python_array': sum('python' in j.normalized_skills
                                                          for j in excluded_with_backend_text),
                'excluded_broad_title_examples': [{'id': j.job_id, 'title': j.title}
                                                  for j in broad if j not in cohort][:8],
                'interpretation': 'Description mentions only flag candidates for review. Broad software-category internships include many non-backend roles; neither count is a corrected backend denominator.'},
            'partition': group_split}


def task_for(job) -> str | None:
    label = role(job)
    if not label:
        return None
    duties = []
    for source in (job.responsibilities, job.raw_description):
        if not source:
            continue
        sentences = re.split(r'(?<=[.!?])\s+|[\r\n]+|[;•]\s*', source)
        duties = [re.sub(r'\s+', ' ', s).strip(' -:') for s in sentences]
        duties = [s for s in duties if 40 <= len(s) <= 240 and TASK.search(s) and
                  ROLE_DUTY[label].search(s) and not INTRO.search(s)
                  and not QUALIFICATION.search(s)]
        if duties:
            break
    if not duties:
        return None
    skills = [s.casefold() for s in job.skills if len(s) > 2]
    return max(duties, key=lambda s: (sum(skill in s.casefold() for skill in skills),
                                     -abs(len(s) - 120)))


def query_for(job) -> str | None:
    skills = list(dict.fromkeys(s.strip() for s in job.skills if len(s.strip()) > 2))[:2]
    duty = task_for(job)
    if not skills or not duty:
        return None
    return f"{job.title} using {', '.join(skills)}; work includes {duty}"


def generate(jobs, groups, partitions, protected_queries, store, *, limit: int, seed: int,
             max_negative_reuse: int = 2) -> tuple[list[dict], dict]:
    rng = random.Random(seed)
    tasks = {j.job_id: task_for(j) for j in jobs}
    eligible = [j for j in jobs if partitions[groups[j.job_id]] in ('train', 'validation')
                and len(j.raw_description) >= 200 and role(j) and tasks[j.job_id] and query_for(j)]
    pools = {split: defaultdict(list) for split in ('train', 'validation')}
    for job in eligible:
        pools[partitions[groups[job.job_id]]][role(job)].append(job)
    for roles in pools.values():
        for rows in roles.values():
            rng.shuffle(rows)
    ordered = []
    targets = {'train': round(limit * .85), 'validation': limit - round(limit * .85)}
    for split in ('train', 'validation'):
        roles = sorted(pools[split])
        while any(pools[split][name] for name in roles):
            for name in roles:
                if pools[split][name]:
                    ordered.append(pools[split][name].pop())
    available, matrix = store.vectors_for(jobs, MODELS['bge-small'].model_id)
    if len(available) != len(jobs):
        raise ValueError(f'BGE cache coverage {len(available)}/{len(jobs)}; refusing partial mining')
    # The cache already contains all corpus vectors. Only a bounded number of query vectors are computed.
    model = LocalEmbedder(MODELS['bge-small'])
    output, counters, accepted, negative_uses = [], Counter(), Counter(), Counter()
    by_id = {j.job_id: i for i, j in enumerate(available)}
    for positive in ordered:
        if len(output) >= limit:
            break
        split = partitions[groups[positive.job_id]]
        if accepted[split] >= targets[split]:
            continue
        query = query_for(positive)
        if norm(query) in protected_queries:
            counters['protected_query_collision'] += 1; continue
        anchor_role = role(positive)
        vector = model.encode([query], query=True)[0]
        scores = matrix @ vector
        order = np.argpartition(-scores, min(149, len(scores) - 1))[:150]
        order = sorted(order, key=lambda i: (-float(scores[i]), available[i].job_id))
        negative = None
        for i in order:
            candidate = available[i]
            if (candidate.job_id == positive.job_id or
                    groups[candidate.job_id] == groups[positive.job_id] or
                    partitions[groups[candidate.job_id]] != split or
                    role(candidate) not in CONTRAST[anchor_role] or
                    len(candidate.raw_description) < 200 or not tasks[candidate.job_id] or
                    norm(tasks[candidate.job_id]) == norm(tasks[positive.job_id]) or
                    negative_uses[candidate.job_id] >= max_negative_reuse):
                continue
            negative = candidate
            break
        if not negative:
            counters['no_safe_contrast_in_top_150'] += 1; continue
        output.append({'id': f'weak-{seed}-{len(output)+1:05d}', 'split': split,
                       'query': query, 'positive_id': positive.job_id, 'negative_id': negative.job_id,
                       'positive_group': groups[positive.job_id], 'negative_group': groups[negative.job_id],
                       'positive_role': anchor_role, 'negative_role': role(negative),
                       'positive_task': tasks[positive.job_id],
                       'negative_task': tasks[negative.job_id],
                       'bge_negative_cosine': round(float(scores[by_id[negative.job_id]]), 5),
                       'positive_basis': 'Synthetic query from title, extracted skills, and source duties; weak label only.',
                       'negative_basis': 'High-ranked BGE candidate with a contrasting title role and role-specific task sentence; relevance unresolved.',
                       'review_status': 'pending'})
        accepted[split] += 1
        negative_uses[negative.job_id] += 1
    return output, {**counters, 'eligible_postings': len(eligible),
                    'generated': len(output), 'train': sum(x['split'] == 'train' for x in output),
                    'validation': sum(x['split'] == 'validation' for x in output)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, default=SNAPSHOT)
    parser.add_argument('--cache', type=Path, default=CACHE)
    parser.add_argument('--output', type=Path, default=Path('.retrieval-cache/training-preparation.json'))
    parser.add_argument('--examples', type=int, default=0, help='0 audits only; 2000-5000 is a future target')
    parser.add_argument('--seed', type=int, default=17)
    parser.add_argument('--max-negative-reuse', type=int, default=2)
    args = parser.parse_args()
    if not 0 <= args.examples <= 5000 or args.max_negative_reuse < 1:
        parser.error('--examples must be 0-5000 and --max-negative-reuse positive')
    manifest = json.loads(args.snapshot.with_suffix(args.snapshot.suffix + '.manifest.json').read_text(encoding='utf-8'))
    snapshot_hash = sha256()
    with args.snapshot.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            snapshot_hash.update(block)
    jobs = [j for batch in read_snapshot(args.snapshot) for j in batch]
    if len(jobs) != manifest['records']:
        raise ValueError('Snapshot count differs from manifest')
    groups, dup = duplicate_groups(jobs)
    ids, queries, protected = protection(Path.cwd())
    partitions, split = split_groups(jobs, groups, ids)
    examples, generation = [], {}
    if args.examples:
        store = SQLiteEmbeddingStore(args.cache)
        try:
            examples, generation = generate(jobs, groups, partitions, queries, store,
                                            limit=args.examples, seed=args.seed,
                                            max_negative_reuse=args.max_negative_reuse)
        finally:
            store.close()
    result = {'schema': 'weak-triplets-v1', 'created_utc': datetime.now(timezone.utc).isoformat(),
              'snapshot': args.snapshot.name, 'snapshot_sha256': snapshot_hash.hexdigest(),
              'manifest': manifest, 'seed': args.seed,
              'max_negative_reuse': args.max_negative_reuse,
              'grouping': {'near_duplicate_threshold': .85, 'method': 'exact normalized description globally; canonical URL and five-word shingle Jaccard within exact company/title blocks using six-minimum-hash candidate blocking'},
              'protection': protected, 'audit': audit(jobs, dup, split),
              'generation': generation, 'examples': examples}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(args.output), 'audit': result['audit'],
                      'protection': protected, 'generation': generation}, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
