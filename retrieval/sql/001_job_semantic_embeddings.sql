-- REVIEW ONLY. Never run this against production without explicit approval.
-- pgvector 0.8.0 is available on the current PostgreSQL server but not enabled.
-- No existing table is altered, and the exact cosine scan needs no ANN index at 21.5k rows.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS job_semantic_embeddings (
    job_id BIGINT NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    model_id TEXT NOT NULL,
    preprocess_version TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    dimensions SMALLINT NOT NULL CHECK (dimensions = 384),
    embedding vector(384) NOT NULL,
    embedded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, model_id, preprocess_version)
);
CREATE INDEX IF NOT EXISTS job_semantic_embeddings_model_idx
    ON job_semantic_embeddings (model_id, preprocess_version);
COMMIT;

-- Future exact nearest-neighbour query, with metadata filters applied before ranking:
-- SELECT p.id, p.title, p.company, 1 - (e.embedding <=> %(query_vector)s::vector) AS score
-- FROM job_semantic_embeddings e JOIN postings p ON p.id = e.job_id
-- WHERE e.model_id = %(model_id)s AND e.preprocess_version = %(preprocess_version)s
--   AND (%(category)s IS NULL OR p.job_category = %(category)s)
--   AND (%(location)s IS NULL OR p.location ILIKE '%%' || %(location)s || '%%')
-- ORDER BY e.embedding <=> %(query_vector)s::vector LIMIT %(limit)s;
