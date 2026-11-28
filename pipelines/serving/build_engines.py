#!/usr/bin/env python3
"""The detector's four variants from one .pt, in two stages that share the workflow's volume ($SHARED).

    python build_engines.py export   # the Ultralytics image, on the CPU: ONNX FP32, FP16 (AutoCast), INT8 (Q/DQ)
    python build_engines.py plans    # the Triton image, on GPU 1: three TensorRT plans by its own trtexec

Spec: docs/specs/serving.md#decisions, row 2 (and F6 for the calibration pages). `export` reads VERSION (from
sync_champion.py resolve), DATASET, the S3 and MLflow settings, CALIB_PAGES, CALIB_SEED; `plans` reads MIN_FREE_MIB
and uses the standard library only (the Triton image has no other Python package). Each stage writes a JSON record
next to its files; sync_champion.py publish turns both into the repository and the MLflow run.
"""

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SHARED = Path(os.environ.get("SHARED", "/shared"))
WORK = Path(os.environ.get("WORK", "/work"))
MODEL = "region-detector"
PRECISIONS = ("fp32", "fp16", "int8")
CARD_BUSY = 75


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def calibration_pages(manifest, test_pages, n, seed):
    """n pages drawn with a fixed seed from the copy's pages outside the test list (F6)."""
    every = sorted(f"images/{i['split']}/{i['file']}" for i in manifest["images"])
    test = set(test_pages)
    pool = [p for p in every if p not in test]
    pages = sorted(random.Random(seed).sample(pool, n))
    assert not set(pages) & test
    return pages, len(pool)


def export():
    import onnx
    from mlflow import MlflowClient

    sys.path.insert(0, "/detector")
    import gate
    import labio
    from gate_step import weights_of

    version = os.environ["VERSION"]
    out = SHARED / "onnx"
    out.mkdir(parents=True, exist_ok=True)
    mv, pt = weights_of(MlflowClient(), version, WORK / "weights")
    digest = sha256(pt)
    if mv.tags.get("weights_sha256") and mv.tags["weights_sha256"] != digest:
        sys.exit(f"version {version}: the weights' sha256 {digest} differs from its tag")

    # the calibration pages (F6): from the copy's manifest, outside the frozen test split
    s3, dataset = labio.s3(), os.environ["DATASET"]
    test = gate.test_pages(None, labio.test_list(s3, dataset, WORK))  # sha256 checked against the frozen split
    copy = WORK / "data" / dataset
    labio.fetch(s3, f"datasets/ultralytics/{dataset}/manifest.json", copy / "manifest.json")
    manifest = json.loads((copy / "manifest.json").read_text())
    n, seed = int(os.environ.get("CALIB_PAGES", "500")), int(os.environ.get("CALIB_SEED", "0"))
    pages, pool = calibration_pages(manifest, test, n, seed)
    listing = "".join(f"{p}\n" for p in pages)
    labio.fetch_copy(s3, dataset, copy, only=pages)
    (out / "calibration.txt").write_text(listing)
    (WORK / "calib.txt").write_text("".join(f"{copy / p}\n" for p in pages))
    (WORK / "calib.yaml").write_text(f"train: {WORK / 'calib.txt'}\nval: {WORK / 'calib.txt'}\nnames:\n  0: item\n")
    print(f"calibration: {len(pages)} of {pool} non-test pages, seed {seed}, sha256 "
          f"{hashlib.sha256(listing.encode()).hexdigest()}; in the test list: {len(set(pages) & set(test))}", flush=True)

    import ultralytics.utils as ul
    from ultralytics import YOLO
    ul.SETTINGS.update(weights_dir=str(WORK), runs_dir=str(WORK / "runs"), datasets_dir=str(WORK / "data"), sync=False)
    os.chdir(WORK)
    started = time.time()
    fp32 = Path(YOLO(str(pt)).export(format="onnx", imgsz=640, batch=1, device="cpu", simplify=True))
    model = onnx.load(str(fp32))
    meta = {p.key: p.value for p in model.metadata_props}
    io = {"input": [(i.name, [d.dim_value for d in i.type.tensor_type.shape.dim]) for i in model.graph.input],
          "output": [(o.name, [d.dim_value for d in o.type.tensor_type.shape.dim]) for o in model.graph.output]}
    print(f"ONNX FP32: {io}, end2end {meta.get('end2end')}, opset {model.opset_import[0].version}", flush=True)

    # FP16 and INT8 baked into the graph by Ultralytics' own ModelOpt path (TensorRT 11 has no precision flags)
    from ultralytics.cfg import get_cfg
    from ultralytics.data.build import build_dataloader, build_yolo_dataset
    from ultralytics.data.utils import check_det_dataset
    from ultralytics.utils.export.engine import modelopt_quantize_onnx
    fp16 = Path(modelopt_quantize_onnx(str(fp32), 16, prefix="FP16:"))
    cfg = get_cfg(overrides={"imgsz": 640, "batch": 10, "task": "detect", "mode": "export"})
    data = check_det_dataset(str(WORK / "calib.yaml"))
    loader = build_dataloader(build_yolo_dataset(cfg, data["val"], 10, data, mode="val"), batch=10, workers=0,
                              drop_last=True)
    # INT8: Ultralytics' own whole-model ModelOpt call (max calibration on the CPU; ModelOpt drops each image's
    # activations after computing its ranges). Not calibrate_per_node: one pass over every node per image, 500 passes.
    int8 = Path(modelopt_quantize_onnx(str(fp32), 8, loader, prefix="INT8:"))
    files = {}
    for precision, f in zip(PRECISIONS, (fp32, fp16, int8)):
        dest = out / f"{precision}.onnx"
        shutil.move(f, dest)  # /work and /shared are different volumes
        files[precision] = {"file": dest.name, "bytes": dest.stat().st_size, "sha256": sha256(dest)}
    from importlib.metadata import version as dist_version
    record = {"version": version, "weights_sha256": digest, "weights_file": pt.name, "dataset": dataset,
              "metadata": meta, "io": io, "files": files, "seconds": round(time.time() - started, 1),
              "calibration": {"pages": len(pages), "pool": pool, "seed": seed, "in_test": 0,
                              "sha256": hashlib.sha256(listing.encode()).hexdigest()},
              "packages": {p: dist_version(p) for p in ("ultralytics", "torch", "nvidia-modelopt", "onnx",
                                                         "onnxruntime-gpu", "onnxslim")}}
    (out / "export.json").write_text(json.dumps(record, indent=1))
    print(json.dumps({k: record[k] for k in ("version", "files", "calibration", "packages", "seconds")}), flush=True)


