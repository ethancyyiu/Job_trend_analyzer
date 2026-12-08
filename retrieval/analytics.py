"""Deterministic posting statistics over an immutable local catalog."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date
from statistics import median
import re

from analysis.skill_extractor import extract_skills
from api.job_retrieval import normalize_skill
from retrieval.preprocess import JobDocument


ROLE_PATTERNS = {
    "backend": r"\bback[ -]?end\b",
    "frontend": r"\bfront[ -]?end\b",
    "data science": r"\bdata scien(?:ce|tist|tists)\b",
    "data engineer": r"\bdata engineer(?:ing)?\b",
    "data analyst": r"\bdata analyst\b",
    "software engineer": r"\bsoftware (?:engineer|developer)\b",
    "machine learning": r"\bmachine learning\b|\bml engineer\b",
    "security": r"\b(?:security|cybersecurity)\b",
}
INTERNSHIP = re.compile(r"\b(?:intern(?:ship)?|co[ -]?op|student)\b", re.I)
COMMON_LIMITATIONS = [
    "Counts describe observed postings, not hires or job openings filled.",
    "Skill arrays are extracted and can miss mentions or include false positives.",
    "Duplicate or reposted jobs may inflate counts; this snapshot is not deduplicated.",
]


@dataclass(frozen=True)
class QueryFilters:
    role: str | None = None
    location: str | None = None
    internship_only: bool = False
    posted_after: str | None = None
    posted_before: str | None = None

    def __post_init__(self):
        if self.role is not None and self.role not in ROLE_PATTERNS:
            raise ValueError(f"Unsupported role filter: {self.role}")
        if self.location is not None and (not self.location.strip() or len(self.location) > 80):
            raise ValueError("Location filter must be 1–80 characters")
        for value in (self.posted_after, self.posted_before):
            if value is not None:
                date.fromisoformat(value)
        if self.posted_after and self.posted_before and self.posted_after > self.posted_before:
            raise ValueError("Start date must not follow end date")


def select_jobs(jobs: list[JobDocument], filters: QueryFilters) -> list[JobDocument]:
    role = re.compile(ROLE_PATTERNS[filters.role], re.I) if filters.role else None
    location = filters.location.casefold() if filters.location else None
    return [job for job in jobs
            if (role is None or role.search(job.title))
            and (location is None or location in (job.location or "").casefold())
            and (not filters.internship_only or INTERNSHIP.search(job.title))
            and (filters.posted_after is None or
                 (job.date_posted is not None and job.date_posted >= filters.posted_after))
            and (filters.posted_before is None or
                 (job.date_posted is not None and job.date_posted <= filters.posted_before))]


def _metadata(cohort: list[JobDocument], filters: QueryFilters, *, denominator: int | None = None,
              limitations: list[str] = ()) -> dict:
    dates = [job.date_posted for job in cohort if job.date_posted]
    return {"sample_size": len(cohort), "denominator": len(cohort) if denominator is None else denominator,
            "date_range": {"start": min(dates) if dates else None,
                           "end": max(dates) if dates else None,
                           "missing_posting_dates": len(cohort) - len(dates)},
            "filters": asdict(filters),
            "limitations": [*COMMON_LIMITATIONS, *limitations]}


def skill_demand(jobs: list[JobDocument], filters: QueryFilters,
                 *, skill: str | None = None, limit: int = 10) -> dict:
    cohort = select_jobs(jobs, filters)
    counts: Counter[str] = Counter()
    for job in cohort:
        counts.update(set(job.normalized_skills) - {"c", "r"})
    missing = sum(not job.normalized_skills for job in cohort)
    key = normalize_skill(skill) if skill else None
    result = {"tool": "skill_demand", **_metadata(cohort, filters,
              limitations=[f"{missing} posting{'s have' if missing != 1 else ' has'} no extracted skills."])}
    if key:
        count = counts[key]
        result.update({"skill": key, "postings_with_skill": count,
                       "percentage": round(100 * count / len(cohort), 2) if cohort else None})
    else:
        result["top_skills"] = [{"skill": name, "posting_count": count,
                                 "percentage": round(100 * count / len(cohort), 2)}
                                for name, count in counts.most_common(limit)] if cohort else []
    return result


def job_counts(jobs: list[JobDocument], filters: QueryFilters,
               *, group_by: str = "role", limit: int = 10) -> dict:
    if group_by not in ("role", "location", "month"):
        raise ValueError("group_by must be role, location, or month")
    cohort = select_jobs(jobs, filters)
    key = {"role": lambda job: job.category or "unknown",
           "location": lambda job: job.location or "unknown",
           "month": lambda job: job.date_posted[:7] if job.date_posted else "unknown"}[group_by]
    counts = Counter(key(job) for job in cohort)
    return {"tool": "job_counts", **_metadata(cohort, filters), "group_by": group_by,
            "counts": [{"value": value, "posting_count": count}
                       for value, count in counts.most_common(limit)]}


def role_comparison(jobs: list[JobDocument], filters: QueryFilters,
                    role_a: str, role_b: str) -> dict:
    left_filters = replace(filters, role=role_a)
    right_filters = replace(filters, role=role_b)
    left = skill_demand(jobs, left_filters, limit=5)
    right = skill_demand(jobs, right_filters, limit=5)
    left_ids = {job.job_id for job in select_jobs(jobs, left_filters)}
    right_ids = {job.job_id for job in select_jobs(jobs, right_filters)}
    union = [job for job in jobs if job.job_id in left_ids | right_ids]
    return {"tool": "role_comparison", **_metadata(union, filters),
            "roles": {role_a: left, role_b: right},
            "overlap_postings": len(left_ids & right_ids),
            "counting_convention": "Top-level sample is distinct postings across both roles; each role has its own denominator."}


def salary_statistics(jobs: list[JobDocument], filters: QueryFilters) -> dict:
    cohort = select_jobs(jobs, filters)
    by_type: dict[str, list[JobDocument]] = defaultdict(list)
    for job in cohort:
        if job.salary_type in ("yearly", "hourly") and job.salary_min is not None and job.salary_max is not None:
            by_type[job.salary_type].append(job)
    return {"tool": "salary_statistics", **_metadata(cohort, filters,
            limitations=["Only postings with both salary bounds and a known pay period enter medians.",
                         "Hourly and yearly pay are reported separately without conversion.",
                         "Source salary ranges are not independently verified; min and max medians are calculated separately."]),
            "salary_coverage": sum(map(len, by_type.values())),
            "missing_or_incomplete_salary": len(cohort) - sum(map(len, by_type.values())),
            "by_type": {kind: {"sample_size": len(rows),
                               "median_min": median(job.salary_min for job in rows),
                               "median_max": median(job.salary_max for job in rows)}
                        for kind, rows in sorted(by_type.items())}}


def historical_skill_trends(jobs: list[JobDocument], filters: QueryFilters, skill: str) -> dict:
    cohort = select_jobs(jobs, filters)
    key = normalize_skill(skill)
    months: dict[str, list[JobDocument]] = defaultdict(list)
    for job in cohort:
        if job.date_posted:
            months[job.date_posted[:7]].append(job)
    return {"tool": "historical_skill_trends", **_metadata(cohort, filters,
            limitations=["Trend months use posting dates; rows without a posting date are excluded.",
                         "A changing scrape mix can affect observed frequencies."]),
            "skill": key,
            "months": [{"month": month, "postings": len(rows),
                        "postings_with_skill": sum(key in job.normalized_skills for job in rows),
                        "percentage": round(100 * sum(key in job.normalized_skills for job in rows) / len(rows), 2)}
                       for month, rows in sorted(months.items())]}


def resume_skill_gap(jobs: list[JobDocument], filters: QueryFilters, resume_text: str) -> dict:
    if not resume_text.strip() or len(resume_text) > 200_000:
        raise ValueError("Resume text must be nonempty and at most 200,000 characters")
    present = {normalize_skill(skill) for skill in extract_skills(resume_text)} - {"c", "r"}
    demand = skill_demand(jobs, filters, limit=100)
    missing = [entry for entry in demand["top_skills"] if entry["skill"] not in present]
    return {"tool": "resume_skill_gap", **_metadata(select_jobs(jobs, filters), filters,
            limitations=["A keyword scan of resume text cannot establish actual proficiency or eligibility."]),
            "resume_skills": sorted(present), "top_missing_skills": missing[:10]}
