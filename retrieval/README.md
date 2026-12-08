# Semantic retrieval foundation

For the local question-answering and deterministic analysis prototype, see
[RAG_README.md](RAG_README.md).

This package is an offline development pipeline. It reads `postings` through a
read-only PostgreSQL session, preserves source fields in `JobDocument`, prepares
versioned model text, embeds changed records locally, and searches an ignored
SQLite cache by exact cosine similarity. It does not change the running API or
the production database.

## Reused infrastructure

- The existing `postings` primary key, description, dates, URL, category,
  salary and array fields are the source of truth.
- `api.job_retrieval.normalize_skill` supplies the existing skill aliases.
- The current deterministic resume scorer is the evaluation baseline.
- The server has pgvector 0.8.0 available but the extension is not enabled.
  `sql/001_job_semantic_embeddings.sql` is an additive, unexecuted migration
  for a future approved PostgreSQL backfill. No separate vector service is
  required for this corpus size.

The optional worker dependencies are in `requirements-retrieval.txt`; they are
not included in the Render web service install. The default local cache lives
under `.retrieval-cache/`, which Git ignores. Model inference is CPU local and
uses a cached, pinned Hub revision with `local_files_only=True`. Download the
public model weights once before running an offline job.

## Data contract

`job-document-v1` retains the database ID, exact raw description, title,
company, location, category, source URL, posting and scrape dates, original
skill and structured-section fields, salary fields, and hashes. `job-text-v2`
is the derived embedding input: title, responsibilities, requirements, skills
and selected description sentences. Obvious legal and application boilerplate
is removed; the original source text is never overwritten. The input is capped
at 2,200 characters to fit the 512-token model context approximately. Both
the record and text versions are explicit. `content_hash` invalidates changed
embeddings; `source_hash` records changes to source content even if truncation
keeps the embedding text the same. `--max-id` fixes cohort membership, but
source rows can still change after a run; export JSONL for an immutable local
snapshot if that matters to an experiment.

## Commands

Run from the repository root with the existing `.env` `DATABASE_URL`:

```powershell
.\.venv\Scripts\python.exe -m retrieval.audit
.\.venv\Scripts\python.exe -m retrieval.export --output .retrieval-cache\jobs.jsonl --max-id 225648
.\.venv\Scripts\python.exe -m retrieval.cli build --sample-per-category 30 --canada-only --max-id 225648
.\.venv\Scripts\python.exe -m retrieval.cli search --sample-per-category 30 --canada-only --max-id 225648 --query "SQL dashboards Power BI" --category "data analyst" --skill "Power BI"
.\.venv\Scripts\python.exe -m retrieval.evaluate --review
.\.venv\Scripts\python.exe -m unittest discover -s retrieval\tests -v
```

For a reproducible full-corpus experiment, export the current read-only source
once, then build and evaluate against that frozen JSONL snapshot. The export,
SQLite index, and review output are ignored by Git. The November 2026 sample
fixture remains separate from the broader, unjudged v2 query set.

```powershell
.\.venv\Scripts\python.exe -m retrieval.export --output .retrieval-cache\jobs-2026-12-07.jsonl --max-id 231941
.\.venv\Scripts\python.exe -m retrieval.cli build --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3
.\.venv\Scripts\python.exe -m retrieval.cli search --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --mode hybrid --query "Python SQL data pipelines"
.\.venv\Scripts\python.exe -m retrieval.evaluate --queries retrieval\eval_queries_v2.json --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --review --output .retrieval-cache\hybrid-review-v2.json
```

`build` streams the snapshot and commits each changed embedding batch. It also
keeps an FTS5 BM25 keyword index in the same SQLite file. Repeat the command
after a fresh export to encode only changed postings. `search --mode` accepts
`keyword`, `semantic`, or `hybrid`; hybrid uses reciprocal rank fusion of the
top 100 keyword and semantic hits, with metadata filters applied to both.
Exact cosine search is still local and CPU-bound; this is not a production API.

