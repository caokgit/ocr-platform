#!/usr/bin/env python3
"""F19's detector half: one service run's pages through Triton, the boxes compared with the ones the service recorded.

    python document_detect.py        # in the Ultralytics image, Triton up (serve.py up triton or up both)

Spec: docs/specs/serving.md#acceptance, F19. Reads renders/doc-<run>/manifest.json and pages.jsonl (made on the laptop
by pipelines/rerank/prepare_document.py, sha256 checked), fetches each page's clean render, sends it once to the
variant through tritonclient to read the response's model and version (they must name @champion's version), then runs
Ultralytics' predict through Triton at the service's setting (imgsz 640, confidence 0.65, IoU 0.3) and matches the
boxes, relative to the page, to the run's recorded YOLO boxes at IoU 0.5 (greedy, best first). Prints one line a page
and a summary, and writes an MLflow run (experiment region-detector-serving, kind document-detect).
Settings: TRITON_URL, VARIANT (detector_trt_fp16), DOC (renders/doc-01a15494/), the MLflow and S3 settings.
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, "/detector")
import gate  # noqa: E402
import labio  # noqa: E402

WORK = Path(os.environ.get("WORK", "/work"))
MODEL = "region-detector"
MATCH_IOU = 0.5


def iou(a, b):
    ix, iy = max(0, min(a[2], b[2]) - max(a[0], b[0])), max(0, min(a[3], b[3]) - max(a[1], b[1]))
    un = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / un if un > 0 else 0.0


def match(found, recorded):
    pairs = sorted(((iou(f, r), i, j) for i, f in enumerate(found) for j, r in enumerate(recorded)), reverse=True)
    used_f, used_r, ious = set(), set(), []
    for v, i, j in pairs:
        if v < MATCH_IOU or i in used_f or j in used_r:
            continue
        used_f.add(i)
        used_r.add(j)
        ious.append(v)
    return ious


def load(s3, key, sha=None):
    raw = s3.get_object(Bucket="lab-lake", Key=key)["Body"].read()
    if sha and hashlib.sha256(raw).hexdigest() != sha:
        sys.exit(f"{key}: sha256 differs from the manifest")
    return raw


def main():
    import tritonclient.http as http
    from mlflow import MlflowClient
    from ultralytics import YOLO
    import ultralytics.utils as ul
    ul.SETTINGS.update(weights_dir=str(WORK), runs_dir=str(WORK / "runs"), sync=False)
    url = os.environ.get("TRITON_URL", "http://triton.lab-serve.svc:8000")
    variant = os.environ.get("VARIANT", "detector_trt_fp16")
    doc = os.environ.get("DOC", "renders/doc-01a15494/")
    client = http.InferenceServerClient(url.split("://", 1)[1])
    if not client.is_server_ready():
        sys.exit(f"Triton at {url} is not ready: start it first (infra/scripts/serve.py up triton)")
    for m in client.get_model_repository_index():
        if m.get("state") == "READY" and m["name"] != variant:
            client.unload_model(m["name"])
    client.load_model(variant)
    champion = MlflowClient().get_model_version_by_alias(MODEL, "champion").version
    s3 = labio.s3()
    manifest = json.loads(load(s3, f"{doc}manifest.json"))
    pages = [json.loads(x) for x in load(s3, manifest["pages"]["object"], manifest["pages"]["sha256"]).decode().splitlines()]
    shas = {f["key"]: f["sha256"] for f in manifest["files"]}
    model = YOLO(f"{url}/{variant}", task="detect")
    rows, t0 = [], time.monotonic()
    for p in pages:
        path = WORK / "pages" / p["clean_key"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(load(s3, f"renders/{p['render_env']}/{p['clean_key']}", shas.get(p["clean_key"])))
        inp = http.InferInput("images", [1, 3, 640, 640], "FP32")
        inp.set_data_from_numpy(np.zeros((1, 3, 640, 640), np.float32))
        resp = client.infer(variant, [inp]).get_response()
        t = time.perf_counter()
        r = model.predict(str(path), imgsz=640, conf=gate.SERVICE["conf"], iou=gate.SERVICE["iou"], verbose=False,
                          device="cpu")[0]
        ms = (time.perf_counter() - t) * 1000
        found = [list(map(float, b)) for b in r.boxes.xyxyn.tolist()]
        ious = match(found, p["recorded_boxes"])
        row = {"page": p["page"] + 1, "model": resp["model_name"], "version": resp["model_version"],
               "found": len(found), "recorded": len(p["recorded_boxes"]), "matched": len(ious),
               "mean_iou": round(sum(ious) / len(ious), 3) if ious else None, "ms": round(ms, 1),
               "confidences": [round(float(c), 3) for c in r.boxes.conf.tolist()]}
        rows.append(row)
        print(f"page {row['page']:>2}: {resp['model_name']} v{resp['model_version']}; found {row['found']}, recorded "
              f"{row['recorded']}, matched at IoU {MATCH_IOU} {row['matched']}" +
              (f" (mean IoU {row['mean_iou']})" if ious else "") + f"; {ms:.0f} ms", flush=True)
    ran = [x for x in rows if x["recorded"]]
    summary = {"run": manifest["run"], "variant": variant, "champion_version": champion,
               "versions": sorted({x["version"] for x in rows}), "version_ok": {x["version"] for x in rows} == {str(champion)},
               "pages": len(rows), "recorded": sum(x["recorded"] for x in rows),
               "matched": sum(x["matched"] for x in ran), "found_on_recorded_pages": sum(x["found"] for x in ran),
               "found_elsewhere": sum(x["found"] for x in rows if not x["recorded"]),
               "pages_sha256": manifest["pages"]["sha256"], "seconds": round(time.monotonic() - t0, 1)}
    print(json.dumps(summary))
    if os.environ.get("MLFLOW_TRACKING_URI"):
        import mlflow
        mlflow.set_experiment("region-detector-serving")
        with mlflow.start_run(run_name=f"document-{manifest['run'][:8]}") as run:
            mlflow.set_tags({"kind": "document-detect", "run": manifest["run"], "variant": variant,
                             "served_version": ",".join(summary["versions"]),
                             "lab/git-commit": os.environ.get("LAB_GIT_COMMIT", ""),
                             "argo_workflow": os.environ.get("ARGO_WORKFLOW", "")})
            mlflow.log_dict({"summary": summary, "pages": rows}, "document.json")
            print(f"MLflow run {run.info.run_id} in region-detector-serving")
    if not summary["version_ok"]:
        sys.exit("a response named another version than @champion's")


if __name__ == "__main__":
    main()
