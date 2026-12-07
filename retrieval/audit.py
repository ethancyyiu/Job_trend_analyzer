"""Reproduce posting-quality aggregates with a read-only PostgreSQL session."""

from __future__ import annotations

import json

from psycopg2.extras import RealDictCursor

from retrieval.source import _connect


QUERIES = {
    "coverage": """
        SELECT COUNT(*) AS records, MAX(id) AS max_id,
          COUNT(DISTINCT (lower(btrim(title)), lower(btrim(company)), lower(btrim(location)))) AS distinct_normalized_postings,
          COUNT(*) FILTER (WHERE description IS NULL OR btrim(description) = '') AS missing_descriptions,
          COUNT(*) FILTER (WHERE length(btrim(description)) < 200) AS descriptions_under_200_chars,
          COUNT(*) FILTER (WHERE length(btrim(description)) >= 500) AS descriptions_at_least_500_chars,
          COUNT(DISTINCT description) AS distinct_exact_descriptions,
          COUNT(*) FILTER (WHERE cardinality(skills) > 0) AS with_skills,
          COUNT(*) FILTER (WHERE cardinality(skills) = 0 OR skills IS NULL) AS without_skills,
          COUNT(*) FILTER (WHERE cardinality(skills) = 0 AND length(btrim(description)) >= 500) AS long_description_without_skills,
          AVG(cardinality(skills)) AS average_skill_count,
          COUNT(*) FILTER (WHERE cardinality(requirements) > 0) AS with_requirements,
          COUNT(*) FILTER (WHERE cardinality(nice_to_haves) > 0) AS with_nice_to_haves,
          COUNT(*) FILTER (WHERE responsibilities IS NOT NULL AND btrim(responsibilities) <> '') AS with_responsibilities,
          COUNT(*) FILTER (WHERE salary_min IS NOT NULL OR salary_max IS NOT NULL) AS with_salary,
          COUNT(*) FILTER (WHERE posting_url IS NOT NULL AND btrim(posting_url) <> '') AS with_source_url,
          COUNT(*) FILTER (WHERE location ILIKE '%%Canada%%') AS location_mentions_canada,
          MIN(date_posted) AS first_posted, MAX(date_posted) AS last_posted,
          MIN(date_scraped) AS first_scraped, MAX(date_scraped) AS last_scraped
        FROM postings
    """,
    "description_length": """
        SELECT percentile_cont(ARRAY[0.1, 0.5, 0.9]) WITHIN GROUP
          (ORDER BY length(description)) AS p10_p50_p90,
          MAX(length(description)) AS maximum
        FROM postings WHERE description IS NOT NULL AND btrim(description) <> ''
    """,
    "categories": """
        SELECT job_category, COUNT(*) AS count FROM postings
        GROUP BY job_category ORDER BY count DESC
    """,
    "top_titles": """
        SELECT title, COUNT(*) AS count FROM postings
        GROUP BY title ORDER BY count DESC LIMIT 20
    """,
    "top_skills": """
        SELECT lower(btrim(skill)) AS skill, COUNT(*) AS count FROM postings,
          LATERAL unnest(skills) AS skill
        GROUP BY lower(btrim(skill)) ORDER BY count DESC LIMIT 20
    """,
    "posted_years": """
        SELECT EXTRACT(YEAR FROM date_posted)::int AS year, COUNT(*) AS count
        FROM postings GROUP BY 1 ORDER BY 1
    """,
    "duplicate_description_groups": """
        SELECT COUNT(*) AS groups, COALESCE(SUM(count - 1), 0) AS extra_records,
          COALESCE(MAX(count), 0) AS largest_group
        FROM (SELECT COUNT(*) AS count FROM postings
              GROUP BY description HAVING COUNT(*) > 1) duplicates
    """,
}


def main() -> None:
    connection = _connect()
    result = {}
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            for name, sql in QUERIES.items():
                cursor.execute(sql)
                rows = [dict(row) for row in cursor.fetchall()]
                result[name] = rows[0] if name in {"coverage", "description_length",
                                                   "duplicate_description_groups"} else rows
    finally:
        connection.close()
    print(json.dumps(result, default=str, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
