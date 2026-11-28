#!/usr/bin/env python3
"""Copy what cannot be rebuilt off the box before teardown: the bucket's models/, mlflow/ and serving/ (without
serving/vlm/), and a pg_dump of MLflow's database. Read-only on the box; the slim lab must be up.

    KUBECONFIG=$PWD/.scratch_kube/config ~/.local/bin/uv run --no-project -q --python 3.12 --with boto3 \
      python -I infra/scripts/save-before-teardown.py [backups/box-YYYY-MM-DD]

Spec: docs/specs/gpu-box-platform.md#saved-before-teardown. The bucket is read through a port-forward to SeaweedFS,
signed with the key of the Secret lab-s3, held in memory only and never printed (as pipelines/detector/put_object.py).
Fails closed: any size or ETag mismatch, or an unreadable dump, exits 1 and writes no SHA256SUMS.
"""

import base64
import datetime
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = str(ROOT / ".toolchain" / "bin" / "kubectl")
PORT, BUCKET = 18333, "lab-lake"
PREFIXES = ("models/", "mlflow/", "serving/")
SKIP = ("serving/vlm/",)
PG = ["-n", "lab-data", "lab-pg-1", "-c", "postgres", "--"]


def kubectl(*args, **kw):
    return subprocess.run([KUBECTL, *args], check=True, **kw)


def save_bucket(out: Path) -> list[str]:
    import boto3
    data = json.loads(kubectl("get", "secret", "lab-s3", "-n", "lab-data", "-o", "json",
                              capture_output=True, text=True).stdout)["data"]
    access, secret = (base64.b64decode(data[k]).decode() for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"))
    pf = subprocess.Popen([KUBECTL, "port-forward", "-n", "lab-data", "svc/seaweedfs-all-in-one", f"{PORT}:8333"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    bad = []
    try:
        line = pf.stdout.readline()
        if not line.startswith("Forwarding from"):
            sys.exit(f"port-forward did not open: {line.strip()}")
        s3 = boto3.client("s3", endpoint_url=f"http://127.0.0.1:{PORT}", region_name="us-east-1",
                          aws_access_key_id=access, aws_secret_access_key=secret)
        for prefix in PREFIXES:
            n = size = skipped = 0
            for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    if key.startswith(SKIP):
                        skipped += 1
                        continue
                    if key.endswith("/"):
                        continue
                    dest = out / BUCKET / key
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    s3.download_file(BUCKET, key, str(dest))
                    body_md5 = hashlib.md5(dest.read_bytes()).hexdigest()
                    etag = obj["ETag"].strip('"')
                    if dest.stat().st_size != obj["Size"] or ("-" not in etag and etag != body_md5):
                        bad.append(f"{key}: size {dest.stat().st_size} vs {obj['Size']}, md5 {body_md5} vs {etag}")
                    n += 1
                    size += obj["Size"]
            print(f"s3://{BUCKET}/{prefix}: {n} objects, {size:,} bytes" + (f", {skipped} skipped" if skipped else ""))
    finally:
        pf.terminate()
    return bad


def save_mlflow_db(out: Path) -> list[str]:
    dump = out / "mlflow.dump"
    with dump.open("wb") as f:
        kubectl("exec", *PG, "pg_dump", "-Fc", "-d", "mlflow", stdout=f)
    with dump.open("rb") as f:
        listing = kubectl("exec", "-i", *PG, "pg_restore", "--list", stdin=f, capture_output=True).stdout.decode()
    tables = sum(1 for ln in listing.splitlines() if " TABLE DATA " in ln)
    print(f"mlflow.dump: {dump.stat().st_size:,} bytes, pg_restore --list reads {tables} tables' data")
    return [] if tables else ["mlflow.dump: pg_restore --list found no table data"]


def main():
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    os.umask(0o077)  # files 600, folders 700: weights trained on the client's data, laptop only
    out = Path(sys.argv[1]) if len(sys.argv) == 2 else ROOT / "backups" / f"box-{datetime.date.today()}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "SHA256SUMS").unlink(missing_ok=True)
    bad = save_bucket(out) + save_mlflow_db(out)
    if bad:
        print("\n".join(bad), file=sys.stderr)
        sys.exit(1)
    files = sorted(p for p in out.rglob("*") if p.is_file())
    sums = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(out)}" for p in files]
    (out / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    print(f"{out.relative_to(ROOT)}: {len(files)} files, {sum(p.stat().st_size for p in files):,} bytes, SHA256SUMS written")


if __name__ == "__main__":
    main()
