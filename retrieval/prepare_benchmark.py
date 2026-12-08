"""Create a grouped, unlabeled 200-query benchmark for the frozen corpus."""

from __future__ import annotations

import json
from pathlib import Path


# Each topic produces five distinct search intents. All five stay in one split.
# These topics are written without inspecting any target posting or search result.
TOPICS = {
    "role": [
        ("backend", "Backend Software Engineer", "Python REST APIs and PostgreSQL services", "Python, PostgreSQL"),
        ("frontend", "Frontend Developer", "accessible React interfaces", "React, TypeScript"),
        ("data_engineer", "Data Engineer", "reliable batch ETL pipelines", "Python, SQL, Airflow"),
        ("bi_analyst", "Business Intelligence Analyst", "Power BI dashboards and reporting", "Power BI, SQL"),
        ("ml_engineer", "Machine Learning Engineer", "production model deployment", "PyTorch, Python"),
        ("analytics_engineer", "Analytics Engineer", "warehouse transformations", "dbt, Snowflake"),
        ("sre", "Site Reliability Engineer", "service reliability and incident response", "Kubernetes, Prometheus"),
        ("security_ops", "Security Operations Engineer", "cloud incident investigation", "SIEM, AWS"),
    ],
    "skills": [
        ("fastapi", "Backend Developer", "building web APIs", "FastAPI, Python"),
        ("react_ts", "Frontend Engineer", "building web interfaces", "React, TypeScript"),
        ("airflow_spark", "Data Engineer", "batch data pipelines", "Airflow, Spark"),
        ("dbt_sql", "Analytics Engineer", "warehouse data modeling", "dbt, SQL"),
        ("pytorch", "Machine Learning Engineer", "deep learning inference", "PyTorch, Python"),
        ("terraform", "Cloud Engineer", "infrastructure automation", "Terraform, AWS"),
        ("rust_wasm", "Systems Developer", "browser-side systems code", "Rust, WebAssembly"),
        ("opencv", "Computer Vision Engineer", "image detection pipelines", "OpenCV, Python"),
    ],
    "metadata": [
        ("toronto", "Data Analyst", "Toronto", "SQL, Excel"),
        ("vancouver", "Backend Developer", "Vancouver", "Python, PostgreSQL"),
        ("montreal", "Machine Learning Engineer", "Montreal", "Python, PyTorch"),
        ("waterloo", "Software Developer", "Waterloo", "Java, SQL"),
        ("calgary", "Cloud Engineer", "Calgary", "AWS, Kubernetes"),
        ("ottawa", "Cybersecurity Analyst", "Ottawa", "SIEM, Python"),
    ],
    "complex": [
        ("backend_vs_bi", "Backend Engineer", "Python APIs and database services", "reporting dashboards"),
        ("data_vs_ml", "Data Engineer", "reliable data ingestion", "model training"),
        ("mlops_vs_research", "MLOps Engineer", "model serving and monitoring", "academic model research"),
        ("frontend_a11y", "Frontend Engineer", "accessible user interfaces", "visual design only"),
        ("privacy", "Privacy Engineer", "data minimization and access controls", "general compliance administration"),
        ("geospatial", "Geospatial Engineer", "map data pipelines and spatial databases", "generic web analytics"),
    ],
    "similar_job": [
        ("backend_api", "junior backend engineer", "maintaining Python APIs and relational databases", "Python, SQL"),
        ("frontend_ui", "frontend engineer", "building React component libraries", "React, CSS"),
        ("etl", "data engineer", "operating batch ETL pipelines", "SQL, Airflow"),
        ("bi", "BI analyst", "building executive dashboards", "Power BI, SQL"),
        ("firmware", "embedded software engineer", "writing firmware for devices", "C++, RTOS"),
        ("threat", "security analyst", "investigating threats and alerts", "SIEM, Python"),
    ],
    "ambiguous": [
        ("platform", "Platform Engineer", "cloud and data platform work", "AWS, Python"),
        ("ai_generalist", "AI Engineer", "a mix of LLM applications and infrastructure", "Python, LLM"),
        ("data_generalist", "Data Specialist", "analytics, engineering, and reporting", "SQL, Python"),
        ("remote_unclear", "Software Engineer", "remote-friendly product development", "JavaScript, Python"),
        ("quantum", "Quantum Hardware Engineer", "superconducting qubit fabrication", "quantum, cryogenics"),
        ("french", "Analyste de données", "tableaux de bord et analyse de données", "SQL, Power BI"),
    ],
}


