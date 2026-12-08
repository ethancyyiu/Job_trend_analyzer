# Market Pulse AI — Technical roadmap

## Vision

Turn Market Pulse from a Canadian tech internship dashboard into an evidence-grounded labour market intelligence platform. Build on the reported 20,000+ postings, twice-daily Playwright ingestion, existing recommendations and 300+ monthly unique visitors (November 2026; verify against current data).

Users should be able to ask natural-language career questions, discover jobs, compare roles and salaries, upload a resume, explore related jobs in 3D and receive evidence-based skill development plans. The technical contribution is an independently evaluated, domain-specific retrieval model integrated into a production RAG system, not merely an LLM API wrapper.

## Current progress (December 7, 2026)

Reported by Codex, not independently verified:

- Frozen snapshot exported: 21,713 job postings. This is a record count, not a verified count of unique or active postings.
- Local keyword and semantic indexes built over the snapshot; hybrid ranking and metadata filters implemented.
- Hybrid search tested with “Python SQL data pipelines.” Evaluation executed for 18 queries; candidate relevance labels are still pending, so ranking quality is not established.
- 3D Job Network implemented with connection, loading, zoom and appearance improvements. The older graph's Gemini/lexical similarity and force layout have now been inspected; an opt-in BGE graph artifact exists, while a stable 3D projection has not yet been validated.
- No verified domain-specific fine-tuning results, production RAG deployment or held-out benchmark results have been reported.

Verified locally on December 7, 2026:

