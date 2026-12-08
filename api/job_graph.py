"""Cached similarity graph for the most recent distinct postings."""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path
import re
from time import monotonic

from fastapi import APIRouter, Query, Response

from api.db import query
from api.job_catalog import ensure_job_catalog_schema
from api.job_retrieval import normalize_skill, normalized_skills, skills_from_text

router = APIRouter()
logger = logging.getLogger(__name__)
MODEL = "gemini-embedding-001"
VERSION = "job-graph-v9"
MIN_SCORE = 0.40
FALLBACK_MIN_SCORE = 0.17
MAX_NEIGHBOURS = 5

_BOILERPLATE = re.compile(
    r"equal opportunity|affirmative action|accommodation|privacy policy|"
    r"apply now|application process|our benefits|benefits package|"
    r"compensation range|salary range|about (?:the )?company|"
    r"we are (?:an|a) equal|diversity and inclusion|"
    r"all qualified applicants|this job posting|job board",
    re.I,
)
_STOPWORDS = set("a an and are as at be by for from in into is it of on or our the their this to we will with you your role team work experience ability strong excellent including required preferred opportunity years year".split())
_TITLE_STOPWORDS = set("intern internship coop co op student summer winter fall spring entry level junior senior sr i ii iii remote hybrid full time part".split())
_TITLE_STOPWORDS.update({"engineer", "engineering", "developer", "analyst", "assistant", "associate", "consultant"})
_ROLE_VERBS = re.compile(r"\b(?:build|design|develop|analy[sz]|implement|model|create|maintain|optimiz|automate|research|test|deploy|forecast|visualiz|program|code|architect|investigat|integrat)", re.I)
_GENERIC = re.compile(r"work legally|work authorization|hybrid model|office environment|benefits|salary|pay range|accommodation|communication skills|eager to learn|fast-paced environment|equal opportunity|collaborat(?:e|ion) with|program description|about \w+", re.I)