Search supports category, company, location, skill and posting-date filters.
A production API endpoint and PostgreSQL store are deferred until migration
review and service sizing.

## Model choice

| Model | Size and context | Query convention | Assessment |
| --- | --- | --- | --- |
| [BGE-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) | 33.4M parameters, 384 dimensions, 512 tokens | Instruction for short queries | Starting model; published retrieval score is slightly above E5-small-v2 in BGE's comparison. Pinned revision is in `model.py`. |
| [E5-small-v2](https://huggingface.co/intfloat/e5-small-v2) | 33.4M parameters, 384 dimensions, 512 tokens | Mandatory `query:` and `passage:` prefixes | Compatible substitute; registered with a pinned revision, but not backfilled or locally benchmarked yet. |

Both are English models. French and mixed-language postings in this dataset
need a separately labeled comparison with a multilingual model before wider
deployment. Cosine scores are for ranking and are not calibrated probabilities.

## Read-only audit, 2026-11-29

The live `postings` table had 21,500 records, 21,481 distinct normalized
title–company–location tuples, no empty descriptions, 86 descriptions below
200 characters, and 21,216 descriptions at least 500 characters. Exact
description repeats account for 778 groups and 1,056 extra records. Skills
were present in 19,926 rows; 1,340 long-description rows had no extracted
skills. Only 7,057 rows had a source URL, 6,425 had a salary, and 1,142 had
nonempty requirements. Only 6,710 locations explicitly contained “Canada.”
This is a field-string check, not a reliable country classifier. Posting dates
span 2022-06-14 to 2026-11-30, while scrape dates span 2026-05-29 to
2026-11-30. The extraction list includes the one-letter skill `c` at unusually
high frequency, so skill quality needs a separate review.

## Development benchmark

`eval_queries.json` fixes a 180-job Canadian-location pool (30 newest IDs
per stored category, capped at ID 225648). Five search intents use explicit
author-reviewed binary judgments for the union of the two top-five result
sets. These labels were checked against actual descriptions; they are not
independent user judgments. The baseline adapts the current resume candidate
scorer to job-search queries, with neutral location and salary preferences.
It is not an exact simulation of a resume recommendation request. No
automatically generated category or title labels enter the reported metrics.

| Query | Baseline P@5 | BGE P@5 |
| --- | ---: | ---: |
| ETL data engineer | 0.8 | 1.0 |
| Backend software engineer | 0.4 | 0.8 |
| LLM agents | 0.4 | 0.8 |
| SQL/Power BI dashboards | 0.6 | 0.6 |
| Computer vision | 0.2 | 0.8 |
| **Macro mean** | **0.48** | **0.80** |

The development pool is small, recent and internship-heavy. Repeated or
near-repeated descriptions and author choice of queries/labels can inflate the
result. It is evidence to continue evaluation, not a production quality claim.

On the local CPU, embedding 180 postings took 79.3 seconds (batch size 16).
A second build encoded zero postings. BGE loading took 13.2 seconds; process
RSS was 416 MB after loading and 502 MB after the first query. Warm semantic
queries over 180 vectors took 32–55 ms end to end, including query encoding;
the first cold query took 13.3 seconds. The SQLite cache was 0.75 MB with
both v1 and v2 experiment vectors. These numbers do not establish full-corpus
production latency or Render memory fit.

## Next phase

### Manual relevance review and reranker experiment

The frozen full-corpus snapshot is `.retrieval-cache/jobs-2026-12-07.jsonl`
(21,713 records, max ID 231941). The initial 18-query candidate review is
`.retrieval-cache/hybrid-review-v2.json`. It contains 274 unique query-job
pairs after deduplication within each query. The review is unjudged; its
`description_excerpt` is only a preview. Use the local page to see the complete
original description plus separately extracted duties and requirements:

```powershell
.\.venv\Scripts\python.exe -m retrieval.annotate
```

Open `http://127.0.0.1:8765/`. Read the query and the complete posting, then
choose `0` irrelevant (wrong role or violates a hard location constraint),
`1` marginal (related but misses a main requirement), `2` relevant (satisfies
the main intent), or `3` highly relevant (strong, specific match).
Number keys also save. The page shows one candidate once per query, in a
stable order unrelated to retrieval method. `Next unjudged` skips completed
items. Each score is saved immediately and atomically to
`.retrieval-cache/human-judgments-v2.json`; restarting resumes progress.
Relevance is specific to the query, so the same job can receive different
grades for different queries. Do not edit `review_pool[].judgment` in a report:
reports are generated output and can be replaced. Human labels stay separate
from any fixture or automatically generated labels.

To include reranker candidates in the same blinded review, first cache the
public, pinned TinyBERT cross-encoder model (about 18 MB of weights), then run:

```powershell
.\.venv\Scripts\python.exe -m retrieval.evaluate --queries retrieval\eval_queries_v2.json --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --reranker tinybert-l2 --rerank-candidates 20 --rerank-batch-size 8 --skip-baseline --allow-model-download --review --output .retrieval-cache\reranker-review-v2.json
.\.venv\Scripts\python.exe -m retrieval.annotate --review .retrieval-cache\reranker-review-v2.json
```

The [TinyBERT-L2 model](https://huggingface.co/cross-encoder/ms-marco-TinyBERT-L2-v2)
has about 18 MB of weights and a pinned revision in `rerank.py`. The
[MiniLM-L6 model](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2)
is another selectable pretrained baseline, but has not been benchmarked here;
pass `--rerank-revision` to pin an experiment with it. The reranker is optional.
The CLI defaults to cached weights only; use
`--allow-model-download` for a first download. `--reranker`,
`--rerank-candidates`, `--rerank-batch-size`, `--rerank-revision`, and `--k`
control the experiment. The same query text and frozen corpus feed all methods;
metadata filters are applied before ranking. The reranker scores the bounded
top hybrid candidates, using each posting's existing prepared search text.
It adds no production dependency or database write.

After the entire pooled candidate set for a query is judged, rerun evaluation
with `--labels .retrieval-cache\human-judgments-v2.json` to calculate
Precision@10, pooled Recall@10, MRR@10, and NDCG@10. Missing judgments are
never counted as irrelevant: quality metrics for a query remain absent until
its union of top-ten results is fully labeled. Recall uses only *known relevant
jobs in the judged pool* as its denominator; it is not full-corpus recall.
The report also checks whether ranked IDs satisfy the implemented metadata
predicate; this does not independently verify real-world locations or work
eligibility. The source schema lacks an employment-type field for a strict
employment-type filter.

```powershell
.\.venv\Scripts\python.exe -m retrieval.evaluate --queries retrieval\eval_queries_v2.json --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --reranker tinybert-l2 --rerank-candidates 20 --rerank-batch-size 8 --skip-baseline --labels .retrieval-cache\human-judgments-v2.json --output .retrieval-cache\reranker-scored-v2.json
```

Latency includes keyword and semantic work for hybrid search; reranked latency
adds cross-encoder inference. Model loading time is reported separately. The
first semantic query also includes cold BGE loading. The report includes both
all-query and warm (first query excluded) p50/p95 timings, plus cross-encoder
inference timing. Measured process RSS requires `psutil`; its change includes
Python and framework allocations, not only model weights.

`python -m retrieval.prepare_benchmark` generates 130 development, 30
validation, and 40 held-out, unlabeled v3 queries in separate JSON files. The six query families
cover role, skill, location, complex, similar-role, and ambiguous or possibly
unanswerable searches. Five variants of each topic stay in the same split;
the 200 queries therefore represent 40 topic groups, not 200 independent
topics. These are proposed annotation prompts, not validated relevance cases.
Do not tune on the held-out set or use its results to choose models. Keep
candidate pools and human labels separate for each split, and group duplicate
postings before claiming independent held-out quality. The v2 18-query pilot
remains a separate development artifact.

#### Local CPU timing, December 7, 2026

The 18-query v2 run used the frozen 21,713-posting snapshot, BGE-small,
TinyBERT-L2 over the top 20 hybrid candidates, batch size 8, and `k=10`.
The machine had four logical Intel CPUs and 7.8 GB RAM on Windows 11.
The deterministic resume scorer was omitted from this four-method comparison.
The first query is excluded from warm timings because it loads BGE.

| Method | Warm p50 | Warm p95 |
| --- | ---: | ---: |
| Keyword | 311 ms | 2,026 ms |
| Semantic | 318 ms | 553 ms |
| Hybrid | 659 ms | 2,580 ms |
| Hybrid + TinyBERT | 930 ms | 2,852 ms |

Cross-encoder inference alone had p50 274 ms and p95 864 ms. Its measured
load was 72 ms after the BGE process had already loaded Sentence Transformers.
Process RSS was about 896 MB just before the cross-encoder load, 901 MB just
after load, and 998 MB at the end of inference; these are whole-process
measurements, not model-only allocation. The first query made all-query p95
roughly 18–19 seconds for semantic and hybrid methods. Three filtered queries
had zero violations of the implemented filter predicate. All 21,713 snapshot
jobs were covered by both local indexes. The union of the four top-ten result
sets contains 411 distinct query-job pairs. None has a human judgment, so
ranking quality and reranker benefit are unknown. These timings are local CPU
measurements, not production latency guarantees. `render.yaml` installs only
`requirements.txt`; the cross-encoder and local SQLite index are not available
in the current web service. The service instance memory limit is not recorded
in this repository, so capacity for the roughly 1 GB local process is unverified.

To build and annotate the larger development pool, use the same frozen index:

```powershell
.\.venv\Scripts\python.exe -m retrieval.evaluate --queries retrieval\eval_queries_v3_development.json --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --reranker tinybert-l2 --skip-baseline --review --output .retrieval-cache\v3-development-review.json
.\.venv\Scripts\python.exe -m retrieval.annotate --queries retrieval\eval_queries_v3_development.json --review .retrieval-cache\v3-development-review.json --labels .retrieval-cache\human-judgments-v3-development.json
```

Use validation for the final configuration choice, then run held-out retrieval
and annotation once after the model and parameters are locked. Use separate
label files for all three splits. Query
group separation prevents repeated topic variants from crossing splits, but
posting duplicates and unjudged relevant jobs still limit any quality claim.

The live 3D Job Network currently uses cached Gemini embeddings when all
selected jobs have them; otherwise it falls back to lexical vectors. Its edge
score mixes description cosine (50%), normalized skill overlap (30%), and
title overlap (20%). The browser can also add weaker local text-overlap links
when the API graph is sparse. It does not use this BGE/SQLite snapshot. Reuse would
require an approved, versioned BGE embedding store accessible to the API and
matching job IDs and text hashes. A later RAG integration can pass retrieved
job IDs to the graph and draw their BGE-space neighbours, while showing the
source postings and labeling projected distances as approximate. No frontend
or production graph changes are part of this experiment.

## Longer-term evaluation work

1. Review the pooled v2 candidates and add independent relevance judgments
   (`0` irrelevant, `1` marginal, `2` relevant, `3` highly relevant) to the
   query fixture. New hybrid and keyword results remain unjudged until reviewed;
   the script never treats missing labels as irrelevant or reports them as wins.
   Group duplicate postings before creating frozen development and held-out sets.
2. Compare keyword, pretrained semantic, and hybrid rankings on the same judged
   snapshot, including French, region, seniority, and hard-negative cases.
   Record p50/p95 latency and coverage on the full corpus.
3. Review the additive pgvector migration and CPU worker budget before any
   production database writes or API integration. Validate exact SQL cosine
   results against this local cache.
4. Trial a bounded cross-encoder reranker only if the judged hybrid baseline
   leaves a measurable quality gap worth the extra latency and memory.