- The frozen snapshot manifest declares 21,713 records, max ID 231941. The local evaluation found keyword and BGE-small semantic coverage of 21,713/21,713 records in that snapshot. This does not establish unique or active posting counts.
- The 18-query v2 pilot has a method-blind review pool of 411 distinct query-job pairs after adding the optional pinned TinyBERT-L2 cross-encoder. Human judgments remain absent, so Precision, pooled Recall, MRR and NDCG are not yet reportable. A localhost annotation page saves human labels separately and incrementally.
- On this four-logical-CPU Windows machine, the 18-query CPU comparison measured warm p50 latency of 311 ms keyword, 318 ms semantic, 659 ms hybrid, and 930 ms hybrid plus reranker. Warm p95 was 2.03 s, 0.55 s, 2.58 s, and 2.85 s respectively. The first semantic query included cold model loading; see `.retrieval-cache/reranker-review-v2.json` for full timings and process RSS. These are local development measurements, not deployment service-level results.
- A provisional 200-query v3 benchmark is grouped into 130 development, 30 validation and 40 held-out prompts. It is unlabeled and template-derived, representing 40 topic groups. No held-out retrieval or model selection has been performed. Posting-level duplicate grouping remains to be done before final independent quality claims.
- The original Job Network uses Gemini embedding cosine only when its selected jobs have compatible cached embeddings; otherwise it uses lexical similarity. Edges also mix skill and title overlap, and the browser can add weak local links. A new opt-in artifact reuses the offline BGE/SQLite index; versioned 3D UMAP fitting is prepared but not yet measured.
- A local, read-only RAG prototype now routes constrained job searches to the existing keyword, semantic, hybrid, or optional reranked retrieval path, and routes percentage, count, salary, trend, role-comparison, and resume skill-gap questions to deterministic snapshot tools. Gemini generation is a replaceable provider with structured claims; citation IDs are checked against the evidence sent, and invalid citations or unsupported statistical numbers cause abstention. This is an offline CLI, not a deployed API or a complete factual-grounding guarantee.
- Two small real Gemini 3.5 Flash-Lite calls succeeded: the backend-internship skill question cited a computed 10/18 (55.56%) result; a Toronto backend-internship search cited posting J104544. They used 338/166 and 574/75 input/output tokens respectively. Their paid-tier equivalents are about $0.00052 and $0.00036; actual charges are unverified, and eligible free-tier usage costs $0. The separate eight-case mock answer benchmark passed all automated routing, citation, statistic, and abstention checks; human prose-grounding review remains pending.
- FTS5 profiling showed broad keyword sorting in SQLite as a bottleneck. A bounded SQL prefix retained identical top-100 rankings on all 18 pilot queries in two timing orders; median ranking time fell from roughly 228–253 ms to 59–62 ms in these exploratory CPU runs. Filtered queries still mostly take the original path. No claim of improved retrieval relevance is implied.
- A read-only refresh planner confirmed the current snapshot has 21,713 cached-unchanged BGE embeddings and zero new, changed, or missing IDs. Content hashes and model IDs underpin the new opt-in staged post-scrape worker; a production deployment and verified expiry signal remain outstanding.
- Offline encoder-training preparation now audits the frozen snapshot and builds duplicate-group-aware temporal partitions without changing source or evaluation files. The conservative exact-description, company/title-constrained URL and near-duplicate grouping found 1,039 multi-posting groups and 1,394 extra records; these are potential equivalents, not a verified unique-job count. Of these groups, 593 span at least seven posting-date days and 221 span at least 30 days. The training candidate generator uses pinned BGE retrieval, contrasting title roles and explicit task sentences. Proposed negatives remain unjudged until a separate local triplet review approves them. See `retrieval/TRAINING_README.md` for rules and limitations.
- The backend Python statistic's 18-posting denominator is defined by `backend` and an internship marker in the title; 10 of those 18 have Python in the extracted skill array. The broader software-category internship pool has 515 postings, including jobs the title-only backend filter excludes. Description mentions suggest additional possible backend work but do not establish a replacement denominator. No production role filter was changed.
- A bounded 30-triplet BGE mining experiment produced 26 train and 4 validation candidates across seven title-role buckets; none has a human approval yet. Thirty-three attempted anchors lacked a contrasting role-specific task sentence in the top 150 and were skipped. The optional training script remains gated by explicit `--train`, individual triplet approval, and snapshot/benchmark protection checks. No fine-tuning or GPU purchase occurred.
- An opt-in post-scrape worker now exports a full read-only snapshot, backs up the active SQLite index into staging, embeds only new or modified descriptions, verifies keyword and model-specific vector coverage, and atomically switches a local pointer. Complete previous/current exports enable guarded deletion of removed IDs; an apparent loss above 2% stops publication. The current source has no verified expiry status, so age alone does not expire jobs. The scheduled ephemeral GitHub runner has not enabled this persistent local index hook. The staging worker has passed synthetic incremental, deletion, model-switch and failure/rollback tests; full-corpus refresh is a user-run validation step. See `retrieval/INDEX_GRAPH_README.md`.
- An optional BGE Job Network artifact now reads content-hash-checked vectors from the SQLite retrieval index. Links are capped nearest-neighbour cosine edges in the original embedding space, with no forced bridges; the existing visual interface can load these files through an opt-in local API path. On the frozen snapshot, one short build generated 60/75/90/200-node payloads in 5.34 seconds total (4.81 seconds loading the snapshot), with 409.8 MB process RSS. The 200-node graph had 360 links, five isolated nodes and median linked cosine 0.8187. These are build measurements, not served-page latency or judged relevance. A seeded, versioned 3D UMAP fitter and bounded neighbourhood checks are implemented but have not been run; their fit, memory and preservation measurements remain pending and the force layout is still approximate.
- Review of the existing 30 training candidates found 24 distinct negative postings, including repeated negatives, some qualification or employer-message snippets and ambiguous mixed-role contrasts. These are review flags, not relevance labels. Future generation filters common non-duty snippets and caps negative reuse at two, without changing the 30 candidates under review. The training command now recomputes duplicate groups and temporal partitions from the frozen snapshot before weight updates, rejects newly protected jobs and logs the resulting model version. No training has started.

### Core design decision

Use Gemini through a configurable server-side API adapter for language generation. Do not train or fine-tune a generative LLM as part of the core scope. RAG is an architecture, not a trained model: our retrieval system selects evidence, controlled database tools compute statistics, and Gemini explains the results. Gemini does not automatically know the database or guarantee factual correctness.

