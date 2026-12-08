# Local incremental index and Job Network artifacts

These commands use the frozen snapshot and ignored local files. They do not
write to PostgreSQL or change the live site. `scraper.scraper` has an opt-in
post-scrape hook: if `MARKET_PULSE_INDEX_DIR` is set on a worker with **persistent
storage** and retrieval dependencies, a successful scrape exports a complete
read-only snapshot and runs the staged refresh. The scheduled GitHub Actions
runner is ephemeral and does not set this variable; enabling it there without
persistent storage would discard the index after each run. No production hook
was enabled.

## Incremental refresh

The existing `refresh_plan` compares the current content hash with cached
model/version hashes. `refresh_index` copies the active SQLite database using
SQLite backup, embeds only new or changed `search_text`, updates changed FTS
rows, verifies complete keyword and semantic coverage, and atomically writes
a pointer to the new staging file. A failed build leaves the previous pointer
and cache usable. The old cache is retained for rollback. A local fine-tuned
model gets a content-derived model ID; replacing the encoder requires a full
new embedding namespace before pointer publication.

Run this **long local validation** yourself from the repository root:

```powershell
.\.venv\Scripts\python.exe -m retrieval.refresh_index --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --active .retrieval-cache\full-corpus.sqlite3 --staging .retrieval-cache\index-stage-bge-01.sqlite3 --pointer .retrieval-cache\current-index.json
```

Expected on the unchanged frozen snapshot: 21,713 records, zero new or changed
BGE encodings, full keyword and semantic coverage. This copies roughly 158 MB
to a new staging file and scans the snapshot. The result and pointer are saved
under `.retrieval-cache`; the frozen snapshot and original cache remain intact.
Choose a fresh staging filename for another run. The 21,713/21,713 coverage
and zero changed embeddings were previously observed by the read-only planner;
the new staged worker has only been exercised on small synthetic snapshots so
far.

The manual CLI prunes removed postings **only** with `--previous-snapshot` and
explicit `--prune-removed` on complete, unfiltered exports. The opt-in
post-scrape hook supplies both snapshots and requests pruning automatically.
More than 2% disappearing halts pruning and leaves the active pointer intact.
The scraper currently updates postings but does not delete or
mark them expired. Posting age is not an expiry signal. We cannot identify
expired jobs correctly until the source provides an explicit active/expired
status or a verified deletion feed. Without pruning, stale cached IDs are
ignored by searches against the current snapshot.

After a future reviewed fine-tuning run, use `--model-dir <final-model-dir>`
with a **new** staging path. The model directory hash changes the model ID.
If the opt-in scraper hook later switches models, it requires
`MARKET_PULSE_ALLOW_MODEL_SWITCH=1` so a scheduled run cannot silently switch
back to pretrained BGE.

## Local encoder graph

`graph_artifact` reuses `SQLiteEmbeddingStore.vectors_for` through a small
versioned `EmbeddingView`. It checks every selected posting's content hash and
model ID. It chooses the latest unique title/company/location combinations,
connects up to five nearest neighbours above a configurable cosine threshold
in the original 384-dimensional space, and never forces weak bridges. A future
fine-tuned model uses the same graph code with a new index pointer/model ID.
The current graph API can read these precomputed JSON files when
`JOB_GRAPH_LOCAL_PAYLOAD_DIR` is set; otherwise its Gemini/lexical behavior is
unchanged. The browser preserves the current controls and styling, skips its
lexical bridge repair for local-encoder graphs, and displays the measured
cosine. Cosine is a ranking signal, not a relevance probability.

A short local BGE smoke build on the frozen snapshot took 5.34 seconds total,
including 4.81 seconds to load 21,713 job records; process RSS at completion
was 409.8 MB. At 200 nodes it produced 360 links, five isolated nodes and
median linked cosine 0.8187. This is artifact-generation time, **not** a live
API latency benchmark or a human relevance result. The threshold 0.70 is
provisional; link quality awaits review.

For a versioned 3D layout, install the optional package and run the **UMAP
fitting command yourself**:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-graph.txt
.\.venv\Scripts\python.exe -m retrieval.graph_projection --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --output .retrieval-cache\projection-bge-v1.joblib --sample-size 2500 --check-size 300 --seed 17
.\.venv\Scripts\python.exe -m retrieval.graph_artifact --snapshot .retrieval-cache\jobs-2026-12-07.jsonl --cache .retrieval-cache\full-corpus.sqlite3 --projection .retrieval-cache\projection-bge-v1.joblib --output-dir .retrieval-cache\graph-bge-umap-v1
```

The fit saves a reusable projection and a `.report.json` with held-out
neighbourhood recall@10, trustworthiness@10, fit time and RSS. New job vectors
are transformed through that same projection. A new embedding model requires
a newly fitted projection. The graph builder writes 60/75/90/200-node payloads
to a new directory; point a **local API process** at that directory with
`JOB_GRAPH_LOCAL_PAYLOAD_DIR`. Do not infer similarity from raw 3D distances:
UMAP only approximates neighbourhoods, while edge scores come from original
embedding cosine. Neighbourhood preservation and UMAP resource results remain
unmeasured until you run the fit command.
