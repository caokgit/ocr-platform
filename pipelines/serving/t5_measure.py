#!/usr/bin/env python3
"""T5's table: today's CPU and the four Triton variants on the frozen test split's 341 pages.

    python t5_measure.py cpu      # the .pt on the CPU, in a 2-CPU pod, torch at 2 threads, one page at a time
    python t5_measure.py triton   # each variant loaded alone into Triton: scored, timed, its GPU memory read

Spec: docs/specs/serving.md#decisions, rows 4 and 5; acceptance F2 to F5. Scoring is the 2b gate's own (gate.py:
evaluate, metrics, the same document bootstrap); timing is Ultralytics' predict on one page, given the .pt or a
Triton URL, so the two rows differ only in where the network runs. Runs in the Ultralytics image with requirements.txt.
Settings: TRITON_URL, VARIANTS (comma list), WARMUP, CONCURRENCY ("1,2,4,8"), and the MLflow and S3 settings.
`cpu` writes $SHARED/cpu.json; `triton` reads it and writes the table, report.json and an MLflow run.
"""

import json
import os
import platform
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, "/detector")
import gate  # noqa: E402
import labio  # noqa: E402

SHARED = Path(os.environ.get("SHARED", "/shared"))
WORK = Path(os.environ.get("WORK", "/work"))
MODEL = "region-detector"
VARIANTS = ["detector_onnx_fp32", "detector_trt_fp32", "detector_trt_fp16", "detector_trt_int8"]
REFERENCE = "detector_onnx_fp32"                          # decision 4: T5's rule is against ONNX FP32 on Triton
TOLERANCE = {"detector_trt_fp16": 0.005, "detector_trt_int8": 0.02}
SANITY = 0.002                                            # F3: ONNX FP32 and TensorRT FP32 against the .pt, same input
METRICS_S = 2.5                                           # Triton refreshes its GPU metrics every 2 s
RULE_KEYS = ("mAP50_95", "recall_service")
PREDICT = {"imgsz": 640, "conf": gate.SERVICE["conf"], "iou": gate.SERVICE["iou"], "verbose": False, "device": "cpu"}


def setup():
    """The champion's version and weights, the test pages fetched from the bucket; returns (mv, pt, copy, listing)."""
    from mlflow import MlflowClient
    from gate_step import weights_of
    import ultralytics.utils as ul
    ul.SETTINGS.update(weights_dir=str(WORK), runs_dir=str(WORK / "runs"), sync=False)
    c = MlflowClient()
    champ = c.get_model_version_by_alias(MODEL, "champion")
    mv, pt = weights_of(c, champ.version, WORK / "weights")
    s3, dataset = labio.s3(), os.environ["DATASET"]
    listing = labio.test_list(s3, dataset, WORK)
    pages = gate.test_pages(None, listing)
    copy = WORK / "data" / dataset
    labio.fetch_copy(s3, dataset, copy, only=pages)
    return mv, pt, copy, listing, pages


def timed(model, paths):
    """Milliseconds per page, end to end: read, letterbox, the network, decode, threshold."""
    out = []
    for p in paths:
        t = time.perf_counter()
        model.predict(str(p), **PREDICT)
        out.append((time.perf_counter() - t) * 1000)
    return out


def summary(ms):
    return {"p50_ms": round(float(np.percentile(ms, 50)), 1), "p95_ms": round(float(np.percentile(ms, 95)), 1),
            "mean_ms": round(statistics.fmean(ms), 1), "pages": len(ms)}


def cpu_name():
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.processor()


def cpu():
    import torch
    from ultralytics import YOLO
    mv, pt, copy, _, pages = setup()
    paths = [copy / p for p in pages]
    model = YOLO(str(pt))
    warm = int(os.environ.get("WARMUP", "20"))
    timed(model, paths[:warm])
    # as the service runs it (GARMENT_SPEC_TORCH_THREADS=2); set after the warm-up, since the predictor's first call runs
    # select_device, which sets min(8, os.cpu_count() - 1) threads, and the pod sees the host's 28 CPUs
    torch.set_num_threads(2)
    started = time.perf_counter()
    ms = timed(model, paths)
    wall = time.perf_counter() - started
    assert torch.get_num_threads() == 2, torch.get_num_threads()
    row = {"version": mv.version, "cpu": cpu_name(), "cpus": os.sched_getaffinity(0).__len__(),
           "cgroup_cpu_max": Path("/sys/fs/cgroup/cpu.max").read_text().strip() if Path("/sys/fs/cgroup/cpu.max").exists() else "",
           "torch_threads": torch.get_num_threads(), **summary(ms), "pages_per_s": round(len(ms) / wall, 2)}
    SHARED.mkdir(parents=True, exist_ok=True)
    (SHARED / "cpu.json").write_text(json.dumps(row, indent=1))
    print(json.dumps(row), flush=True)


