"""The rerank gate's inputs, made on the laptop: the page renders its candidates need, copied from the client's Blob into
s3://lab-lake/renders/ with a manifest of sha256s, and the gold set's real choices as one questions file.

    AZURE_CONFIG_DIR=$PWD/.scratch_az python3 -I pipelines/rerank/prepare_renders.py download data/snapshots/<copy id> data/renders
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I pipelines/rerank/prepare_renders.py upload data/renders

Spec: docs/specs/serving.md#decisions (row 9) and #the-gold-set-gate. The picks are gold_renders.py's (gold.py's V6
join on the same copy, so B10's 200 picks, 172 kept); a question is a pick whose element has 2 or more candidates
with the pick among them. Each candidate carries its render's key and its unit's box relative to that render.

download: each storage account's key is read once into this process (`az storage account keys list`) and handed to
`az storage blob download` through AZURE_STORAGE_KEY in its environment, never on a command line or printed; files
already present and not empty are kept. Writes <out>/<env>/<blob key>, <out>/manifest.json and
<out>/questions.jsonl.
upload: a port-forward to SeaweedFS, signed with the Secret lab-data/lab-s3's key held in memory, by split_upload.py's
own client; a file whose object already has its size is skipped, so a rerun sends nothing; every object is then read
back and its sha256 compared with the manifest's."""
import collections
import csv
import concurrent.futures as cf
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ACC = {"dev": ("<client-dev-subscription>", "<client-dev-storage>"), "stg": ("<client-stg-subscription>", "<client-stg-storage>")}
CONTAINER = "garment spec-artifacts"
GOLD_SNAPSHOT = "4822107291937725850"   # gold.human_picks built from the same copy (docs/runbooks/data-path.md#5)
PREFIX = "renders/"


