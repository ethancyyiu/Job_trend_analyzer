"""Local, method-blind relevance annotation for an evaluation review pool."""

from __future__ import annotations

import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from retrieval.source import read_snapshot


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Market Pulse relevance review</title>
<style>body{font:16px system-ui;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1c2732;background:#f6f8fa}
main{background:white;padding:1.5rem;border-radius:12px}select,button{font:inherit;padding:.5rem;margin:.3rem}
button{cursor:pointer}button:focus{outline:3px solid #3b82f6}pre{white-space:pre-wrap;font:inherit;line-height:1.5}
.muted{color:#526170}.panel{border-top:1px solid #ddd;margin-top:1rem;padding-top:1rem}
.grades button{min-width:9rem}#saved{color:#176038}</style>
<main><h1>Relevance review</h1><p class="muted">Judge whether this posting answers the query. Grades: 0 irrelevant, 1 marginal, 2 relevant, 3 highly relevant. Use the number keys to save and advance.</p>
<label>Query <select id="queries"></select></label><span id="progress"></span>
<h2 id="query"></h2><h3 id="title"></h3><p id="meta"></p><p id="link"></p>
<section class="panel"><h3>Responsibilities</h3><pre id="responsibilities"></pre></section>
<section class="panel"><h3>Requirements</h3><pre id="requirements"></pre></section>
<section class="panel"><h3>Original description</h3><pre id="description"></pre></section>
<div class="panel grades"><button data-grade="0">0 Irrelevant</button><button data-grade="1">1 Marginal</button><button data-grade="2">2 Relevant</button><button data-grade="3">3 Highly relevant</button></div>
<button id="previous">Previous</button><button id="next">Next unjudged</button><span id="saved"></span></main>
<script>
let state, qi=0, ci=0;
const el=id=>document.getElementById(id);
function current(){return state.queries[qi].candidates[ci]}
function show(){const q=state.queries[qi], j=current();
 el('queries').value=String(qi); el('query').textContent=q.text;
 el('title').textContent=j.title; el('meta').textContent=[j.company,j.location,j.category,'Job '+j.id].filter(Boolean).join(' · ');
 el('responsibilities').textContent=j.responsibilities||'Not separately extracted';
 el('requirements').textContent=j.requirements.length?j.requirements.join('\\n• '):'Not separately extracted';
 el('description').textContent=j.description||'No description';
 el('link').replaceChildren(); if(j.posting_url){let a=document.createElement('a');a.href=j.posting_url;a.target='_blank';a.rel='noopener noreferrer';a.textContent='Source posting';el('link').append(a)}
 let done=q.candidates.filter(x=>x.grade!==null).length;
 el('progress').textContent=` ${done}/${q.candidates.length} judged · candidate ${ci+1}/${q.candidates.length}`;
 el('saved').textContent=j.grade===null?'Unjudged':`Saved grade: ${j.grade}`;
}
function advance(){let positions=state.queries.flatMap((q,qidx)=>q.candidates.map((_,idx)=>[qidx,idx]));
 let at=positions.findIndex(([qidx,idx])=>qidx===qi&&idx===ci);
 for(let step=1;step<=positions.length;step++){
 let [qidx,idx]=positions[(at+step)%positions.length];
 if(state.queries[qidx].candidates[idx].grade===null){qi=qidx;ci=idx;show();return}
}el('saved').textContent='All candidates judged';}
async function grade(value){let q=state.queries[qi], j=current();
 let response=await fetch('/api/judge',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({query:q.id,job_id:j.id,grade:value})});
 if(!response.ok){el('saved').textContent='Save failed: '+await response.text();return}
 j.grade=value;el('saved').textContent='Saved';advance();}
fetch('/api/state').then(r=>r.json()).then(data=>{state=data;
 state.queries.forEach((q,i)=>{let option=document.createElement('option');option.value=i;option.textContent=q.id+' — '+q.text;el('queries').append(option)});
 el('queries').onchange=e=>{qi=Number(e.target.value);ci=Math.max(0,state.queries[qi].candidates.findIndex(x=>x.grade===null));show()};
 document.querySelectorAll('[data-grade]').forEach(b=>b.onclick=()=>grade(Number(b.dataset.grade)));
 el('previous').onclick=()=>{ci=Math.max(0,ci-1);show()};el('next').onclick=advance;
 document.onkeydown=e=>{if(e.target.tagName==='SELECT')return;if('0123'.includes(e.key)&&e.key.length===1)grade(Number(e.key))};
 show();}).catch(e=>el('saved').textContent=e.message);
</script></html>"""


def load_review(review: Path, queries: Path, snapshot: Path, labels_path: Path) -> tuple[list[dict], dict]:
    report = json.loads(review.read_text(encoding="utf-8"))
    fixture = json.loads(queries.read_text(encoding="utf-8"))
    manifest = json.loads(snapshot.with_suffix(snapshot.suffix + ".manifest.json").read_text(encoding="utf-8"))
    if fixture["max_id"] != manifest["max_id"] or report["pool_size"] != manifest["records"]:
        raise ValueError("Review, query fixture, and snapshot do not describe the same cohort")
    if ((report.get("query_set") and report["query_set"] != queries.name) or
            (report.get("snapshot_name") and report["snapshot_name"] != snapshot.name)):
        raise ValueError("Review file was generated from a different fixture or snapshot")
    wanted = {entry["id"] for row in report["results"] for entry in row.get("review_pool", [])}
    if not wanted:
        raise ValueError("Review file has no candidates; rerun evaluation with --review")
    jobs = {job.job_id: job for batch in read_snapshot(snapshot) for job in batch if job.job_id in wanted}
    if len(jobs) != len(wanted):
        raise ValueError("Review contains IDs missing from the snapshot")
    if labels_path.exists():
        labels = json.loads(labels_path.read_text(encoding="utf-8"))
        if (labels.get("source") != "human" or
                labels.get("snapshot_max_id") != manifest["max_id"] or
                labels.get("snapshot_name") != snapshot.name or
                labels.get("query_set") != queries.name):
            raise ValueError("Existing labels belong to another frozen snapshot")
    else:
        labels = {"snapshot_name": snapshot.name, "snapshot_max_id": manifest["max_id"],
                  "query_set": queries.name,
                  "source": "human", "judgments": {}}
    query_by_id = {q["id"]: q for q in fixture["queries"]}
    rows = []
    for row in report["results"]:
        query = query_by_id[row["query"]]
        candidates = []
        for job_id in {entry["id"] for entry in row["review_pool"]}:
            job = jobs[job_id]
            candidates.append({"id": job_id, "title": job.title, "company": job.company,
                               "location": job.location, "category": job.category,
                               "posting_url": job.posting_url,
                               "responsibilities": job.responsibilities,
                               "requirements": list(job.requirements),
                               "description": job.raw_description,
                               "grade": labels["judgments"].get(query["id"], {}).get(str(job_id))})
        candidates.sort(key=lambda job: sha256(f"blind-review-v1:{query['id']}:{job['id']}".encode()).digest())
        if candidates:
            rows.append({"id": query["id"], "text": query["text"], "candidates": candidates})
    if not rows:
        raise ValueError("No candidates available for annotation")
    return rows, labels


def save_labels(path: Path, labels: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".tmp")
    try:
        with pending.open("w", encoding="utf-8") as stream:
            json.dump(labels, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        if pending.exists():
            pending.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", type=Path, default=Path(".retrieval-cache/hybrid-review-v2.json"))
    parser.add_argument("--queries", type=Path, default=Path("retrieval/eval_queries_v2.json"))
    parser.add_argument("--snapshot", type=Path, default=Path(".retrieval-cache/jobs-2026-12-07.jsonl"))
    parser.add_argument("--labels", type=Path, default=Path(".retrieval-cache/human-judgments-v2.json"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    rows, labels = load_review(args.review, args.queries, args.snapshot, args.labels)
    allowed = {row["id"]: {job["id"] for job in row["candidates"]} for row in rows}
    save_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def send_json(self, value, status=200):
            body = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/api/state":
                return self.send_json({"queries": rows})
            if path != "/":
                return self.send_error(404)
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if urlsplit(self.path).path != "/api/judge":
                return self.send_error(404)
            if self.headers.get("Content-Type") != "application/json":
                return self.send_error(415)
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 1024:
                return self.send_error(400)
            try:
                data = json.loads(self.rfile.read(length))
                query_id, job_id, grade = data["query"], data["job_id"], data["grade"]
                if (query_id not in allowed or type(job_id) is not int or job_id not in allowed[query_id]
                        or type(grade) is not int or grade not in (0, 1, 2, 3)):
                    raise ValueError("Invalid query, job, or grade")
            except (ValueError, KeyError, TypeError):
                return self.send_error(400)
            with save_lock:
                labels["judgments"].setdefault(query_id, {})[str(job_id)] = grade
                save_labels(args.labels, labels)
                for row in rows:
                    if row["id"] == query_id:
                        for job in row["candidates"]:
                            if job["id"] == job_id:
                                job["grade"] = grade
                                break
                        break
            self.send_json({"saved": True})

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Open http://127.0.0.1:{args.port}/ to review {sum(len(r['candidates']) for r in rows)} query-job pairs")
    print(f"Human labels save to {args.labels} after every score. Ctrl+C stops the server.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