The main ML contribution is fine-tuning and independently evaluating a pretrained retrieval encoder on our own domain-specific relevance examples. A second experiment may fine-tune a cross-encoder for reranking. Neither is guaranteed to outperform its pretrained counterpart. Use the best validated configuration in production, even if it is the simpler one. A standard RAG integration alone is not evidence of novel ML research.

## Architecture

```mermaid
flowchart TD
    A[Existing ingestion and job database] --> B[Normalize, deduplicate, extract skills and sections]
    B --> C[Relational data and keyword index]
    B --> D[Versioned embeddings and vector index]
    B --> E[Job-skill-occupation knowledge graph]
    C --> F[Hybrid retrieval and reranking]
    D --> F
    E --> F
    F --> G[Controlled tool orchestration and RAG]
    C --> G
    G --> L[Gemini API: generation]
    L --> H[AI assistant with validated citations]
    F --> I[Three.js job explorer]
    G --> J[Career analytics and optimization]
```

Maintain independent evaluation, monitoring and versioning across the pipeline. Reuse existing infrastructure before adding services.

### Proposed stack

Python, existing Playwright and application stack; Sentence Transformers/PyTorch; BGE-small or E5-small as initial encoders; PostgreSQL/pgvector if compatible with current database; BM25 or full-text search; reciprocal rank fusion (RRF); cross-encoder reranking; Gemini API via a configurable provider adapter; NetworkX initially for graph traversal; UMAP and Three.js for visualization; OR-Tools for optimization. PyTorch Geometric is optional only if a GNN has a justified experimental use case.

## Phase 1 — Data preparation

- [ ] Inspect repository, database, ingestion, recommendations, skill extraction, deployment limits and existing ML infrastructure.
- [ ] Audit record counts, missing descriptions, duplicates, dates, active/expired status, skill coverage, salary coverage and role distributions.
- [ ] Normalize titles, skills, company, location, salary units, responsibilities and qualifications. Retain original descriptions, source URLs, stable IDs and dates.
- [ ] Group near-duplicates and reposts; preserve historical evidence without double-counting equivalent postings.
- [ ] Implement incremental preprocessing using content hashes, versioned schemas and idempotent updates.
- [ ] Report usable records and exclusion reasons; do not invent unavailable production statistics.

**Exit gate:** reproducible, audited corpus and incremental ingestion; existing application remains functional.

## Phase 2 — Semantic search (local indexing reported implemented)

- [ ] Compare lightweight pretrained encoders for compatibility; start with BGE-small or E5-small.
- [ ] Embed titles, responsibilities and requirements; segment long descriptions and retain provenance.
- [x] Persist embeddings with model version, content hash and job ID; stage updates only for new or changed text, and rebuild a new model namespace before pointer switching. This is locally tested on synthetic snapshots; the scheduled scraper still needs persistent storage and rollout validation. Expiry needs an explicit source signal.
- [ ] Implement cosine similarity search and metadata filters. Benchmark exact search before introducing HNSW or another approximate index.
- [ ] Establish current keyword/recommendation baseline and initial development queries.

Cosine similarity: `dot(a,b)/(norm(a)*norm(b))`.

**Exit gate:** at least 95% of usable records indexed (proposed), incremental updates work, natural-language retrieval is tested and latency is measured.

## Phase 3 — Hybrid retrieval and reranking (hybrid implemented; reranking pending verification)

- [ ] Implement keyword/BM25 and semantic candidate retrieval.
- [ ] Apply strict metadata filters for location, dates, employment type and explicit requirements where appropriate.
- [ ] Combine rankings using RRF: `score(d) = sum(1/(k + rank(d)))`.
- [ ] Rerank a bounded candidate set with a cross-encoder; make reranking optional.
- [ ] Compare keyword, pretrained vector, hybrid, and hybrid plus reranker on development data.
- [ ] Cache appropriate results; measure quality/latency tradeoffs.

**Exit gate:** repeatable comparisons and selected retrieval configuration based on evidence.