@lru_cache(maxsize=1)
def _ensure_cache_tables():
    query("""
        CREATE TABLE IF NOT EXISTS job_similarity_embeddings (
            job_id BIGINT PRIMARY KEY,
            content_hash TEXT NOT NULL,
            model TEXT NOT NULL,
            vector DOUBLE PRECISION[] NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    query("""
        CREATE TABLE IF NOT EXISTS job_similarity_graph_cache (
            signature TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


def _clean_description(job):
    # Rank role-specific lines before truncation so a long company introduction
    # or repeated hiring policy cannot crowd out actual duties and requirements.
    source = "\n".join([job["responsibilities"] or "", "\n".join(job["requirements"] or []), job["description"] or ""])
    source = re.sub(r"(?<=[.!?])\s+(?=[A-Z])", "\n", source)
    title_terms = _title_tokens(job["title"])
    skill_terms = {skill.casefold() for skill in job["skills"] if len(skill) > 2}
    company = (job["company"] or "").casefold()
    ranked, seen = [], set()
    for index, raw in enumerate(source.splitlines()):
        line = re.sub(r"\s+", " ", raw).strip(" -•\t")
        lowered = line.casefold()
        if (len(line) < 20 or lowered in seen or _BOILERPLATE.search(line) or _GENERIC.search(line)
                or (len(company) >= 4 and company in lowered)):
            continue
        seen.add(lowered)
        relevance = (2 * sum(bool(re.search(rf"\b{re.escape(term)}\b", lowered)) for term in title_terms)
                     + sum(bool(re.search(rf"\b{re.escape(term)}\b", lowered)) for term in skill_terms)
                     + int(bool(_ROLE_VERBS.search(line))))
        ranked.append((relevance, index, line))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    chosen, length = [], 0
    for _, index, line in ranked:
        if length + len(line) > 1100:
            continue
        chosen.append((index, line))
        length += len(line) + 1
        if length >= 950:
            break
    return "\n".join(line for _, line in sorted(chosen))


def _load_jobs(limit):
    ensure_job_catalog_schema()
    rows = query("""
        SELECT id, title, company, job_category, location, date_posted,
               posting_url, skills, requirements, responsibilities, description,
               salary_min, salary_max, salary_type
        FROM postings
        WHERE date_posted IS NOT NULL AND title IS NOT NULL
        ORDER BY date_posted DESC, id DESC
        LIMIT %s
    """, (limit + 60,))
    jobs, seen = [], set()
    for row in rows:
        job = dict(zip(("id", "title", "company", "category", "location", "date_posted",
                        "posting_url", "skills", "requirements", "responsibilities", "description",
                        "salary_min", "salary_max", "salary_type"), row))
        identity = tuple(re.sub(r"\W+", "", (job[field] or "").casefold()) for field in ("title", "company", "location"))
        if identity in seen:
            continue
        seen.add(identity)
        job["date_posted"] = job["date_posted"].isoformat()
        job["salary_min"] = float(job["salary_min"]) if job["salary_min"] is not None else None
        job["salary_max"] = float(job["salary_max"]) if job["salary_max"] is not None else None
        job["skills"] = job["skills"] or []
        job["requirements"] = job["requirements"] or []
        job["similarity_text"] = _clean_description(job)
        jobs.append(job)
        if len(jobs) == limit:
            break
    return jobs


def _cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return max(0.0, dot / norm) if norm else 0.0


def _lexical_vectors(jobs):
    documents = []
    frequency = Counter()
    for job in jobs:
        words = [word for word in re.findall(r"[a-z][a-z0-9+#.]{1,}", job["similarity_text"].casefold()) if word not in _STOPWORDS]
        tokens = words + [f"{a}_{b}" for a, b in zip(words, words[1:])]
        counts = Counter(tokens)
        documents.append(counts)
        frequency.update(counts.keys())
    total = len(documents)
    return [{token: (1 + math.log(count)) * (1 + math.log((total + 1) / (frequency[token] + 1)))
             for token, count in counts.items()} for counts in documents]


def _sparse_cosine(a, b, norm_a, norm_b):
    if not norm_a or not norm_b:
        return 0.0
    shared = a.keys() & b.keys()
    dot = sum(a[key] * b[key] for key in shared)
    return dot / (norm_a * norm_b)


def _embedding_vectors(jobs):
    """Persist each embedding by cleaned-content hash; use one model for all pairs."""
    hashes = {job["id"]: sha256(job["similarity_text"].encode()).hexdigest() for job in jobs}
    rows = query("SELECT job_id, content_hash, model, vector FROM job_similarity_embeddings WHERE job_id = ANY(%s)",
                 ([job["id"] for job in jobs],))
    vectors = {job_id: vector for job_id, digest, model, vector in rows
               if digest == hashes.get(job_id) and model == MODEL and vector}
    missing = [job for job in jobs if job["id"] not in vectors and job["similarity_text"]]
    if not missing:
        return vectors, "semantic"
    if os.getenv("JOB_GRAPH_REMOTE_EMBEDDINGS", "").casefold() not in ("1", "true", "yes"):
        return {}, "text fallback"
    key = os.getenv("GEMINI_API_KEY_PRIMARY") or os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_SECONDARY")
    if not key:
        return {}, "text fallback"
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=key)
        for start in range(0, len(missing), 16):
            batch = missing[start:start + 16]
            result = client.models.embed_content(
                model=MODEL,
                contents=[job["similarity_text"] for job in batch],
                config=types.EmbedContentConfig(task_type="SEMANTIC_SIMILARITY", output_dimensionality=256),
            )
            if len(result.embeddings or []) != len(batch):
                raise ValueError("Embedding response did not match the requested jobs")
            for job, embedding in zip(batch, result.embeddings):
                vector = embedding.values
                if not vector:
                    raise ValueError("Embedding response contained an empty vector")
                query("""
                    INSERT INTO job_similarity_embeddings (job_id, content_hash, model, vector)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (job_id) DO UPDATE SET content_hash = EXCLUDED.content_hash,
                        model = EXCLUDED.model, vector = EXCLUDED.vector, updated_at = NOW()
                """, (job["id"], hashes[job["id"]], MODEL, vector))
                vectors[job["id"]] = vector
    except Exception:
        logger.exception("Job graph embeddings unavailable; using local text similarity")
        return {}, "text fallback"
    return vectors, "semantic"


def _title_tokens(title):
    words = re.findall(r"[a-z0-9+#]+", title.casefold().replace("developer", "engineer"))
    return {word for word in words if word not in _TITLE_STOPWORDS and not word.isdigit() and len(word) > 1}


def _overlap(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _build_graph(jobs):
    vectors, mode = _embedding_vectors(jobs)
    lexical = _lexical_vectors(jobs) if mode != "semantic" else None
    lexical_norms = [math.sqrt(sum(value * value for value in vector.values())) for vector in lexical] if lexical else None
    skills = [(normalized_skills(job["skills"]) | skills_from_text("\n".join(job["requirements"]))) - {"c"} for job in jobs]
    titles = [_title_tokens(job["title"]) for job in jobs]
    labels = [{normalize_skill(label): label for label in job["skills"] + list(skills_from_text("\n".join(job["requirements"])))
               if normalize_skill(label)} for job in jobs]
    candidates, pairs = [], []
    threshold = MIN_SCORE if mode == "semantic" else FALLBACK_MIN_SCORE
    for i, left in enumerate(jobs):
        for j in range(i + 1, len(jobs)):
            right = jobs[j]
            description = (_cosine(vectors.get(left["id"]), vectors.get(right["id"])) if mode == "semantic"
                           else _sparse_cosine(lexical[i], lexical[j], lexical_norms[i], lexical_norms[j]))
            shared = skills[i] & skills[j]
            skill = _overlap(skills[i], skills[j]) * min(1.0, len(shared) / 2)
            title = _overlap(titles[i], titles[j])
            score = .5 * description + .3 * skill + .2 * title
            pair = (score, i, j, description, skill, title, shared)
            pairs.append(pair)
            # Allow a title, skill, or exceptionally close description to support a link.
            if score < threshold or not (title >= .15 or shared or description >= .8):
                continue
            if mode != "semantic" and description < .15 and title < .4:
                continue
            candidates.append(pair)
    candidates.sort(key=lambda item: (-item[0], jobs[item[1]]["id"], jobs[item[2]]["id"]))
    candidate_ids = {(pair[1], pair[2]) for pair in candidates}
    degrees = [0] * len(jobs)
    links = []
    linked = set()
    def add_link(pair, bridge=False):
        score, i, j, description, skill, title, shared = pair
        degrees[i] += 1
        degrees[j] += 1
        linked.add((i, j))
        links.append({"source": jobs[i]["id"], "target": jobs[j]["id"], "score": round(score, 3),
                      "description_similarity": round(description, 3), "skill_overlap": round(skill, 3),
                      "title_similarity": round(title, 3), "bridge": bridge,
                      "shared_skills": sorted(labels[i].get(s) or labels[j].get(s) or s for s in shared)[:12]})

    for pair in candidates:
        _, i, j, *_ = pair
        if degrees[i] >= MAX_NEIGHBOURS or degrees[j] >= MAX_NEIGHBOURS or (degrees[i] and degrees[j]):
            continue
        add_link(pair)

    target = math.ceil(.7 * len(jobs))
    connected = sum(bool(degree) for degree in degrees)
    if connected < target:
        pairs.sort(key=lambda item: (-item[0], jobs[item[1]]["category"] != jobs[item[2]]["category"], jobs[item[1]]["id"], jobs[item[2]]["id"]))
        for pair in pairs:
            if connected >= target:
                break
            score, i, j, description, _, title, shared = pair
            if (score < .05 or not (shared or title >= .2 or description >= (.55 if mode == "semantic" else .22))
                    or (i, j) in linked or degrees[i] >= MAX_NEIGHBOURS or degrees[j] >= MAX_NEIGHBOURS
                    or (degrees[i] and degrees[j])):
                continue
            connected += (degrees[i] == 0) + (degrees[j] == 0)
            add_link(pair, bridge=(i, j) not in candidate_ids)

    for pair in candidates:
        _, i, j, *_ = pair
        if (i, j) not in linked and degrees[i] < MAX_NEIGHBOURS and degrees[j] < MAX_NEIGHBOURS:
            add_link(pair)
    nodes = [{**{key: value for key, value in job.items() if key not in ("description", "similarity_text")},
              "role_summary": job["similarity_text"][:700]} for job in jobs]
    return {"nodes": nodes, "links": links, "mode": mode,
            "weights": {"description": .5, "skills": .3, "title": .2},
            "threshold": MIN_SCORE if mode == "semantic" else FALLBACK_MIN_SCORE}


@lru_cache(maxsize=16)
def _cached_graph(limit, remote_enabled, _cache_window):
    _ensure_cache_tables()
    jobs = _load_jobs(limit)
    signature = sha256((VERSION + str(remote_enabled) + json.dumps(jobs, sort_keys=True, default=str)).encode()).hexdigest()
    cached = query("SELECT payload, updated_at > NOW() - INTERVAL '5 minutes' FROM job_similarity_graph_cache WHERE signature = %s", (signature,))
    if cached and (cached[0][0].get("mode") == "semantic" or cached[0][1]):
        return cached[0][0]
    payload = _build_graph(jobs)
    query("INSERT INTO job_similarity_graph_cache (signature, payload) VALUES (%s, %s::jsonb) ON CONFLICT (signature) DO UPDATE SET payload = EXCLUDED.payload, updated_at = NOW()",
          (signature, json.dumps(payload)))
    return payload


@router.get("/job-graph")
def get_job_graph(response: Response, limit: int = Query(200, ge=60, le=200)):
    if limit not in (60, 75, 90, 200):
        from fastapi import HTTPException
        raise HTTPException(status_code=422, detail="Choose 60, 75, 90, or 200 jobs")
    artifact_dir = os.getenv("JOB_GRAPH_LOCAL_PAYLOAD_DIR")
    artifact = Path(artifact_dir) / f"{limit}.json" if artifact_dir else None
    if artifact and artifact.is_file():
        payload = json.loads(artifact.read_text(encoding="utf-8"))
        if payload.get("mode") != "local-encoder" or len(payload.get("nodes", [])) > limit:
            raise ValueError("Invalid local Job Network artifact")
    else:
        remote_enabled = os.getenv("JOB_GRAPH_REMOTE_EMBEDDINGS", "").casefold() in ("1", "true", "yes")
        payload = _cached_graph(limit, remote_enabled, int(monotonic() // 300))
    response.headers["Cache-Control"] = "public, max-age=300, stale-while-revalidate=60"
    return payload
