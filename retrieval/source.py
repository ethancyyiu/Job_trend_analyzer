"""Read-only access to the existing PostgreSQL posting catalog."""

from __future__ import annotations

import os
import logging
import json
from collections.abc import Iterator
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

from retrieval.preprocess import JobDocument, prepare_job


logger = logging.getLogger(__name__)
_COLUMNS = """id, title, company, location, job_category, posting_url,
             date_posted, date_scraped, description, requirements,
             nice_to_haves, responsibilities, skills, salary_min,
             salary_max, salary_type"""


def _connect():
    load_dotenv()
    if not os.getenv("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL is required for the read-only catalog source")
    try:
        connection = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=5)
    except psycopg2.Error:
        logger.exception("Cannot open read-only posting source")
        raise
    connection.set_session(readonly=True, autocommit=True)
    return connection


def read_jobs(*, limit: int | None = None, canada_only: bool = False,
              max_id: int | None = None, batch_size: int = 500) -> Iterator[list[JobDocument]]:
    """Stream by primary key; never issue DDL or writes against the source DB."""
    if batch_size < 1 or (limit is not None and limit < 1):
        raise ValueError("batch_size and limit must be positive")
    connection = _connect()
    last_id, yielded = 0, 0
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            while limit is None or yielded < limit:
                size = min(batch_size, limit - yielded) if limit is not None else batch_size
                cursor.execute(
                    f"SELECT {_COLUMNS} FROM postings WHERE id > %s "
                    "AND (%s = FALSE OR location ILIKE '%%Canada%%') "
                    "AND (%s IS NULL OR id <= %s) ORDER BY id LIMIT %s",
                    (last_id, canada_only, max_id, max_id, size),
                )
                rows = cursor.fetchall()
                if not rows:
                    break
                last_id = rows[-1]["id"]
                yielded += len(rows)
                try:
                    yield [prepare_job(row) for row in rows]
                except Exception:
                    logger.exception("Failed to prepare posting batch ending at ID %s", last_id)
                    raise
    finally:
        connection.close()


def read_job_ids(ids: list[int]) -> list[JobDocument]:
    if not ids:
        return []
    connection = _connect()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(f"SELECT {_COLUMNS} FROM postings WHERE id = ANY(%s) ORDER BY id", (ids,))
            return [prepare_job(row) for row in cursor.fetchall()]
    finally:
        connection.close()


def read_balanced_sample(*, per_category: int = 60, canada_only: bool = True,
                         max_id: int | None = None) -> list[JobDocument]:
    """Deterministic development pool: newest IDs within each stored category."""
    connection = _connect()
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                f"""SELECT {_COLUMNS} FROM (
                    SELECT {_COLUMNS}, ROW_NUMBER() OVER (
                        PARTITION BY COALESCE(job_category, 'others') ORDER BY id DESC
                    ) AS rn FROM postings
                    WHERE (%s = FALSE OR location ILIKE '%%Canada%%')
                      AND (%s IS NULL OR id <= %s)
                ) sample WHERE rn <= %s ORDER BY id""",
                (canada_only, max_id, max_id, per_category),
            )
            return [prepare_job(row) for row in cursor.fetchall()]
    finally:
        connection.close()


def read_snapshot(path: Path, *, batch_size: int = 500) -> Iterator[list[JobDocument]]:
    """Read an immutable, source-preserving export without querying PostgreSQL."""
    manifest = json.loads(path.with_suffix(path.suffix + ".manifest.json").read_text(encoding="utf-8"))
    count = 0
    with path.open(encoding="utf-8") as source:
        batch = []
        for line in source:
            row = json.loads(line)
            if (row["record_version"] != manifest["record_version"] or
                    row["preprocess_version"] != manifest["preprocess_version"]):
                raise ValueError("Snapshot record version differs from its manifest")
            for key in ("requirements", "nice_to_haves", "skills", "normalized_skills"):
                row[key] = tuple(row[key])
            batch.append(JobDocument(**row))
            count += 1
            if len(batch) >= batch_size:
                yield batch
                batch = []
        if batch:
            yield batch
    if count != manifest["records"]:
        raise ValueError(f"Snapshot has {count} records; manifest declares {manifest['records']}")