## Phase 4 — Evaluation framework

The existing 18 queries are a development diagnostic, not a final benchmark. Complete the pending relevance judgments before claiming quality improvements. Begin benchmark design alongside phases 1–3, before tuning. Build around 200 independently reviewed queries: 40 role searches, 40 skill searches, 30 metadata/filter queries, 30 complex queries, 30 similar-job queries and 30 ambiguous/unanswerable queries.

- [ ] Pool and deduplicate candidates from all compared retrieval systems, including new reranker candidates; hide retrieval method and rank during review. Manually grade relevance: 0 irrelevant, 1 marginal, 2 relevant, 3 highly relevant.
- [ ] Separate development, validation and frozen held-out evaluation; document incomplete relevance judgments rather than treating all unlabelled documents as negatives.
- [ ] Measure Precision@10, Recall@10 (against known relevant items), MRR@10, NDCG@10, p50/p95 latency and index coverage.
- [ ] Evaluate answerable and unanswerable questions separately; include filter correctness and error analysis.
- [ ] Version queries, labels, dataset snapshots and experiment configurations; report uncertainty and hardware. Keep AI-generated labels separate from human judgments, define relevant as grades 2–3 for binary metrics, and report judgment coverage. Use paired query-level comparisons and confidence intervals where practical.

**Proposed targets:** 80% Precision@10 on answerable queries, 10% relative NDCG@10 improvement over keyword baseline, plus a measurable improvement over the identical pretrained retrieval configuration before claiming fine-tuning helped, retrieval p95 under 1 second, 95% usable index coverage. Revisit on development data once baselines exist; never tune on the held-out set.

## Phase 5 — Citation-grounded RAG assistant

- [ ] Implement natural-language query handling, evidence retrieval, context assembly and Gemini API response generation. Keep API credentials server-side and log model/version, latency and token cost without logging sensitive resume content.
- [ ] Cite actual job IDs/source links for specific claims; citations must resolve to evidence.
- [ ] Compute aggregate counts and statistics outside the LLM across the correct filtered cohort, not merely top-k retrieved jobs.
- [ ] Include date range, sample size, denominator and filters with numerical claims.
- [ ] Support streaming, conversational context and explicit insufficient-evidence responses.
- [ ] Treat job descriptions and uploaded resumes as untrusted data; prevent prompt injection, fabricated citations and unauthorized tool use.
- [ ] Test factual grounding, citation support, numerical accuracy and abstention.

**Exit gate:** users can ask career questions and receive verifiable answers; unsupported claims are rejected or qualified.

## Phase 6 — Controlled analytical tools / agentic RAG

Implement validated, read-only tool interfaces such as:

```python
search_jobs(query, filters, limit)
get_job_details(job_ids)
get_skill_statistics(role, date_range, filters)
compare_roles(role_a, role_b, filters)
get_salary_statistics(role, location, date_range)
get_skill_trends(skill, date_range, filters)
analyze_resume(resume, target_role)
find_related_jobs(job_id, limit)
generate_job_graph(job_ids)
```

- [ ] Route questions to appropriate search, statistics, resume or graph tools.
- [ ] Support bounded multi-step execution with structured outputs and evidence IDs.
- [ ] Use parameterized queries, read-only permissions, timeouts, resource limits and schema validation; avoid arbitrary LLM-generated SQL execution.
- [ ] Normalize salary units and disclose missing salary data; distinguish observed posting trends from actual hiring and association from causation.
- [ ] Test tool selection and deterministic calculations independently.

**Exit gate:** at least eight independently tested tools; complex questions use actual calculations, not LLM guesses.

## Phase 7 — Three.js Job Galaxy (existing visualization; ML integration to verify)

