# Offline RAG prototype

This is a local, read-only experiment over the frozen 21,713-posting snapshot.
It does not add a production API endpoint, change PostgreSQL, or select a
winning retrieval method. Gemini generates wording from evidence supplied by
our own retrieval and deterministic analysis functions.

## Run it

From the repository root, with the existing `.venv` and local snapshot/index:

```powershell
.\.venv\Scripts\python.exe -m retrieval.rag_cli --provider mock --method keyword --question "Find backend engineering internships requiring Python in Toronto"
.\.venv\Scripts\python.exe -m retrieval.rag_cli --provider mock --question "What percentage of backend internships require Python?"
.\.venv\Scripts\python.exe -m retrieval.rag_cli --provider gemini --method keyword --question "Find backend engineering internships requiring Python in Toronto"
```

`mock` is deterministic and makes no API call. `gemini` requires
`GEMINI_API_KEY_PRIMARY` or `GEMINI_API_KEY` in the local environment or
`.env`; the key is never printed or saved in source control. The default model
is `gemini-3.5-flash-lite`, as the available API rejected the older
`gemini-2.5-flash` model for this account on December 7, 2026. Change it with
`--gemini-model`. Methods are `keyword`, `semantic`, `hybrid`, and `reranked`.
The model choice among these methods remains open until relevance review.

`--context-chars` defaults to 7,000 and `--max-jobs` to five. Query and
evidence are checked against the budget before generation. Retrieved posting
text is capped at 1,000 characters per job. The parser applies explicit
role, internship, known-location, and ISO-date constraints conservatively.
For search questions, “requiring Python” also applies the extracted skill as
a hard metadata filter. Unsupported constraints remain in the search text;
the parser does not pretend to understand arbitrary geographic or eligibility
requirements.

The assistant routes percentage, count, salary, trend, role-comparison, and
resume-gap questions to the deterministic functions in `analytics.py`.
`--resume-file PATH` accepts local UTF-8 resume text for the gap tool; only
extracted skill names, not the full resume, enter model evidence. Statistics
include sample size, denominator, observed posting-date range, filters,
missing-data limitations, and the fact that posting demand is not hiring.
Hourly and yearly salaries remain separate. The snapshot lacks a reliable
active/expired flag and employment-type field.

Gemini receives a JSON evidence payload and a system instruction that marks
postings as untrusted. No callable functions or SQL are supplied to the
model. Generated output must fit a structured claim schema. Each claim needs
an evidence ID; unknown IDs or unsupported numeric values in statistical
claims cause an insufficient-evidence response. This validates citation
identifiers and some numbers, but does not prove that every cited sentence is
semantically supported. Job IDs without source URLs still resolve to the
snapshot record. The CLI includes the source URL when one exists. Gemini has
a 20-second HTTP request timeout and a 512-token output cap by default.

## Answer evaluation

The separate development answer fixture is `rag_eval_cases.json`. It covers
job lookup, computed skill percentage, comparison, salary, trend, grouped
counts, no-evidence abstention, and an adversarial instruction in a question.
Run the deterministic suite without API calls:

```powershell
.\.venv\Scripts\python.exe -m retrieval.rag_evaluate --provider mock --method keyword --output .retrieval-cache\rag-evaluation-mock.json
```

For at most one to three real calls, add `--provider gemini --max-calls 1`
(or 2 or 3). The report checks routing, expected status, citation membership,
and one independently calculated statistic. It records p50/p95 answer latency,
catalog load time, process RSS, token usage, and a paid-tier-equivalent API
cost. Human factual-grounding review remains pending. The cost formula uses
the current [Gemini Developer API pricing](https://ai.google.dev/gemini-api/docs/pricing/)
for `gemini-3.5-flash-lite`: $0.30 per million input and $2.50 per million
output tokens, including thinking tokens. The model also has a free tier,
where eligible calls within quota are free. `paid_tier_equivalent_usd` is
only a comparison figure; `actual_charge_usd` remains unknown for real calls
because the API response does not establish the key's billing tier. Check the
project's billing status and usage in Google AI Studio.

Two real local calls succeeded on December 7, 2026. The computed backend
internship question returned 10/18 postings (55.56%) with citation `S1`,
338 input and 166 output tokens, about $0.00052 paid-tier equivalent, and 5.4 s
answer latency. A constrained Toronto job search returned posting `J104544`
with a valid source link, 574 input and 75 output tokens, about $0.00036 paid-tier equivalent,
and 8.4 s answer latency. These are individual observations, not service
latency estimates. The eight-case mock suite passed all automated checks;
across local runs its answer p50 was 28–30 ms, p95 0.53–1.49 s, and process
RSS about 407–409 MB. The first keyword request paid cold SQLite work.

## Incremental index refresh and performance

`embed_missing` already compares the versioned `content_hash` and encodes
only new or changed text. The read-only planner reports changes and potential
removals for a future full snapshot:

```powershell
.\.venv\Scripts\python.exe -m retrieval.refresh_plan --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3
```

On the current snapshot it found 21,713 unchanged embeddings, zero new,
zero changed, and zero IDs missing from the snapshot. With a future export,
pass `--previous-snapshot` to distinguish metadata-only changes. A missing ID
is not automatically expired; confirm compatible full exports before using
the explicit `prune_jobs` method. A posting older than a chosen cutoff is not
proof of expiry. For a new embedding model or preprocessing version, build a
**new cache path**, verify coverage and ranking, then switch readers. Never
mix vectors across model IDs. The twice-daily scraper should trigger a
separate worker after a successful scrape and export; the current GitHub
Actions job does not install the retrieval worker dependencies or manage an
index artifact, so automatic deployment refresh is still unimplemented.

`profile_keyword.py` compares the old full FTS scan with the bounded SQL
prefix on the same 18 queries. Every top-100 ranking matched exactly. Median
keyword ranking time was 228–253 ms before versus 59–62 ms after in two
sequential timing orders. Filtered queries mostly use the old path; these
figures are exploratory local CPU measurements. The bottleneck was SQLite
FTS5 sorting broad matches into a temporary B-tree. Semantic search still
loads eligible vectors from SQLite on each query; model loading and snapshot
parsing also recur in each CLI process. A resident service, vector cache, or
new index structure needs memory sizing and independent ranking checks before
production use. The old full-corpus evaluation measured about 998 MB process
RSS with BGE plus TinyBERT; the current Render build does not install those
offline models.

One instrumented warm semantic query took 1.93 s, of which `vectors_for`
accounted for 1.83 s and query encoding about 0.06 s; cProfile overhead makes
these unsuitable as user-facing latency figures. It confirms that repeated
vector loading is the next likely bottleneck. Preloading vectors in a resident
worker could help, but its memory and ranking behavior need controlled checks.
