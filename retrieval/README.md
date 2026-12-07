# Semantic retrieval foundation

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

For full local backfill, run `retrieval.cli build` without sample flags in a
background worker. Repeating it embeds only missing or changed content. Search
supports category, company, location, skill and posting-date filters. A search
over the full catalog requires a full local backfill first; until then only
cached records are returned. A production API endpoint and PostgreSQL store
are deliberately deferred until migration approval and service sizing.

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