- [ ] Fit a versioned 3D UMAP projection on a representative corpus; transform new jobs into that space rather than refitting every view.
- [ ] Display the latest 60, 75 (default), or 90 unique jobs, or the jobs most relevant to a query/resume.
- [x] Compute optional local graph edges from original-space cosine, with up to five neighbours and no forced links. The current 0.70 threshold is provisional pending human review.
- [ ] Color nodes by role/category or validated cluster. Add orbit, zoom, search, filters, hover labels, selection, camera focus, reset and fullscreen.
- [ ] Highlight similar jobs and show shared skills, differences, salary where available and links to source postings.
- [ ] Place a resume/query node using a compatible representation; explain similarity is not a hiring probability.
- [ ] Evaluate neighbourhood preservation and layout stability; disclose that projected distances are approximate, especially between clusters.
- [ ] Support reduced motion, mobile, non-WebGL fallback, loading/error states and lower-end hardware. Avoid continuous expensive physics/rendering when idle.

**Exit gate:** real data powers a responsive, interactive visualization integrated with RAG and search.

## Phase 8 — Domain-specific retrieval model training

This is a required ML experiment for the full portfolio release, distinct from the minimum viable RAG application. Fine-tune a small pretrained encoder to distinguish relevant jobs from deceptively similar roles. The corpus is not automatically a labelled training dataset; generate and review relevance examples. Train encoder weights, not Gemini. Compare fine-tuned and pretrained encoders under identical preprocessing, filters, candidate budgets and reranking settings. Re-embed the corpus and version its index after training.

Example anchor: Python/SQL backend internship. Positive: backend developer requiring Python, PostgreSQL and REST APIs. Hard negative: analytics internship using Python and SQL primarily for reporting. Review negative labels to avoid false negatives.

- [ ] Generate an initial 2,000–5,000 training examples from historical postings, skill/role labels, synthetic queries, and mined hard negatives. Review a sample; document weak supervision.
- [ ] Group duplicates and near-duplicates before splitting. Prefer temporal train/validation/test partitions (initial 70/15/15), with groups kept intact; isolate benchmark queries and their relevant jobs from training where appropriate.
- [ ] Fine-tune using PyTorch/Sentence Transformers and a ranking or contrastive loss (e.g., Multiple Negatives Ranking Loss or triplet loss).
- [ ] Start with 1–3 epochs, learning rate around 2e-5, cloud GPU if needed; tune only on validation data.
- [ ] Compare at least three controlled configurations and use three seeds for final comparisons where practical.
- [ ] Run ablations: with/without hard negatives, keyword retrieval, reranker, and title-only versus full-description inputs.
- [ ] Version datasets, model checkpoints, seeds, dependencies and results. Report training cost, inference latency and failure examples.
- [ ] Evaluate the locked configurations on held-out data after selection; deploy only if benefits justify cost and complexity.
- [ ] Optionally fine-tune a cross-encoder on graded query-job relevance examples, using separate training and held-out data. Compare pretrained versus fine-tuned rerankers on identical candidate pools; measure candidate recall, ranking quality and latency. Do not make this second model a deployment prerequisite.
- [ ] Publish a model card, training scripts, reproducible evaluation instructions and an experiment report. Release weights or data only if licensing, privacy and redistribution rights permit.

| System | NDCG@10 | Recall@10 | MRR@10 | P95 latency |
|---|---|---|---|---|
| Keyword baseline | TBD | TBD | TBD | TBD |
| Pretrained encoder | TBD | TBD | TBD | TBD |
| Hybrid retrieval | TBD | TBD | TBD | TBD |
| Hybrid + reranker | TBD | TBD | TBD | TBD |
| Fine-tuned encoder | TBD | TBD | TBD | TBD |
| Fine-tuned hybrid + pretrained reranker | TBD | TBD | TBD | TBD |
| Fine-tuned hybrid + fine-tuned reranker (optional experiment) | TBD | TBD | TBD | TBD |

**Exit gate:** reproducible training and honest held-out comparisons, including negative results. A simpler model winning is a valid research outcome.

## Phase 9 — Knowledge graph and GraphRAG

Construct job, skill, occupation and company nodes with provenance-backed edges: `REQUIRES`, `BELONGS_TO`, `POSTED`, `CO_OCCURS_WITH`, `SIMILAR_TO`.

