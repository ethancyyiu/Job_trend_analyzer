"""Read-only offline retrieval, deterministic tools, and cited generation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import re
from time import perf_counter
from typing import Literal

from analysis.skill_extractor import extract_skills
from api.job_retrieval import normalize_skill
from retrieval.analytics import (QueryFilters, ROLE_PATTERNS, historical_skill_trends,
                                 job_counts, resume_skill_gap, role_comparison,
                                 salary_statistics, select_jobs, skill_demand)
from retrieval.index import SearchHit, hybrid_search, keyword_search, search
from retrieval.model import LocalEmbedder, MODELS
from retrieval.preprocess import JobDocument
from retrieval.providers import AnswerProvider
from retrieval.rerank import LocalReranker
from retrieval.store import SQLiteEmbeddingStore


Method = Literal["keyword", "semantic", "hybrid", "reranked"]
Intent = Literal["search", "skill_demand", "job_counts", "role_comparison",
                 "salary_statistics", "historical_skill_trends", "resume_skill_gap"]
LOCATIONS = ("Toronto", "Vancouver", "Montreal", "Montréal", "Calgary", "Ottawa",
             "Waterloo", "Mississauga", "Canada")


@dataclass(frozen=True)
class QuestionPlan:
    intent: Intent
    filters: QueryFilters
    skill: str | None = None
    second_role: str | None = None
    strict_skill: bool = False
    group_by: str = "role"


def plan_question(question: str) -> QuestionPlan:
    """Conservative local routing; unsupported constraints remain in query text."""
    if not question.strip() or len(question) > 2000:
        raise ValueError("Question must be 1–2,000 characters")
    lowered = question.casefold()
    matches = [(match.start(), role) for role, pattern in ROLE_PATTERNS.items()
               if (match := re.search(pattern, question, re.I))]
    roles = [role for _, role in sorted(matches)]
    location = next((name for name in LOCATIONS
                     if re.search(rf"\b(?:in|near|around)\s+{re.escape(name)}\b", question, re.I)), None)
    after = re.search(r"\b(?:since|after)\s+(\d{4}-\d{2}-\d{2})\b", question, re.I)
    before = re.search(r"\b(?:before|until)\s+(\d{4}-\d{2}-\d{2})\b", question, re.I)
    filters = QueryFilters(role=roles[0] if roles else None, location=location,
                           internship_only=bool(re.search(r"\b(?:internship|internships|intern|co[ -]?op)\b", lowered)),
                           posted_after=after.group(1) if after else None,
                           posted_before=before.group(1) if before else None)
    skills = [normalize_skill(value) for value in extract_skills(question)]
    skills = [value for value in dict.fromkeys(skills) if value not in ("c", "r")]
    skill = skills[0] if skills else None
    if "resume" in lowered and re.search(r"\b(?:gap|missing|lack)\b", lowered):
        intent: Intent = "resume_skill_gap"
    elif re.search(r"\b(?:compare|versus|vs\.?|difference between)\b", lowered) and len(roles) >= 2:
        intent = "role_comparison"
    elif re.search(r"\b(?:salary|salaries|pay|compensation)\b", lowered):
        intent = "salary_statistics"
    elif re.search(r"\b(?:trend|over time|month by month|historical)\b", lowered):
        intent = "historical_skill_trends"
    elif re.search(r"\b(?:how many|number of|count)\b", lowered):
        intent = "job_counts"
    elif re.search(r"\b(?:percentage|percent|what share|how common)\b", lowered):
        intent = "skill_demand"
    else:
        intent = "search"
    group_by = ("month" if re.search(r"\b(?:by month|monthly|by date)\b", lowered) else
                "location" if re.search(r"\b(?:by location|by city|by region)\b", lowered) else "role")
    return QuestionPlan(intent, filters, skill, roles[1] if len(roles) >= 2 else None,
                        strict_skill=bool(re.search(r"\b(?:requiring|requires|require|must know)\b", lowered)),
                        group_by=group_by)


def _numeric_tokens(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))


class OfflineRAG:
    def __init__(self, jobs: list[JobDocument], store: SQLiteEmbeddingStore,
                 provider: AnswerProvider, *, method: Method = "hybrid",
                 context_chars: int = 7000, max_jobs: int = 5,
                 reranker: LocalReranker | None = None):
        if method not in ("keyword", "semantic", "hybrid", "reranked"):
            raise ValueError("Unknown retrieval method")
        if not 1000 <= context_chars <= 20000 or not 1 <= max_jobs <= 10:
            raise ValueError("Context must be 1,000–20,000 characters and max_jobs 1–10")
        self.jobs = jobs
        self.store = store
        self.provider = provider
        self.method = method
        self.context_chars = context_chars
        self.max_jobs = max_jobs
        self.reranker = reranker or (LocalReranker() if method == "reranked" else None)
        self.embedder = LocalEmbedder(MODELS["bge-small"])

    def _retrieve(self, question: str, jobs: list[JobDocument]) -> list[SearchHit]:
        if not jobs:
            return []
        if self.method == "keyword":
            return keyword_search(question, jobs, self.store, limit=self.max_jobs)
        if self.method == "semantic":
            return search(question, jobs, self.store, self.embedder, limit=self.max_jobs)
        if self.method == "hybrid":
            return hybrid_search(question, jobs, self.store, self.embedder, limit=self.max_jobs)
        candidates = hybrid_search(question, jobs, self.store, self.embedder,
                                   limit=self.reranker.candidate_count)
        ranked, _ = self.reranker.rerank(question, candidates, limit=self.max_jobs)
        return ranked

    def _statistic(self, plan: QuestionPlan, resume_text: str | None) -> dict | None:
        filters = plan.filters
        if plan.intent == "skill_demand":
            return skill_demand(self.jobs, filters, skill=plan.skill)
        if plan.intent == "job_counts":
            return job_counts(self.jobs, filters, group_by=plan.group_by)
        if plan.intent == "role_comparison" and filters.role and plan.second_role:
            return role_comparison(self.jobs, QueryFilters(location=filters.location,
                                   internship_only=filters.internship_only,
                                   posted_after=filters.posted_after,
                                   posted_before=filters.posted_before),
                                   filters.role, plan.second_role)
        if plan.intent == "salary_statistics":
            return salary_statistics(self.jobs, filters)
        if plan.intent == "historical_skill_trends" and plan.skill:
            return historical_skill_trends(self.jobs, filters, plan.skill)
        if plan.intent == "resume_skill_gap" and resume_text:
            return resume_skill_gap(self.jobs, filters, resume_text)
        return None

    def ask(self, question: str, *, resume_text: str | None = None) -> dict:
        start = perf_counter()
        plan = plan_question(question)
        evidence = []
        statistic = None
        if plan.intent == "search":
            cohort = select_jobs(self.jobs, plan.filters)
            if plan.strict_skill and plan.skill:
                cohort = [job for job in cohort if plan.skill in job.normalized_skills]
            hits = self._retrieve(question, cohort)
            for hit in hits:
                job = hit.job
                evidence.append({"id": f"J{job.job_id}", "kind": "job",
                                 "data": {"job_id": job.job_id, "title": job.title,
                                          "company": job.company, "location": job.location,
                                          "date_posted": job.date_posted,
                                          "posting_url": job.posting_url,
                                          "description": job.search_text[:1000]}})
        else:
            statistic = self._statistic(plan, resume_text)
            if statistic and statistic["sample_size"]:
                evidence.append({"id": "S1", "kind": "statistic", "data": statistic})
        bounded = []
        for item in evidence:
            candidate = bounded + [item]
            size = len(json.dumps({"question": question, "evidence": candidate}, ensure_ascii=False))
            if size <= self.context_chars:
                bounded = candidate
        base = {"question": question, "intent": plan.intent, "filters": asdict(plan.filters),
                "comparison_roles": [plan.filters.role, plan.second_role]
                if plan.intent == "role_comparison" else None,
                "retrieval_method": self.method if plan.intent == "search" else None,
                "statistics": statistic,
                "evidence_ids": [item["id"] for item in bounded],
                "context_chars": len(json.dumps({"question": question, "evidence": bounded}, ensure_ascii=False)),
                "usage": {"model": None, "input_tokens": 0, "output_tokens": 0,
                          "paid_tier_equivalent_usd": None, "actual_charge_usd": None}}
        if not bounded:
            return {**base, "status": "insufficient_evidence", "answer": "Insufficient evidence in the selected snapshot.",
                    "citations": [], "latency_ms": round((perf_counter() - start) * 1000, 1)}
        generation = self.provider.generate(question, bounded)
        usage = {"model": generation.model, "input_tokens": generation.input_tokens,
                 "output_tokens": generation.output_tokens,
                 "paid_tier_equivalent_usd": generation.paid_tier_equivalent_usd,
                 "actual_charge_usd": 0.0 if generation.model == "mock" else None}
        allowed = {item["id"]: item for item in bounded}
        draft = generation.draft
        citation_ids = list(dict.fromkeys(citation for claim in draft.claims for citation in claim.citation_ids))
        valid = (not draft.insufficient_evidence and bool(draft.claims)
                 and all(citation in allowed for citation in citation_ids)
                 and all(claim.citation_ids for claim in draft.claims))
        if valid:
            inline_ids = {identifier for claim in draft.claims
                          for identifier in re.findall(r"\b(?:J\d+|S\d+)\b", claim.text)}
            valid = inline_ids.issubset(allowed)
        if valid and statistic:
            numeric_source = json.dumps(statistic, ensure_ascii=False)
            valid = all(_numeric_tokens(claim.text) <= _numeric_tokens(numeric_source)
                        for claim in draft.claims)
        if not valid:
            return {**base, "usage": usage, "status": "insufficient_evidence",
                    "answer": "Insufficient validated evidence to answer this question.",
                    "citations": [], "latency_ms": round((perf_counter() - start) * 1000, 1)}
        answer = " ".join(f"{claim.text} [{', '.join(claim.citation_ids)}]" for claim in draft.claims)
        citations = [{"id": identifier, "kind": allowed[identifier]["kind"],
                      "job_id": allowed[identifier]["data"].get("job_id"),
                      "title": allowed[identifier]["data"].get("title"),
                      "posting_url": allowed[identifier]["data"].get("posting_url")}
                     for identifier in citation_ids]
        return {**base, "usage": usage, "status": "answered", "answer": answer,
                "citations": citations, "latency_ms": round((perf_counter() - start) * 1000, 1)}
