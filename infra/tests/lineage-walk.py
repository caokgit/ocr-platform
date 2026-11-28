"""F14's lineage walk: one detector response and one gateway answer, each followed back through their records.

    KUBECONFIG=$PWD/.scratch_kube/config UV_CACHE_DIR=$PWD/.scratch_uv \
      ~/.local/bin/uv run -q --no-project --with numpy==2.3.5 --with pillow==12.0.0 \
      python -I infra/tests/lineage-walk.py <page.jpg> <gate report run id>

Spec: docs/specs/serving.md#acceptance, F14, and #the-one-rule ("every response names the weights, prompt and
deployment that made it"). Needs Triton up with any free card (serve.py up triton) and the gateway. Opens three
port-forwards (Triton 18000, the gateway 14000, MLflow 5000: MLflow's Host guard allows localhost:5000 only); the
gateway's master key is read from its Secret into this process, never printed.

Detector: Triton's response names its model and version -> the variant's config.pbtxt parameters (MLflow version,
weights sha256, commit, TensorRT) -> the registry's version and its tags (the weights sha256 again, the gate run) ->
the gate run (the test split it scored) and the serving build run (the files' sha256).
Gateway: one line of the report's answers -> its prompt sha256 (equal to the prompt file in Git), the deployment and
the provider's response id -> the gateway's spend log row with that id (key alias, deployment, tokens, spend) -> the
report's tags (gold snapshot id, questions sha256, verdict).
"""
import base64
import hashlib
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = str(ROOT / ".toolchain" / "bin" / "kubectl")
VARIANT = "detector_trt_fp16"