- [ ] Normalize entity identities and attach source IDs, counts and dates to relationships.
- [ ] Implement weighted traversal, skill co-occurrence statistics and related occupation discovery.
- [ ] Integrate graph retrieval into the assistant and compare against vector-only retrieval on relationship questions.
- [ ] Distinguish skill co-occurrence from causality or observed career transitions; avoid unsupported transition claims.
- [ ] Consider GNN link prediction only after establishing a conventional graph baseline and a valid task.

**Exit gate:** graph queries add demonstrable, grounded relationship information; document where graph retrieval does or does not help.

## Phase 10 — Personalized career and skill optimization

Given a user's confirmed skills, target roles and learning budget, select missing skills that maximize the number or relevance-weighted value of jobs whose modeled skill requirements are satisfied.

Let `x_i` indicate learning skill i, `y_j` indicate satisfying job j's modeled missing skills, `c_i` be estimated learning cost, `B` be the budget and `M_j` the missing skills for job j.

```text
maximize sum_j w_j y_j
subject to:
    sum_i c_i x_i <= B
    y_j <= x_i   for every i in M_j
    x_i, y_j in {0, 1}
```

With nonnegative job weights, maximizing the objective encourages y_j to be 1 when possible. Use explicit equivalence constraints if exact eligibility indicators are needed independent of the objective.

- [ ] Extract and normalize resume skills; allow user correction.
- [ ] Separate required and preferred skills, non-skill eligibility requirements and unknowns.
- [ ] Implement solver and compare with brute force on small cases and simple greedy baselines.
- [ ] Let users adjust costs, priorities and learning budget. Treat learning times as assumptions, not facts.
- [ ] Show supporting postings and explain that skill matches do not guarantee qualification, interviews or employment.

**Exit gate:** validated optimization results and transparent, evidence-backed skill plans.

## Phase 11 — Production and reliability

- [ ] Implement model/index versioning, incremental refresh, monitoring, rollback, backups and graceful failure.
- [ ] Add rate limits, caching, API budget controls, read-only data permissions and abuse protection.
- [ ] Minimize resume data retention; obtain consent before persistent storage and prevent cross-user leakage.
- [ ] Test normal and adversarial queries, concurrent traffic, indexing failures and provider outages.
- [ ] Document hardware, workload, observation window and actual cost/latency measurements.
- [ ] Deploy incrementally after review; monitor real-world performance and user feedback.
- [ ] Publish architecture documentation, experiment report, reproducible benchmark instructions and end-to-end demo.

### Proposed acceptance targets (not achieved results)

| Metric | Target |
|---|---|
| Usable index coverage | >=95% |
| Index freshness | Within 1 hour of successful scraping |
| Retrieval P95 | <1 second, excluding generation |
| Ordinary AI response P95 | <15 seconds |
| Graph loading | <2 seconds after data retrieval on benchmark hardware |
| Citation IDs resolve | 100% |
| Sampled factual claims supported | >=95% |
| Deterministic statistical tests | 100% correct |
| Normal-operation request failure rate | <1% |
| Resume persistence | Only with user consent |
| API cost | Measured, capped and documented |

## Release sequence and indicative schedule

A rough ten-week part-time plan, subject to access, annotation effort, compute and university commitments:

| Weeks | Milestones |
|---|---|
| 1–2 | Audit, normalization, semantic search, initial benchmark |
| 2–4 | Hybrid retrieval, reranking, frozen evaluation, RAG |
| 4–5 | Controlled analytical tools |
| 5–6 | Three.js graph and initial production hardening |
| 6–8 | Fine-tuning, ablations and evaluation |
| 8–9 | Knowledge graph and GraphRAG |
| 9–10 | Career optimization and final production validation |

Release V1 semantic search; V2 evaluated hybrid retrieval; V3 cited RAG; V4 analytical tools and graph; V5 domain-trained encoder; V6 GraphRAG and career optimization. Production hardening runs throughout.

## Current Codex task — evaluation and reranking (copyable prompt)

