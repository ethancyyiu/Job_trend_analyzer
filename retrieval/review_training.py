"""Local review of weak triplets; decisions are separate from evaluation labels."""

from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import random
from threading import Lock
from urllib.parse import urlsplit

from retrieval.annotate import save_labels
from retrieval.source import read_snapshot
from retrieval.train_encoder import file_hash


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Training triplet review</title>
<style>body{font:16px system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem;background:#f5f7fa;color:#17202a}
main{background:white;padding:1.4rem;border-radius:10px}article{border-top:1px solid #ccc;padding:.5rem 0}
pre{white-space:pre-wrap;font:inherit;line-height:1.45}button{font:inherit;padding:.6rem;margin:.3rem;cursor:pointer}</style>
<main><h1>Weak triplet review</h1><p>Does the query fit the positive job, and is the negative meaningfully different? Approve only when both are clear. Uncertain examples stay out of training.</p>
<p id="progress"></p><h2 id="query"></h2><article><h3>Proposed positive</h3><div id="positive"></div></article>
<article><h3>Proposed hard negative</h3><div id="negative"></div></article>
<button data-status="approve">A — Approve</button><button data-status="reject">R — Reject</button>
<button data-status="uncertain">U — Uncertain</button><button id="previous">Previous</button>
<button id="next">Next unreviewed</button><span id="saved"></span></main>
<script>let rows=[],at=0;const el=id=>document.getElementById(id);
function renderJob(target,j){target.replaceChildren();let h=document.createElement('p');
h.textContent=[j.title,j.company,j.location,'Role: '+(j.role||'unknown'),'Job '+j.id].filter(Boolean).join(' · ');target.append(h);
for(let [name,value] of [['Mined task sentence',j.task],['Skills',j.skills.join(', ')],['Responsibilities',j.responsibilities],
['Requirements',j.requirements.join('; ')],['Description',j.description]]){
let head=document.createElement('strong');head.textContent=name;let body=document.createElement('pre');
body.textContent=value||'Not available';target.append(head,body)}}
function show(){let row=rows[at];el('query').textContent=row.query;renderJob(el('positive'),row.positive);
renderJob(el('negative'),row.negative);el('progress').textContent=(at+1)+'/'+rows.length+' · '+
rows.filter(x=>x.status).length+' reviewed · BGE negative cosine '+row.similarity;
el('saved').textContent=row.status||'Pending'}
function next(){let i=rows.findIndex((x,i)=>i>at&&!x.status);if(i<0)i=rows.findIndex(x=>!x.status);
if(i>=0){at=i;show()}else el('saved').textContent='All displayed examples reviewed'}
async function decide(status){let row=rows[at];let response=await fetch('/api/review',{method:'POST',
headers:{'Content-Type':'application/json'},body:JSON.stringify({id:row.id,status})});
if(!response.ok){el('saved').textContent='Save failed';return}row.status=status;next()}
fetch('/api/state').then(r=>r.json()).then(data=>{rows=data.rows;if(!rows.length){el('progress').textContent='No examples';return}
document.querySelectorAll('[data-status]').forEach(b=>b.onclick=()=>decide(b.dataset.status));
el('previous').onclick=()=>{at=Math.max(0,at-1);show()};el('next').onclick=next;
document.onkeydown=e=>{if(e.key==='a')decide('approve');if(e.key==='r')decide('reject');
if(e.key==='u')decide('uncertain')};at=Math.max(0,rows.findIndex(x=>!x.status));show()})</script></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path('.retrieval-cache/training-preparation.json'))
    parser.add_argument('--snapshot', type=Path, default=Path('.retrieval-cache/jobs-2026-12-07.jsonl'))
    parser.add_argument('--review', type=Path, default=Path('.retrieval-cache/training-review.json'))
    parser.add_argument('--sample', type=int, default=100, help='0 shows all examples')
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    dataset = json.loads(args.dataset.read_text(encoding='utf-8'))
    if dataset.get('schema') != 'weak-triplets-v1':
        raise ValueError('Unexpected dataset schema')
    if dataset.get('snapshot_sha256') != file_hash(args.snapshot):
        raise ValueError('Snapshot bytes differ from the training dataset')
    dataset_hash = sha256(args.dataset.read_bytes()).hexdigest()
    review = (json.loads(args.review.read_text(encoding='utf-8')) if args.review.exists() else
              {'source': 'human_training_review', 'snapshot_sha256': dataset['snapshot_sha256'],
               'dataset_sha256': dataset_hash,
               'judgments': {}})
    if (review.get('source') != 'human_training_review' or
            review.get('snapshot_sha256') != dataset['snapshot_sha256'] or
            review.get('dataset_sha256') != dataset_hash):
        raise ValueError('Review belongs to a different training dataset')
    examples = list(dataset['examples'])
    if args.sample < 0:
        parser.error('--sample must be >= 0')
    if args.sample:
        rng = random.Random(dataset['seed'])
        buckets = defaultdict(list)
        for row in examples:
            buckets[(row['split'], row['positive_role'])].append(row)
        for rows in buckets.values():
            rng.shuffle(rows)
        examples = []
        while len(examples) < args.sample and any(buckets.values()):
            for key in sorted(buckets):
                if buckets[key]:
                    examples.append(buckets[key].pop())
                    if len(examples) >= args.sample:
                        break
    wanted = {row[key] for row in examples for key in ('positive_id', 'negative_id')}
    jobs = {j.job_id: j for batch in read_snapshot(args.snapshot) for j in batch if j.job_id in wanted}
    if len(jobs) != len(wanted):
        raise ValueError('Training example refers to a missing snapshot job')
    def display(job_id, title_role, task):
        job = jobs[job_id]
        return {'id': job_id, 'title': job.title, 'company': job.company, 'location': job.location,
                'role': title_role, 'task': task, 'skills': list(job.normalized_skills),
                'responsibilities': job.responsibilities, 'requirements': list(job.requirements),
                'description': job.raw_description[:3500]}
    rows = [{'id': row['id'], 'query': row['query'], 'split': row['split'],
             'similarity': row['bge_negative_cosine'], 'status': review['judgments'].get(row['id']),
             'positive': display(row['positive_id'], row['positive_role'], row['positive_task']),
             'negative': display(row['negative_id'], row['negative_role'], row['negative_task'])} for row in examples]
    allowed = {row['id'] for row in rows}
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def send_json(self, value):
            body = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/api/state':
                return self.send_json({'rows': rows})
            if path != '/':
                return self.send_error(404)
            body = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if urlsplit(self.path).path != '/api/review' or self.headers.get('Content-Type') != 'application/json':
                return self.send_error(404)
            length = int(self.headers.get('Content-Length', '0'))
            if not 1 <= length <= 512:
                return self.send_error(400)
            try:
                data = json.loads(self.rfile.read(length))
                if data['id'] not in allowed or data['status'] not in ('approve', 'reject', 'uncertain'):
                    raise ValueError('invalid decision')
            except (KeyError, ValueError, TypeError):
                return self.send_error(400)
            with lock:
                review['judgments'][data['id']] = data['status']
                save_labels(args.review, review)
                next(row for row in rows if row['id'] == data['id'])['status'] = data['status']
            self.send_json({'saved': True})

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print(f'Open http://127.0.0.1:{args.port}/ for {len(rows)} training examples; decisions save to {args.review}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