def variants(kind: str, role: str, focus: str, skills: str) -> list[str]:
    if kind == "role":
        return [f"{role} working on {focus}", f"Entry-level {role} using {skills}",
                f"{role} internship focused on {focus}", f"Senior {role} leading {focus}",
                f"{role} position requiring {skills} for {focus}"]
    if kind == "skills":
        return [f"Jobs using {skills} for {focus}", f"{role} with {skills} experience",
                f"{focus} roles requiring {skills}", f"Entry-level work applying {skills} to {focus}",
                f"Senior specialist using {skills} for {focus}"]
    if kind == "metadata":
        return [f"{role} jobs in {focus} using {skills}", f"Entry-level {role} in {focus}",
                f"{role} internship based in {focus}", f"Senior {role} positions in {focus}",
                f"{skills} roles near {focus}"]
    if kind == "complex":
        return [f"{role} building {focus} rather than {skills}",
                f"Find {role} roles centered on {focus}; exclude {skills}",
                f"Entry-level {role} doing {focus} instead of {skills}",
                f"Senior {role} responsible for {focus}, not {skills}",
                f"Jobs where the main work is {focus} and not {skills}"]
    if kind == "similar_job":
        return [f"Jobs similar to a {role} {focus}", f"Alternative roles for a {role} {focus}",
                f"Positions with comparable duties to a {role} {focus}",
                f"Related jobs requiring {skills} and {focus}",
                f"Find another role like a {role} {focus}"]
    return [f"{role} doing {focus}", f"Entry-level {role} with {skills}",
            f"What postings fit {focus}?", f"Roles combining {focus} and {skills}",
            f"Specialist in {focus}"]


def build() -> tuple[dict, dict, dict]:
    splits = {"development": [], "validation": [], "held_out": []}
    for kind, topics in TOPICS.items():
        for number, (slug, role, focus, skills) in enumerate(topics):
            validation_index = len(topics) - (3 if len(topics) == 8 else 2)
            split = ("development" if number < validation_index else
                     "validation" if number == validation_index else "held_out")
            for variant, text in enumerate(variants(kind, role, focus, skills), 1):
                row = {"id": f"{kind}_{slug}_{variant}", "group_id": f"{kind}_{slug}",
                       "type": kind, "text": text, "target_title": role,
                       "skills": [skill.strip() for skill in skills.split(",")]}
                if kind == "metadata":
                    row["filters"] = {"location": focus}
                splits[split].append(row)
    return tuple({"benchmark_version": "v3", "split": split, "pool": "full",
                  "max_id": 231941, "query_source": "curated topic templates; no posting-derived labels",
                  "queries": splits[split]}
                 for split in ("development", "validation", "held_out"))


def main() -> None:
    development, validation, held_out = build()
    directory = Path(__file__).parent
    for name, data in (("development", development), ("validation", validation),
                       ("held-out", held_out)):
        path = directory / f"eval_queries_v3_{name}.json"
        rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if path.exists() and path.read_text(encoding="utf-8") != rendered:
            raise ValueError(f"Refusing to replace an edited benchmark fixture: {path}")
        path.write_text(rendered, encoding="utf-8")
        print(f"{path}: {len(data['queries'])} unlabeled queries")


if __name__ == "__main__":
    main()