def metrics_text(url):
    return urllib.request.urlopen(url.replace(":8000", ":8002") + "/metrics", timeout=10).read().decode()


def metric(text, name, **labels):
    """Sum of a Prometheus metric's samples whose labels include the given ones."""
    total = 0.0
    for m in re.finditer(rf"^{name}\{{([^}}]*)\}} ([0-9.eE+-]+)$", text, re.M):
        have = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        if all(have.get(k) == str(v) for k, v in labels.items()):
            total += float(m.group(2))
    return total


def _worker(url, name, paths):
    """One client process: its own Triton client (gevent cannot be shared across threads); returns its timed span."""
    import torch
    from ultralytics import YOLO
    model = YOLO(f"{url}/{name}", task="detect")
    model.predict(paths[0], **PREDICT)
    torch.set_num_threads(1)  # after the first predict, which resets it
    start = time.time()
    timed(model, paths)
    return start, time.time()


def throughput(url, name, paths, concurrency):
    """Pages per second with `concurrency` client processes, over the span from the first start to the last end."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(concurrency, mp_context=mp.get_context("spawn")) as pool:
        spans = list(pool.map(_worker, [url] * concurrency, [name] * concurrency,
                              [[str(p) for p in paths[i::concurrency]] for i in range(concurrency)]))
    return round(len(paths) / (max(e for _, e in spans) - min(s for s, _ in spans)), 2)


def triton():
    import tritonclient.http as http
    import torch
    from ultralytics import YOLO
    torch.set_num_threads(1)  # after Ultralytics' import, which sets min(8, CPUs)
    url = os.environ.get("TRITON_URL", "http://triton.lab-serve.svc:8000")
    host = url.split("://", 1)[1]
    client = http.InferenceServerClient(host)
    if not client.is_server_ready():
        sys.exit(f"Triton at {url} is not ready: start it first (infra/scripts/serve.py up triton)")
    mv, pt, copy, listing, pages = setup()
    paths = [copy / p for p in pages]
    wanted = [v for v in os.environ.get("VARIANTS", ",".join(VARIANTS)).split(",") if v]
    warm, conc = int(os.environ.get("WARMUP", "20")), [int(x) for x in os.environ.get("CONCURRENCY", "1,2,4,8").split(",")]
    out = WORK / "t5"
    out.mkdir(parents=True, exist_ok=True)

    # the .pt as the 2b gate scores it (rect batches, as production's predict pads), then on the served graph's own
    # input, a fixed 640x640 letterbox: F3's reference (spec, decision 4)
    _, scored = gate.evaluate(copy, out, [("pt", str(pt))], listing)
    rows = {"pt": {"scored": scored[0]}}
    saved = gate.DEFAULTS, gate.SERVICE
    gate.DEFAULTS, gate.SERVICE = {**saved[0], "rect": False}, {**saved[1], "rect": False}
    try:
        _, scored = gate.evaluate(copy, out, [("pt_square", str(pt))], listing)
    finally:
        gate.DEFAULTS, gate.SERVICE = saved
    rows["pt_square"] = {"scored": scored[0]}
    for name in wanted:
        for m in client.get_model_repository_index():
            if m.get("state") == "READY":
                client.unload_model(m["name"])
        time.sleep(METRICS_S)
        before = metric(metrics_text(url), "nv_gpu_memory_used_bytes")
        t = time.perf_counter()
        client.load_model(name)
        load_s = round(time.perf_counter() - t, 1)
        cfg = client.get_model_config(name)
        time.sleep(METRICS_S)
        after_load = metric(metrics_text(url), "nv_gpu_memory_used_bytes")
        # F2: the response names the registry version
        inp = http.InferInput("images", [1, 3, 640, 640], "FP32")
        inp.set_data_from_numpy(np.zeros((1, 3, 640, 640), np.float32))
        served = client.infer(name, [inp]).get_response()["model_version"]
        model = YOLO(f"{url}/{name}", task="detect")
        timed(model, paths[:warm])
        torch.set_num_threads(1)  # after the first predict, which resets it
        m0 = metrics_text(url)
        ms = timed(model, paths)
        m1 = metrics_text(url)
        n = metric(m1, "nv_inference_request_success", model=name) - metric(m0, "nv_inference_request_success", model=name)
        queue = (metric(m1, "nv_inference_queue_duration_us", model=name)
                 - metric(m0, "nv_inference_queue_duration_us", model=name)) / max(n, 1) / 1000
        compute = (metric(m1, "nv_inference_compute_infer_duration_us", model=name)
                   - metric(m0, "nv_inference_compute_infer_duration_us", model=name)) / max(n, 1) / 1000
        tput = {c: throughput(url, name, paths, c) for c in conc}
        time.sleep(METRICS_S)
        after_run = metric(metrics_text(url), "nv_gpu_memory_used_bytes")
        _, scored = gate.evaluate(copy, out, [(name, f"{url}/{name}")], listing)
        rows[name] = {"scored": scored[0], "served_version": served, "version_ok": served == str(mv.version),
                      "load_s": load_s, **summary(ms), "throughput": tput,
                      "triton_queue_ms": round(queue, 2), "triton_compute_ms": round(compute, 2),
                      "gpu_mib_loaded": round((after_load - before) / 2**20), "gpu_mib_after_run": round((after_run - before) / 2**20),
                      "precision": cfg.get("parameters", {}).get("precision", {}).get("string_value", ""),
                      "tensorrt": cfg.get("parameters", {}).get("tensorrt_version", {}).get("string_value", "")}
        client.unload_model(name)
        print(json.dumps({name: {k: v for k, v in rows[name].items() if k != "scored"}}), flush=True)

    # every number on the same documents and the same bootstrap draws as the 2b gate
    docs = rows["pt"]["scored"]["docs"]
    assert all(r["scored"]["docs"] == docs for r in rows.values())
    nd = len(docs)
    rng = np.random.default_rng(gate.SEED)
    draws = [rng.integers(0, nd, nd) for _ in range(gate.RESAMPLES)]
    for r in rows.values():
        r["full"] = gate.metrics(r["scored"], np.arange(nd))
        r["boot"] = [gate.metrics(r["scored"], idx) for idx in draws]
    keys = list(rows["pt"]["full"])
    report = {"version": mv.version, "weights_sha256": mv.tags.get("weights_sha256", ""), "pages": len(pages),
              "documents": nd, "test_split_sha256": gate.TEST_SHA256, "resamples": gate.RESAMPLES, "seed": gate.SEED,
              "cpu": json.loads((SHARED / "cpu.json").read_text()) if (SHARED / "cpu.json").exists() else None,
              "rows": {}}
    for name, r in rows.items():
        row = {k: {"value": round(r["full"][k], 4), "interval": gate.interval([b[k] for b in r["boot"]])} for k in keys}
        row.update({k: v for k, v in r.items() if k not in ("scored", "full", "boot")})
        if name not in ("pt", "pt_square"):
            row["vs_pt"] = {k: round(r["full"][k] - rows["pt"]["full"][k], 4) for k in RULE_KEYS}
            row["vs_pt_square"] = {k: round(r["full"][k] - rows["pt_square"]["full"][k], 4) for k in RULE_KEYS}
        if name in TOLERANCE and REFERENCE in rows:
            ref = rows[REFERENCE]
            row["vs_reference"] = {k: {"value": round(r["full"][k] - ref["full"][k], 4),
                                       "interval": gate.interval([b[k] - a[k] for a, b in zip(ref["boot"], r["boot"])])}
                                   for k in RULE_KEYS}
            ok = all(row["vs_reference"][k]["value"] >= -TOLERANCE[name] for k in RULE_KEYS)
            row["verdict"] = f"{'accepted' if ok else 'rejected'} (loss at most {TOLERANCE[name]})"
        elif name in ("detector_onnx_fp32", "detector_trt_fp32"):
            ok = all(abs(row["vs_pt_square"][k]) <= SANITY for k in RULE_KEYS)
            row["verdict"] = f"conversion {'sane' if ok else 'NOT sane'} (within {SANITY} of the .pt on 640x640, F3)"
        report["rows"][name] = row

    lines = [f"T5, region-detector v{mv.version}: {len(pages)} pages of {nd} documents (test split "
             f"{gate.TEST_SHA256[:8]}...); intervals {gate.RESAMPLES} resamples of the documents, seed {gate.SEED}",
             f"{'row':20}{'mAP50-95':>9}{'recall':>8}{'mAP50':>7}{'prec':>7}{'p50 ms':>8}{'p95 ms':>8}"
             f"{'pages/s at ' + ','.join(map(str, conc)):>24}{'GPU MiB':>9}  verdict"]
    cpu_row = report["cpu"]
    pt_row = report["rows"]["pt"]
    def acc(r):
        return f"{r['mAP50_95']['value']:9.3f}{r['recall_service']['value']:8.3f}{r['mAP50']['value']:7.3f}{r['precision_service']['value']:7.3f}"
    pts = report["rows"]["pt_square"]
    lines.append(f"{'.pt on 640x640':20}{acc(pts)}{'':40}  F3's reference (the served input); minus the .pt on rect: "
                 + ", ".join(f"{k} {pts[k]['value'] - pt_row[k]['value']:+.4f}" for k in RULE_KEYS))
    if cpu_row:
        lines.append(f"{'CPU (.pt, 2 CPUs)':20}{acc(pt_row)}{cpu_row['p50_ms']:8.1f}{cpu_row['p95_ms']:8.1f}"
                     f"{str(cpu_row['pages_per_s']):>24}{'-':>9}  today's baseline ({cpu_row['cpu']})")
    for name in wanted:
        r = report["rows"][name]
        lines.append(f"{name:20}{acc(r)}{r['p50_ms']:8.1f}{r['p95_ms']:8.1f}"
                     f"{','.join(str(r['throughput'][c]) for c in conc):>24}{r['gpu_mib_after_run']:9d}  {r['verdict']}")
    for name in wanted:
        r = report["rows"][name]
        if "vs_reference" in r:
            lines.append(f"{name} minus {REFERENCE}: " + ", ".join(
                f"{k} {d['value']:+.4f} [{d['interval'][0]:+.4f}, {d['interval'][1]:+.4f}]" for k, d in r["vs_reference"].items()))
        lines.append(f"{name} minus the .pt on 640x640: " + ", ".join(f"{k} {v:+.4f}" for k, v in r["vs_pt_square"].items())
                     + "; minus the .pt on rect: " + ", ".join(f"{k} {v:+.4f}" for k, v in r["vs_pt"].items())
                     + f"; served version {r['served_version']} ({'= @champion' if r['version_ok'] else 'NOT @champion'});"
                     f" Triton queue {r['triton_queue_ms']} ms, compute {r['triton_compute_ms']} ms per request;"
                     f" GPU MiB on load {r['gpu_mib_loaded']}; load {r['load_s']} s")
    text = "\n".join(lines) + "\n"
    (out / "report.json").write_text(json.dumps(report, indent=1))
    (out / "report.txt").write_text(text)
    print(text, flush=True)

    import mlflow
    mlflow.set_experiment(f"{MODEL}-serving")
    with mlflow.start_run(run_name=f"t5-v{mv.version}"):
        mlflow.log_params({"mlflow_version": mv.version, "pages": len(pages), "documents": nd, "warmup": warm,
                           "concurrency": ",".join(map(str, conc)), "test_split_sha256": gate.TEST_SHA256})
        mlflow.set_tags({"kind": "t5", "git_commit": os.environ.get("LAB_GIT_COMMIT", "unknown"),
                         "argo_workflow": os.environ.get("ARGO_WORKFLOW", ""),
                         **{f"verdict.{n}": report["rows"][n]["verdict"] for n in wanted}})
        for name, r in report["rows"].items():
            mlflow.log_metrics({f"{name}.{k}": r[k]["value"] for k in keys})
            if name not in ("pt", "pt_square"):
                mlflow.log_metrics({f"{name}.p50_ms": r["p50_ms"], f"{name}.p95_ms": r["p95_ms"],
                                    f"{name}.gpu_mib": r["gpu_mib_after_run"],
                                    **{f"{name}.pages_per_s.c{c}": v for c, v in r["throughput"].items()}})
        if cpu_row:
            mlflow.log_metrics({"cpu.p50_ms": cpu_row["p50_ms"], "cpu.p95_ms": cpu_row["p95_ms"],
                                "cpu.pages_per_s": cpu_row["pages_per_s"]})
        mlflow.log_artifact(str(out / "report.json"))
        mlflow.log_artifact(str(out / "report.txt"))


if __name__ == "__main__":
    {"cpu": cpu, "triton": triton}[sys.argv[1]]()
