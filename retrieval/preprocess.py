"""Deterministic, versioned job text preparation for embedding and training."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Mapping
import json
import re
import unicodedata

from api.job_retrieval import normalize_skill


PREPROCESS_VERSION = "job-text-v2"
RECORD_VERSION = "job-document-v1"
MAX_EMBED_CHARS = 2200
_BOILERPLATE = re.compile(
    r"equal opportunity|affirmative action|all qualified applicants|"
    r"accommodation|privacy policy|compensation range|salary range|"
    r"benefits package|apply now|application process|"
    r"diversity and inclusion|about (?:the )?company",
    re.I,
)


def _clean(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()).strip()


def _date(value: date | str | None) -> str | None:
    return value.isoformat() if isinstance(value, date) else value


@dataclass(frozen=True)
class JobDocument:
    """Source fields stay intact; retrieval text and hashes are derived fields."""

    job_id: int
    title: str
    company: str | None
    location: str | None
    category: str | None
    posting_url: str | None
    date_posted: str | None
    date_scraped: str | None
    raw_description: str
    requirements: tuple[str, ...]
    nice_to_haves: tuple[str, ...]
    responsibilities: str | None
    skills: tuple[str, ...]
    normalized_skills: tuple[str, ...]
    salary_min: float | None
    salary_max: float | None
    salary_type: str | None
    search_text: str
    content_hash: str
    source_hash: str
    preprocess_version: str = PREPROCESS_VERSION
    record_version: str = RECORD_VERSION


def prepare_job(row: Mapping) -> JobDocument:
    title = _clean(row.get("title"))
    raw_description = row.get("description") or ""
    requirements = tuple(row.get("requirements") or ())
    nice_to_haves = tuple(row.get("nice_to_haves") or ())
    responsibilities = row.get("responsibilities")
    skills = tuple(row.get("skills") or ())
    canonical_skills = tuple(sorted({normalize_skill(skill) for skill in skills if normalize_skill(skill)}))

    # Keep source text verbatim in the record. Only the model input is cleaned.
    # Scrapers often return one enormous line. Split at sentence boundaries too,
    # so one legal disclaimer does not erase the whole description.
    source_lines = [piece.strip() for line in _clean(raw_description).splitlines()
                    for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)]
    company = _clean(row.get("company")).casefold()
    seen = set()
    useful_lines = []
    for line in source_lines:
        folded = line.casefold()
        if (not line or folded in seen or _BOILERPLATE.search(line)
                or (len(company) >= 5 and folded == company)):
            continue
        seen.add(folded)
        useful_lines.append(line)
    parts = [f"Role: {title}"]
    if responsibilities:
        parts.append(f"Responsibilities: {_clean(responsibilities)}")
    if requirements:
        parts.append("Requirements: " + "; ".join(_clean(value) for value in requirements))
    if skills:
        parts.append("Technical skills: " + ", ".join(sorted({_clean(skill).casefold() for skill in skills})))
    parts.append("Description: " + "\n".join(useful_lines))
    search_text = "\n".join(parts)[:MAX_EMBED_CHARS]
    content_hash = sha256(f"{PREPROCESS_VERSION}\n{search_text}".encode("utf-8")).hexdigest()
    source_hash = sha256(json.dumps(
        {key: row.get(key) for key in ("id", "title", "company", "location", "job_category",
                                        "posting_url", "date_posted", "date_scraped", "description",
                                        "requirements", "nice_to_haves", "responsibilities", "skills",
                                        "salary_min", "salary_max", "salary_type")},
        sort_keys=True, ensure_ascii=False, default=str,
    ).encode("utf-8")).hexdigest()
    return JobDocument(
        job_id=int(row["id"]), title=title, company=row.get("company"),
        location=row.get("location"), category=row.get("job_category"),
        posting_url=row.get("posting_url"), date_posted=_date(row.get("date_posted")),
        date_scraped=_date(row.get("date_scraped")), raw_description=raw_description,
        requirements=requirements, nice_to_haves=nice_to_haves,
        responsibilities=responsibilities, skills=skills, normalized_skills=canonical_skills,
        salary_min=float(row["salary_min"]) if row.get("salary_min") is not None else None,
        salary_max=float(row["salary_max"]) if row.get("salary_max") is not None else None,
        salary_type=row.get("salary_type"), search_text=search_text,
        content_hash=content_hash, source_hash=source_hash,
    )
