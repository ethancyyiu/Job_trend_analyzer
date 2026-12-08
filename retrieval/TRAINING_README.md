# Encoder training preparation (offline)

This is a **weak-label candidate workflow**, not a trained model or a relevance
benchmark. It reads the frozen 21,713-posting snapshot and existing BGE cache.
The 411 human evaluation judgments and all evaluation query files stay separate.
No training starts without an explicit `--train` flag and enough individually
approved triplets.

## Prepare, inspect, review

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m retrieval.training_data --examples 30 --output .retrieval-cache\training-preparation.json
.\.venv\Scripts\python.exe -m retrieval.review_training --dataset .retrieval-cache\training-preparation.json --sample 30
# Open http://127.0.0.1:8766/
.\.venv\Scripts\python.exe -m retrieval.train_encoder --dataset .retrieval-cache\training-preparation.json
```

The review page shows the synthetic query, positive and proposed hard-negative
jobs, role-specific mined task sentences, company, location, extracted skills, responsibilities, requirements
and a description excerpt. Approve only when the query genuinely fits the
positive and the negative would mislead a user. Reject mistakes; mark unclear
cases uncertain. Decisions save after every click to the separate ignored
`.retrieval-cache/training-review.json`. This is **not** the 0–3 relevance
evaluation interface or its label file. The last command is a read-only dry
run that reports how many approved train and validation triplets are available.

After reviewing the pilot and improving any recurring failures, generate a
versioned 2,000–5,000-candidate file. For example, request 3,000 and use
new dataset and review filenames:

```powershell
.\.venv\Scripts\python.exe -m retrieval.training_data --examples 3000 --output .retrieval-cache\triplets-v1.json
.\.venv\Scripts\python.exe -m retrieval.review_training --dataset .retrieval-cache\triplets-v1.json --review .retrieval-cache\triplets-v1-review.json --sample 100
.\.venv\Scripts\python.exe -m retrieval.train_encoder --dataset .retrieval-cache\triplets-v1.json --review .retrieval-cache\triplets-v1-review.json
```

Use `--sample 0` to display all examples. Review against the exact generated
file; regeneration invalidates the review because its file hash changes.
Mining thousands of examples requires thousands of CPU BGE query encodings,
so schedule it deliberately. The target is candidate count, not guaranteed
accepted count. Two thousand total candidates cannot meet the default
2,000-approved-**train** threshold when 15% are reserved for validation;
generate a larger pool or explicitly lower `--min-approved` for a pilot.
The current rules found 6,771 eligible postings. The 30-item pilot skipped 33
attempted anchors without a safe contrast among the top 150. Consequently,
3,000 candidates are a target to measure, while 5,000 is not guaranteed by
the present templates and reuse cap. Inspect the new file's `generation`
counts, role mix and a stratified review sample before expanding it. Add
better source-grounded query types or contrast rules only after reviewing
failure patterns; do not turn the current proposals into training labels.

## Label sources and leakage controls

- The synthetic positive is the posting from which the query was made. The
  query uses an explicit title role, extracted skill names and an action
  sentence from responsibilities or description. Both query and positive are
  weakly supervised; some source extraction may be wrong.
- The proposed negative is a high-ranked BGE result with an explicitly
  contrasting title role and a role-specific task sentence in the **same temporal partition**. It is a
  *candidate* negative, never an automatic irrelevant judgment. Mixed-role
  jobs and adjacent duties can still make it relevant. Human triplet review
  is required before training.
- Normalized exact descriptions are grouped across the corpus. Canonical URL
  matches and near-duplicate five-word shingle Jaccard >=0.85 are checked
  within exact company/title blocks. This is deliberately
  conservative and misses some reposts with changed titles, companies or
  heavily edited text. It must be manually audited before a final benchmark.
- Groups are split by posting date: roughly 70% train, 15% validation and
  15% test by group count. Groups spanning a date boundary are quarantined;
  the test partition is never used to generate training examples. Date is
  `date_posted`, not a verified first-seen date.
- All existing evaluation query texts, known evaluation candidate IDs and
  human-judged IDs are read but never modified. Their duplicate groups are
  excluded from training. Missing expected benchmark files stop generation.
  Exact query-string collisions are rejected. Semantic overlap with the
  provisional template-generated 200-query benchmark remains possible, and
  future candidate pools must be added to the protection list before training.
- The generated JSON records snapshot SHA-256, manifest, BGE model revision,
  preprocessing version, seed, grouping rule, protected artifacts, split
  cutoffs and source IDs. The review file is separate and tied to the dataset
  hash. The training script rechecks snapshot bytes, protected IDs, duplicate
  group partitions and review identity.

## Audit and cohort interpretation

The frozen snapshot contains 21,713 records, including 5,918 stored as
software engineer, 4,053 data engineer, 2,960 machine learning engineer,
2,876 data analyst, 2,636 data scientist and 3,270 other. The conservative
duplicate grouping found 1,039 multi-posting groups and 1,394 extra records.
These are **potential equivalents**, not a validated unique-job total.
Of those groups, 593 span at least seven posting-date days and 221 span at
least 30 days, suggesting reposts or changed postings; dates and grouping
still need spot review. The largest group has 14 records.
Descriptions are nonempty, but 86 are shorter than 200 characters. Extracted
skills exist for 20,098 postings, separately extracted responsibilities for
1,186, requirements for 1,238, source URLs for 7,270 and posting dates for
all 21,713. Weak role detection from titles leaves 11,738 unclassified or
ambiguous; it is unsuitable as a gold occupation label.

The backend Python example filters for `backend` **in the title** and an
internship marker **in the title**. That yields 18 postings; 10 have Python in
the extracted skill array. A broader software-category internship filter
finds 515 postings and 270 Python skill-array matches, but includes frontend,
full-stack and unrelated software jobs. Among software-category internships
whose titles omit `backend`, 131 mention `backend`, `back-end` or `REST API`
in the description, and 58 of those have Python in the skill array. These
are candidates for role review, **not** an alternate backend denominator.
The current statistic is accurate for its strict title-defined cohort but
does not answer a broader "backend-like internship" question.

The bounded preparation experiment produced 30 unreviewed triplets: 26 train
and 4 validation, across seven title-role buckets. Their BGE proposed-negative
cosines ranged 0.705–0.824 (median 0.771). Thirty-three attempted anchors had no
contrasting-role candidate in the top 150 and were skipped. Spot inspection
found stronger task sentences than the initial draft, but also ambiguous
data-scientist/analyst and security/ML contrasts. **Approved triplets: 0.**
These scores measure mining similarity, not relevance or model quality.
The 30 candidates use only 24 distinct negative postings; three negatives
repeat. Several snippets describe qualifications or employer messaging rather
than duties, hybrid titles blur role boundaries, and five query strings
contain non-ASCII text that the English-only BGE model may handle unevenly.
These are systematic review flags, **not** human approval or rejection labels.
Future generation now filters common qualification introductions and caps each
negative job's reuse at two. The existing 30-item file remains unchanged while
it is being annotated. Whether these changes improve label quality is still
unmeasured.

## Training gate and resources

The training script uses pinned BGE-small, cosine TripletLoss, configurable
seed, batch size, margin, learning rate and one to three epochs. It saves
epoch checkpoints, a final model and a local JSON experiment log. It accepts
only individually approved training triplets and requires at least 2,000 by
default plus approved validation examples. Do not train on the test split or
on the separate 411 relevance judgments. Install the extra dependencies from
`requirements-training.txt` in a suitable GPU environment only when ready.
Before any `--train` run, the script recomputes duplicate groups and temporal
partitions from the frozen snapshot and rejects newly protected examples.

BGE-small has 33.4M parameters according to its
[model card](https://huggingface.co/BAAI/bge-small-en-v1.5). The parameter
weights alone are about 134 MB in float32; gradients, Adam states, token
activations and three sequences per triplet dominate training memory. Start
with **8–16 GB GPU memory at batch 4–8**; 24 GB is a safer starting choice
for batch 16 at up to 512 tokens. These are planning estimates, not measured
peak VRAM. At 2,000–5,000 approved train triplets, two epochs correspond to
about 250–625 optimizer steps at batch 16, or 500–1,250 at batch 8.
Budget **roughly 30 minutes to 3 hours** for a first GPU run including setup
and evaluation; this is a planning range, **not a measured duration**. A
100-step pilot must replace it before selecting compute.

On this local CPU-only machine, a separate one-query check measured 12.23 s
to load the pinned model, 72 ms for one query embedding after load, and
500.6 MB process RSS. That is inference, not a training-speed or VRAM test.

[Colab free](https://research.google.com/colaboratory/faq.html) can provide a
GPU without payment, but availability and runtime are not guaranteed.
[Runpod RTX 4090](https://www.runpod.io/gpu-models/rtx-4090) has 24 GB and
advertises about $0.34/hour community or $0.74/hour secure capacity; live
availability, storage and prices need checking before any paid run. No GPU
resource was rented or purchased here.

Once a new 3,000–5,000-candidate dataset has at least 2,000 individually
approved **train** examples and approved validation examples, the first
experiment command for **your terminal** is:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-training.txt
.\.venv\Scripts\python.exe -m retrieval.train_encoder --dataset .retrieval-cache\triplets-v1.json --review .retrieval-cache\triplets-v1-review.json --output .retrieval-cache\encoder-bge-v1-seed17 --model bge-small --seed 17 --epochs 2 --batch-size 8 --min-approved 2000 --train
```

Use a GPU-enabled environment for that run. The command saves epoch
checkpoints, a final model and `experiment.json`, including a content-derived
model ID for safe reindexing. It has **not** been run here.

Before training: inspect duplicate groups and a stratified weak-triplet
sample; improve poor query templates or role contrasts; produce enough
individually approved train and validation triplets; freeze partitions and
contamination exclusions; install the GPU environment; run a short
memory/time pilot. The 411 independent evaluation judgments can continue in
parallel, but must be completed before claiming a measured retrieval gain.
Then compare the fine-tuned index with pretrained BGE on the untouched
held-out judgments.