Read this roadmap and inspect the existing repository and evaluation artifacts. We have a frozen snapshot of 21,713 postings, local keyword and semantic indexes, hybrid search with filters, an 18-query evaluation with pending relevance judgments, and an existing 3D Job Network. Verify these claims against accessible artifacts and do not duplicate existing functionality.

1. Locate the relevance review file. Explain the labeling procedure and provide a lightweight annotation workflow if needed. Deduplicate candidates, hide retrieval method and rank, show query and relevant job text, allow grades 0–3 and save progress incrementally. Never fabricate human labels. Keep AI suggestions separate.
2. Verify metrics and judgment coverage. Compare keyword, semantic and hybrid retrieval against the same frozen corpus and queries. Report NDCG@10, Precision@10, MRR@10, Recall@10 against known positives, filter accuracy and p50/p95 latency. If labels are incomplete, report what is missing rather than claiming quality scores are final.
3. Implement an optional lightweight pretrained cross-encoder reranker if not already present. Benchmark candidate counts, batching, CPU latency and memory. Add any new candidates to the review pool. Compare with the existing methods only after judgments are available.
4. Prepare a benchmark of about 200 queries with separate development, validation and held-out sets. Preserve snapshot IDs and prevent duplicate leakage. Do not use the held-out set for tuning.
5. Inspect the existing graph and document whether it uses semantic embeddings, how edges are computed and how it can reuse retrieval and a versioned 3D projection. Avoid unrelated frontend changes.
6. Report the exact files, commands, tests, measured results, limitations, and manual work I need to complete. Update the progress section of this roadmap using verified evidence.

Do not fine-tune yet, implement the full RAG assistant, modify production data, commit, push or deploy without approval. Preserve the frozen snapshot and existing functionality. Implement and validate what can be done locally; distinguish working code from measured quality. After evaluation and reranking, proceed to a minimal citation-grounded Gemini RAG assistant, then controlled analytical tools and model training as separate tasks.

## Release gates and scope

- **MVP:** evaluated baseline retrieval, Gemini generation with verified citations, appropriate abstention, and a working interface. Reranking is optional if it does not improve the measured tradeoff.
- **Core ML portfolio release:** MVP plus controlled statistical tools, embedding-based 3D visualization, reproducible domain-specific encoder fine-tuning, independent held-out comparison against pretrained and keyword baselines, error analysis and model card. An unfavorable training result is acceptable if honestly reported; do not deploy a worse model merely to claim custom ML.
- **Full roadmap:** core release plus GraphRAG, career optimization and production validation. A GNN and generative LLM training are not required. Optional cross-encoder fine-tuning is a separate experiment.

The schedule above is illustrative, not a deadline. For the core release, roughly 80–130 additional hands-on hours is a preliminary planning range, with manual labeling and debugging the biggest uncertainties. GraphRAG and optimization require additional effort. Actual effort depends on repository state, data quality, available compute and how much evaluation is done manually.

## Final definition of done

A real user can ask a complex career question, receive cited and numerically correct evidence, explore related jobs in 3D, compare confirmed resume skills against actual requirements and receive an optimized skill plan. The production system updates incrementally, handles failures, respects privacy and has measured latency and cost.

The technical portfolio includes a reproducible domain-specific model training experiment, independently evaluated retrieval baselines, leakage controls, ablation studies, RAG grounding tests, graph evaluation, optimization validation, architecture documentation and a live or recorded end-to-end demonstration. Recruiter claims must use measured results only. Do not add models or services merely to increase apparent complexity.

## Scope and assumptions

This roadmap is a proposed design, not a report of completed implementation. The current repository and production database were not independently inspected for this revision; progress is based on the supplied Codex report. Stack choices, numerical targets, training sizes and schedule are starting points to validate. The reported corpus size and visitor count are historical user-provided figures. Unchecked tasks are acceptance checks, not verified as unfinished; reconcile them with repository evidence before implementation. Revise this document as experiments and repository inspection establish facts.
