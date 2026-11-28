"""F19's document: one service run's pages and reranked elements, made on the laptop from the copy, for both servers.

    AZURE_CONFIG_DIR=$PWD/.scratch_az python3 -I pipelines/rerank/prepare_document.py download data/snapshots/<copy id> 01a15494 data/doc
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I pipelines/rerank/prepare_document.py upload data/doc

Spec: docs/specs/serving.md#acceptance, F19. download: the run (found by its id's prefix) with gold_renders.py's own
join on the copy: every element the service reranked (a rerank_score on its candidates) with 2 or more candidates
becomes a question in the gold questions' shape, its candidates' boxes relative to the annotated render, and the
service's rank 1 as `answer_unit` (a reference, not a human pick); every page becomes a line of pages.jsonl with its
clean render and the boxes the service's YOLO recorded on it (`drawing` units, relative to the clean render). The
renders come from the client's Blob as prepare_renders.py fetches them (each account's key in memory). Writes
<out>/<env>/<key>, <out>/questions.jsonl, <out>/pages.jsonl and <out>/manifest.json.
upload: the renders under s3://lab-lake/renders/<env>/ beside the gold set's, the three files under
renders/doc-<run prefix>/, every object read back by sha256 (prepare_renders.py's client)."""
import collections
import csv
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rows(path):
    with open(path, newline="") as f:
        yield from csv.DictReader(f)


def download(copy, prefix, out):
    pr, gr = load("prepare_renders"), load("gold_renders")
    out = Path(out)
    g = gr.build(copy)
    csv.field_size_limit(10**9)
    hits = [(e, r) for e in ("dev", "stg") for r in rows(f"{copy}/{e}_svc/document_run.csv") if r["id"].startswith(prefix)]
    if len(hits) != 1:
        sys.exit(f"{prefix}: {len(hits)} runs match")
    env, run = hits[0]
    rid = run["id"]
    mc = [c for c in rows(f"{copy}/{env}_svc/match_candidate.csv") if c["run_id"] == rid]
    names = {r["code"]: r["name"] for r in rows(f"{copy}/{env}_odoo/ocr_element.csv")}
    by = collections.defaultdict(list)
    for c in mc:
        by[c["element_code"]].append(c)
    qs = []
    for code in sorted(by):
        cl = by[code]
        if len(cl) < 2 or not any(c["rerank_score"] for c in cl):
            continue
        first = next(c["unit_id"] for c in cl if c["rank"] == "1")
        cands = []
        for c in cl:
            u = g["uid"][(rid, c["unit_id"])]
            pg = g["pages"][(rid, int(u["page_index"]))]
            cands.append({"unit_id": u["unit_id"], "page": int(u["page_index"]), "render_env": pg[0],
                          "render_key": pg[1], "box": [round(x, 6) for x in g["rel_unit"](u, "annot")]})
        qs.append({"id": f"d{len(qs):03d}", "env": env, "result_id": rid, "run_id": rid, "element_code": code,
                   "element_name": names.get(code), "answer_unit": first, "service_first": True, "candidates": cands})
    units = [u for (r, _), u in g["uid"].items() if r == rid]
    pages = []
    for (r, i), (e, annot, clean, dpi) in sorted(g["pages"].items()):
        if r != rid:
            continue
        boxes = [[round(x, 6) for x in g["rel_unit"](u, "clean")] for u in units
                 if int(u["page_index"]) == i and u["kind"] == "drawing"]
        pages.append({"page": i, "render_env": e, "clean_key": clean, "dpi": int(dpi), "recorded_boxes": boxes})
    need = {c["render_key"]: c["render_env"] for q in qs for c in q["candidates"]}
    need |= {p["clean_key"]: p["render_env"] for p in pages}
    print(f"run {rid[:8]} ({env}): {len(pages)} pages, {sum(len(p['recorded_boxes']) for p in pages)} recorded YOLO "
          f"boxes on pages {[p['page'] + 1 for p in pages if p['recorded_boxes']]}; {len(qs)} reranked elements, "
          f"candidates {sorted(len(q['candidates']) for q in qs)}; renders to fetch {len(need)}")
    results = pr.fetch_all(need, out)
    files = [{"key": k, "env": e, "object": f"{pr.PREFIX}{e}/{k}", "bytes": (out / e / k).stat().st_size,
              "sha256": pr.sha256(out / e / k)} for k, e in sorted(need.items())]
    doc = f"{pr.PREFIX}doc-{prefix}/"
    for name, lines in (("questions.jsonl", qs), ("pages.jsonl", pages)):
        with open(out / name, "w") as f:
            for x in lines:
                f.write(json.dumps(x, sort_keys=True) + "\n")
    manifest = {"copy": Path(copy).name, "run": rid, "gold_snapshot": f"none: document {rid[:8]}", "files": files,
                "questions": {"object": f"{doc}questions.jsonl", "count": len(qs), "sha256": pr.sha256(out / "questions.jsonl")},
                "pages": {"object": f"{doc}pages.jsonl", "count": len(pages), "sha256": pr.sha256(out / "pages.jsonl")}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    (out / "prefix").write_text(doc)
    print(f"{results}; renders {len(files)}, {sum(x['bytes'] for x in files):,} bytes; questions sha256 "
          f"{manifest['questions']['sha256'][:16]}, pages sha256 {manifest['pages']['sha256'][:16]}")


def upload(out):
    pr = load("prepare_renders")
    out = Path(out)
    doc = (out / "prefix").read_text()
    m = json.loads((out / "manifest.json").read_text())
    items = [(out / f["env"] / f["key"], f["object"], f["sha256"]) for f in m["files"]]
    items += [(out / n, f"{doc}{n}", hashlib.sha256((out / n).read_bytes()).hexdigest())
              for n in ("questions.jsonl", "pages.jsonl", "manifest.json")]
    pr.put_all(items)


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "download":
        download(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) == 3 and sys.argv[1] == "upload":
        upload(sys.argv[2])
    else:
        sys.exit(__doc__.split("\n\n")[1])