def card():
    q = subprocess.run(["nvidia-smi", "--query-gpu=name,uuid,memory.free,memory.total", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, check=True).stdout.splitlines()[0]
    name, uuid, free, total = (x.strip() for x in q.split(","))
    minors = sorted(p.name for p in Path("/dev").glob("nvidia[0-9]*"))
    return {"gpu_name": name, "gpu_uuid": uuid, "gpu_free_mib_at_start": int(free), "gpu_total_mib": int(total),
            "device": " ".join(minors)}


def plans():
    c = card()
    print(json.dumps(c), flush=True)
    floor = int(os.environ.get("MIN_FREE_MIB", "2000"))
    if c["gpu_free_mib_at_start"] < floor:
        print(f"card busy: {c['gpu_free_mib_at_start']} MiB free, the floor is {floor} MiB; not starting", flush=True)
        sys.exit(CARD_BUSY)
    src, out = SHARED / "onnx", SHARED / "plans"
    out.mkdir(parents=True, exist_ok=True)
    built, versions = {}, set()
    for precision in PRECISIONS:
        plan = out / f"{precision}.plan"
        started = time.time()
        r = subprocess.run(["trtexec", f"--onnx={src / f'{precision}.onnx'}", f"--saveEngine={plan}", "--skipInference"],
                           capture_output=True, text=True)
        log = r.stdout + r.stderr
        (out / f"{precision}.trtexec.log").write_text(log)
        if r.returncode or not plan.exists():
            print(log[-4000:], flush=True)
            sys.exit(f"trtexec {precision}: exit {r.returncode}")
        m = re.search(r"\[TensorRT v(\d+)\] \[b(\d+)\]", log)
        v = f"{int(m.group(1)) // 10000}.{int(m.group(1)) // 100 % 100}.{int(m.group(1)) % 100}.{m.group(2)}" if m else "?"
        versions.add(v)
        built[precision] = {"file": plan.name, "bytes": plan.stat().st_size, "sha256": sha256(plan),
                            "seconds": round(time.time() - started, 1), "tensorrt": v}
        print(f"{precision}: {plan.stat().st_size:,} bytes in {built[precision]['seconds']} s, TensorRT {v}", flush=True)
    record = {"card": c, "plans": built, "tensorrt_version": versions.pop() if len(versions) == 1 else sorted(versions)}
    (out / "plans.json").write_text(json.dumps(record, indent=1))
    print(json.dumps(record), flush=True)


if __name__ == "__main__":
    {"export": export, "plans": plans}[sys.argv[1]]()
