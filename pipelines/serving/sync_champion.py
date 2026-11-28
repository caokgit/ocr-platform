#!/usr/bin/env python3
"""Serve what @champion names: resolve it, and publish its four built variants as Triton's model repository.

    python sync_champion.py resolve   # writes /tmp/version and /tmp/built (true when the bucket holds all four)
    python sync_champion.py publish   # the repository under serving/models/, an MLflow run, tags on the version

Spec: docs/specs/serving.md#decisions, row 3. Runs in the Ultralytics image with requirements.txt. Settings from the
WorkflowTemplate's environment: MLFLOW_TRACKING_URI, S3_ENDPOINT and an S3 key (the read-only train identity for
resolve, the serving identity, which writes only under serving/, for publish), REPOSITORY_PREFIX, LAB_GIT_COMMIT,
ARGO_WORKFLOW, and for publish VERSION. publish reads build_engines.py's records from $SHARED.
"""

import json
import os
import sys
from pathlib import Path
from string import Template

CODE = Path(__file__).absolute().parent
SHARED = Path(os.environ.get("SHARED", "/shared"))
MODEL = "region-detector"
PREFIX = os.environ.get("REPOSITORY_PREFIX", "serving/models/")
BUCKET = os.environ.get("LAB_BUCKET", "lab-lake")
# Triton's model name: (platform, the file in the version folder, the stage-1 file it comes from)
VARIANTS = {
    "detector_onnx_fp32": ("onnxruntime_onnx", "model.onnx", ("onnx", "fp32.onnx"), "fp32"),
    "detector_trt_fp32": ("tensorrt_plan", "model.plan", ("plans", "fp32.plan"), "fp32"),
    "detector_trt_fp16": ("tensorrt_plan", "model.plan", ("plans", "fp16.plan"), "fp16"),
    "detector_trt_int8": ("tensorrt_plan", "model.plan", ("plans", "int8.plan"), "int8"),
}


def s3():
    import boto3
    return boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name="us-east-1")


def exists(client, key):
    try:
        client.head_object(Bucket=BUCKET, Key=key)
        return True
    except client.exceptions.ClientError:
        return False


def resolve():
    from mlflow import MlflowClient
    mv = MlflowClient().get_model_version_by_alias(MODEL, "champion")
    client = s3()
    have = {name: exists(client, f"{PREFIX}{name}/{mv.version}/{f}") for name, (_, f, _, _) in VARIANTS.items()}
    built = all(have.values())
    Path("/tmp/version").write_text(str(mv.version))
    Path("/tmp/built").write_text("true" if built else "false")
    print(json.dumps({"champion": mv.version, "weights_sha256": mv.tags.get("weights_sha256", ""),
                      "in_bucket": have, "build": not built}))


def config(name, platform, precision, export, plans):
    def dims(shape):
        return ", ".join(str(d) for d in shape)
    (iname, ishape), = export["io"]["input"]
    (oname, oshape), = export["io"]["output"]
    meta = repr(export["metadata"]).replace("\\", "\\\\").replace('"', '\\"')
    return Template((CODE / "triton-config.pbtxt").read_text()).substitute(
        name=name, platform=platform, input_name=iname, input_dims=dims(ishape), output_name=oname,
        output_dims=dims(oshape), version=export["version"], weights_sha256=export["weights_sha256"],
        precision=precision if platform == "tensorrt_plan" else "fp32 (onnxruntime)",
        commit=os.environ.get("LAB_GIT_COMMIT", "unknown"),
        tensorrt_version=plans["tensorrt_version"] if platform == "tensorrt_plan" else "", metadata=meta)


def publish():
    import mlflow
    from mlflow import MlflowClient

    export = json.loads((SHARED / "onnx" / "export.json").read_text())
    plans = json.loads((SHARED / "plans" / "plans.json").read_text())
    version = os.environ["VERSION"]
    if export["version"] != version:
        sys.exit(f"the export is of version {export['version']}, not {version}")
    client = s3()
    published = {}
    for name, (platform, fname, (stage, src), precision) in VARIANTS.items():
        text = config(name, platform, precision, export, plans)
        client.put_object(Bucket=BUCKET, Key=f"{PREFIX}{name}/config.pbtxt", Body=text.encode())
        client.upload_file(str(SHARED / stage / src), BUCKET, f"{PREFIX}{name}/{version}/{fname}")
        rec = (export["files"] if stage == "onnx" else plans["plans"])[src.split(".")[0]]
        published[name] = {"key": f"{PREFIX}{name}/{version}/{fname}", "bytes": rec["bytes"], "sha256": rec["sha256"]}
        print(f"s3://{BUCKET}/{PREFIX}{name}/{version}/{fname}  {rec['bytes']:,}  {rec['sha256']}", flush=True)

    mlflow.set_experiment(f"{MODEL}-serving")
    with mlflow.start_run(run_name=f"build-v{version}") as run:
        mlflow.log_params({"mlflow_version": version, "dataset": export["dataset"],
                           "calibration_pages": export["calibration"]["pages"],
                           "calibration_seed": export["calibration"]["seed"], "tensorrt_version": plans["tensorrt_version"],
                           **{f"package.{k}": v for k, v in export["packages"].items()}})
        mlflow.set_tags({"kind": "build", "weights_sha256": export["weights_sha256"],
                         "calibration_sha256": export["calibration"]["sha256"],
                         "calibration_in_test": str(export["calibration"]["in_test"]),
                         "git_commit": os.environ.get("LAB_GIT_COMMIT", "unknown"),
                         "argo_workflow": os.environ.get("ARGO_WORKFLOW", ""),
                         **{f"card.{k}": str(v) for k, v in plans["card"].items()},
                         **{f"sha256.{k}": v["sha256"] for k, v in published.items()}})
        mlflow.log_metrics({"export_seconds": export["seconds"],
                            **{f"build_seconds.{k}": v["seconds"] for k, v in plans["plans"].items()},
                            **{f"bytes.{k}": v["bytes"] for k, v in published.items()}})
        for f in ("onnx/export.json", "onnx/calibration.txt", "plans/plans.json", "plans/fp32.trtexec.log",
                  "plans/fp16.trtexec.log", "plans/int8.trtexec.log"):
            mlflow.log_artifact(str(SHARED / f), "build")
        MlflowClient().set_model_version_tag(MODEL, version, "serving_build_run_id", run.info.run_id)
    print(json.dumps({"version": version, "run": run.info.run_id, "tensorrt": plans["tensorrt_version"],
                      "published": list(published)}))


if __name__ == "__main__":
    {"resolve": resolve, "publish": publish}[sys.argv[1]]()