def forward(ns, svc, local, remote):
    p = subprocess.Popen([KUBECTL, "port-forward", "-n", ns, f"svc/{svc}", f"{local}:{remote}"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    line = p.stdout.readline()
    if not line.startswith("Forwarding from"):
        p.terminate()
        sys.exit(f"port-forward {svc}: {line.strip()}")
    return p


def call(url, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"),
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def mlflow(path, **q):
    return call(f"http://localhost:5000/api/2.0/mlflow/{path}?{urllib.parse.urlencode(q)}")


def tags(run_id):
    return {t["key"]: t["value"] for t in mlflow("runs/get", run_id=run_id)["run"]["data"].get("tags", [])}


def letterbox(path, size=640):
    im = Image.open(path).convert("RGB")
    r = min(size / im.width, size / im.height)
    im = im.resize((round(im.width * r), round(im.height * r)))
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return (np.asarray(canvas, dtype=np.float32) / 255.0).transpose(2, 0, 1)[None]


def detector(page):
    t = "http://127.0.0.1:18000/v2"
    call(f"{t}/repository/models/{VARIANT}/load", {})
    cfg = call(f"{t}/models/{VARIANT}/config")
    params = {k: v["string_value"] for k, v in cfg.get("parameters", {}).items()}
    x = letterbox(page)
    out = call(f"{t}/models/{VARIANT}/infer", {"inputs": [{"name": "images", "shape": list(x.shape),
                                                         "datatype": "FP32", "data": x.ravel().tolist()}]})
    o = out["outputs"][0]
    scores = np.asarray(o["data"], dtype=np.float32).reshape(o["shape"])[0, 4]
    print(f"1. Triton answered {page.name}: model {out['model_name']} version {out['model_version']}, output "
          f"{o['name']} {o['shape']}, {int((scores >= 0.65).sum())} candidate boxes at confidence 0.65 before NMS")
    print("2. its config.pbtxt: " + ", ".join(f"{k} {str(v)[:16]}" for k, v in sorted(params.items())))
    mv = mlflow("model-versions/get", name="region-detector", version=out["model_version"])["model_version"]
    mt = {x["key"]: x["value"] for x in mv.get("tags", [])}
    same = mt.get("weights_sha256") == params.get("weights_sha256")
    alias = mlflow("registered-models/alias", name="region-detector", alias="champion")["model_version"]["version"]
    print(f"3. registry region-detector version {mv['version']} (@champion is {alias}): weights {mt.get('weights_file')}, "
          f"sha256 {mt.get('weights_sha256', '')[:16]} {'EQUAL to' if same else 'DIFFERENT from'} the served one; "
          f"dataset {mt.get('dataset')}")
    run = mlflow("runs/get", run_id=mt["gate_run_id"])["run"]
    g = {t["key"]: t["value"] for t in run["data"].get("tags", [])}
    gp = {x["key"]: x["value"] for x in run["data"].get("params", [])}
    print(f"4. its gate run {mt['gate_run_id'][:8]} ({run['info']['run_name']}): result {g.get('result')}, dataset "
          f"{gp.get('dataset')}, test split sha256 {gp.get('test_split_sha256', '')[:16]}, margin "
          f"{gp.get('margin_mAP50_95')}, champion version {gp.get('champion_version')}")
    b = tags(mt["serving_build_run_id"])
    print(f"5. its serving build run {mt['serving_build_run_id'][:8]}: " + ", ".join(
        f"{k} {b[k][:16]}" for k in sorted(b) if any(w in k for w in ("sha256", "tensorrt", "commit", "calibration"))))
    return same


def gateway(report, master):
    lines = [json.loads(x) for x in urllib.request.urlopen(
        f"http://localhost:5000/get-artifact?path=answers/answers-candidate.jsonl&run_uuid={report}", timeout=60)]
    a = next(x for x in lines if x["status"] == 200)
    prompt = ROOT / "pipelines" / "rerank" / "prompts" / a["prompt_file"]
    git_sha = hashlib.sha256(prompt.read_bytes()).hexdigest()
    print(f"6. answer to question {a['question']} in report {report[:8]}: route {a['route']}, first {a['first']} "
          f"(correct {a['correct']}), deployment {a['deployment']}, response id {a['response_id'][:24]}..., prompt "
          f"{a['prompt_file']} sha256 {a['prompt_sha256'][:16]} {'EQUAL to' if git_sha == a['prompt_sha256'] else 'DIFFERENT from'} Git's")
    row = None
    for _ in range(3):
        logs = call("http://127.0.0.1:14000/spend/logs?summarize=false", headers={"Authorization": f"Bearer {master}"})
        row = next((x for x in (logs if isinstance(logs, list) else logs.get("data", []))
                    if x.get("request_id") == a["response_id"]), None)
        if row:
            break
        time.sleep(5)
    md = (row or {}).get("metadata") or {}
    print(f"7. the gateway's spend log row {('found: key ' + str(md.get('user_api_key_alias')) + ', name ' + str(row.get('model_group')) + ', deployment ' + str(row.get('model_id')) + ', tokens ' + str(row.get('prompt_tokens')) + '+' + str(row.get('completion_tokens')) + ', spend ' + str(row.get('spend'))) if row else 'NOT FOUND'}")
    r = tags(report)
    print(f"8. report {report[:8]}: kind {r.get('kind')}, verdict {r.get('verdict')}, gold snapshot "
          f"{r.get('gold_snapshot')}, questions sha256 {r.get('questions_sha256', '')[:16]}, scores sha256 "
          f"{r.get('scores_sha256', '')[:16]}, champion report {r.get('champion_report', '')[:8]}")
    return row is not None and git_sha == a["prompt_sha256"]


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n\n")[1])
    page, report = Path(sys.argv[1]), sys.argv[2]
    master = base64.b64decode(subprocess.run(
        [KUBECTL, "get", "secret", "litellm-keys", "-n", "lab-serve", "-o", "jsonpath={.data.master}"],
        capture_output=True, text=True, check=True).stdout).decode()
    pfs = []
    try:
        for args in (("lab-serve", "triton", 18000, 8000), ("lab-serve", "litellm", 14000, 4000),
                     ("mlflow", "mlflow", 5000, 5000)):
            pfs.append(forward(*args))
        ok = detector(page) & gateway(report, master)
        print("lineage walk: " + ("complete" if ok else "BROKEN"))
        sys.exit(0 if ok else 1)
    finally:
        for p in pfs:
            p.terminate()


if __name__ == "__main__":
    main()