def gold(copy):
    spec = importlib.util.spec_from_file_location("gold_renders", HERE / "gold_renders.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build(copy)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def questions(copy, g):
    names = {}
    for e in ("dev", "stg"):
        with open(f"{copy}/{e}_odoo/ocr_element.csv", newline="") as f:
            for r in csv.DictReader(f):
                names[(e, r["code"])] = r["name"]
    out = []
    for n, p in enumerate(g["picks"]):
        cl = g["cands"].get((p["run_id"], p["element_code"]), [])
        units = [u for u in (g["uid"].get((p["run_id"], uid)) for _, uid in cl) if u]
        if len(units) < 2 or p["unit_id"] not in {u["unit_id"] for u in units}:
            continue
        cands = []
        for u in units:
            pg = g["pages"][(p["run_id"], int(u["page_index"]))]
            cands.append({"unit_id": u["unit_id"], "page": int(u["page_index"]), "render_env": pg[0],
                          "render_key": pg[1], "box": [round(x, 6) for x in g["rel_unit"](u, "annot")]})
        out.append({"id": f"q{n:03d}", "env": p["env"], "result_id": p["result_id"], "run_id": p["run_id"],
                    "element_code": p["element_code"], "element_name": names.get((p["env"], p["element_code"])),
                    "answer_unit": p["unit_id"], "service_first": p["picked_first"], "candidates": cands})
    return out


def fetch_all(need, out):
    """Each render {key: env} from the client's Blob into out/<env>/<key>, each account's key held in memory; a file
    already present and not empty is kept. Returns the count of each outcome; exits on any failure."""
    keys = {}
    for env in sorted(set(need.values())):
        sub, acc = ACC[env]
        r = subprocess.run(["az", "storage", "account", "keys", "list", "--subscription", sub, "--account-name", acc,
                            "--query", "[0].value", "-o", "tsv", "--only-show-errors"], capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"{env}: keys list failed: {r.stderr.strip().splitlines()[-1][:160]}")
        keys[env] = r.stdout.strip()

    def fetch(item):
        key, env = item
        path = out / env / key
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 0:
            return "kept"
        sub, acc = ACC[env]
        r = subprocess.run(["az", "storage", "blob", "download", "--subscription", sub, "--account-name", acc,
                            "--container-name", CONTAINER, "--name", key, "--file", str(path), "--no-progress",
                            "--only-show-errors", "-o", "none"], capture_output=True, text=True,
                           env={**os.environ, "AZURE_STORAGE_KEY": keys[env]}, timeout=300)
        if r.returncode:
            path.unlink(missing_ok=True)
            return "failed: " + r.stderr.strip().splitlines()[-1][:160]
        return "downloaded"

    with cf.ThreadPoolExecutor(6) as ex:
        results = dict(zip(need, ex.map(fetch, need.items())))
    counts = dict(collections.Counter(v if not v.startswith("failed") else "failed" for v in results.values()))
    bad = {k: v for k, v in results.items() if v.startswith("failed")}
    if bad:
        sys.exit("\n".join(f"{k}: {v}" for k, v in list(bad.items())[:5]))
    return counts


def download(copy, out):
    out = Path(out)
    g = gold(copy)
    qs = questions(copy, g)
    need = dict(g["need"])   # every pick with a candidate (192), so a single-candidate pick can be shown too
    asked = {c["render_key"] for q in qs for c in q["candidates"]}
    assert asked <= set(need), "a question needs a render outside the gold set's"
    print(f"picks {len(g['picks'])}; real choices {len(qs)} from {len({q['result_id'] for q in qs})} results; "
          f"renders {len(need)} {dict(collections.Counter(need.values()))}, of which the real choices ask {len(asked)}")
    print(fetch_all(need, out))
    files = [{"key": k, "env": e, "account": ACC[e][1], "object": f"{PREFIX}{e}/{k}",
              "bytes": (out / e / k).stat().st_size, "sha256": sha256(out / e / k)} for k, e in sorted(need.items())]
    with open(out / "questions.jsonl", "w") as f:
        for q in qs:
            f.write(json.dumps(q, sort_keys=True) + "\n")
    manifest = {"copy": Path(copy).name, "gold_snapshot": GOLD_SNAPSHOT, "container": CONTAINER, "files": files,
                "questions": {"object": f"{PREFIX}questions.jsonl", "count": len(qs),
                              "sha256": sha256(out / "questions.jsonl")}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    print(f"renders {len(files)}, {sum(x['bytes'] for x in files):,} bytes; questions {len(qs)}, "
          f"sha256 {manifest['questions']['sha256']}; manifest sha256 {sha256(out / 'manifest.json')}")
    ncand = sorted(len(q["candidates"]) for q in qs)
    print(f"candidates per question: median {ncand[len(ncand) // 2]}, max {ncand[-1]}; "
          f"sheets of 2: {sum((n + 1) // 2 for n in ncand)}; the service's first pick kept in "
          f"{sum(q['service_first'] for q in qs)} of {len(qs)}")


def put_all(items):
    """Each (path, object, sha256) into the bucket through a port-forward, signed with lab-data/lab-s3's key held in
    memory (split_upload.py's client); an object that already has the file's size is skipped; every object is read
    back and its sha256 compared."""
    spec = importlib.util.spec_from_file_location("split_upload", ROOT / "pipelines" / "dataset" / "split_upload.py")
    su = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(su)   # its S3 client (SigV4 by the standard library) and the lab-s3 key, in memory
    pf = subprocess.Popen([su.KUBECTL, "port-forward", "-n", "lab-data", "svc/seaweedfs-all-in-one", f"{su.PORT}:8333"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = pf.stdout.readline()
        if not line.startswith("Forwarding from"):
            sys.exit(f"port-forward did not open: {line.strip()}")
        s3 = su.S3(*su.s3_key())
        sent = skipped = 0
        for path, key, want in items:
            body = path.read_bytes()
            if s3.size(key) == len(body):
                skipped += 1
            else:
                s3.put(key, body)
                sent += len(body)
        bad = 0
        for path, key, want in items:   # read every object back: its sha256 must be the manifest's
            status, _, data = s3._call("GET", key)
            bad += status != 200 or hashlib.sha256(data).hexdigest() != want
        print(f"{len(items)} objects under s3://{su.BUCKET}/: {sent:,} bytes sent, {skipped} already there; "
              f"read back: {len(items) - bad} match the manifest's sha256, {bad} differ")
        if bad:
            sys.exit("an object differs from its file")
    finally:
        pf.terminate()


def upload(out):
    out = Path(out)
    m = json.loads((out / "manifest.json").read_text())
    items = [(out / f["env"] / f["key"], f["object"], f["sha256"]) for f in m["files"]]
    items += [(out / "questions.jsonl", m["questions"]["object"], m["questions"]["sha256"]),
              (out / "manifest.json", f"{PREFIX}manifest.json", sha256(out / "manifest.json"))]
    put_all(items)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "download":
        download(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 3 and sys.argv[1] == "upload":
        upload(sys.argv[2])
    else:
        sys.exit(__doc__.split("\n\n")[1])
