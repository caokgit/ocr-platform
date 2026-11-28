"""The VLM's checkpoint, copied once by the laptop into the lab's bucket, so vLLM never downloads at start.

    python3 -I pipelines/serving/copy_vlm.py download data/vlm                                     # VPN off
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I pipelines/serving/copy_vlm.py upload data/vlm  # lab up

Spec: docs/specs/serving.md#decisions, row 6. download: every file of Qwen/Qwen3-VL-4B-Instruct-FP8 at one pinned
revision, by Hugging Face's own resolve URL (no hub library, so nothing is written outside <out>); each weights file's
sha256 must equal the one Hugging Face lists for it (its LFS object id); then <out>/<repo>/<revision>/SHA256SUMS
(every file, `sha256sum -c` format) and lab-manifest.json (the repository, the revision, the files, their sizes and
sha256s). A file already present with its sha256 is kept. upload: a port-forward to SeaweedFS, signed with the Secret
lab-data/lab-s3's key held in memory (split_upload.py's client), each file streamed as one PUT with an unsigned
payload, to s3://lab-lake/serving/vlm/<repo>/<revision>/; an object that already has the file's size is skipped, and
every object's size is read back. The content is checked by sha256 inside vLLM's pod at every start (SHA256SUMS), so
the 6 GB are not read back over the VPN.
"""
import hashlib
import importlib.util
import json
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = "Qwen/Qwen3-VL-4B-Instruct-FP8"
REVISION = "fefbb44cbcce8d1bb7e20b920b94f77432b3446d"   # main on 2026-11-24 (lastModified 2025-10-15)
PREFIX = f"serving/vlm/{REPO.split('/')[1].lower()}/{REVISION}/"
HF = "https://huggingface.co"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def folder(out):
    return Path(out) / REPO.split("/")[1].lower() / REVISION


def download(out):
    dest = folder(out)
    dest.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(f"{HF}/api/models/{REPO}/tree/{REVISION}", timeout=60) as r:
        tree = [f for f in json.load(r) if f["type"] == "file" and f["path"] != ".gitattributes"]
    files = []
    for f in tree:
        path, lfs = dest / f["path"], (f.get("lfs") or {}).get("oid")
        if not (path.exists() and path.stat().st_size == f["size"] and (not lfs or sha256(path) == lfs)):
            url = f"{HF}/{REPO}/resolve/{REVISION}/{urllib.parse.quote(f['path'])}"
            with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as w:
                while block := r.read(1 << 22):
                    w.write(block)
        got = sha256(path)
        if path.stat().st_size != f["size"] or (lfs and got != lfs):
            sys.exit(f"{f['path']}: {path.stat().st_size} bytes, sha256 {got}; Hugging Face lists {f['size']}, {lfs}")
        files.append({"path": f["path"], "bytes": f["size"], "sha256": got, "hf_lfs_sha256": lfs})
        print(f"{f['path']}  {f['size']:,}  {got[:16]}{'  = HF' if lfs else ''}", flush=True)
    (dest / "SHA256SUMS").write_text("".join(f"{x['sha256']}  {x['path']}\n" for x in files))
    manifest = {"repository": REPO, "revision": REVISION, "license": "apache-2.0", "prefix": PREFIX,
                "files": files, "bytes": sum(x["bytes"] for x in files)}
    (dest / "lab-manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(files)} files, {manifest['bytes']:,} bytes at {REVISION}; SHA256SUMS sha256 "
          f"{sha256(dest / 'SHA256SUMS')}")


def upload(out):
    dest = folder(out)
    spec = importlib.util.spec_from_file_location("split_upload", ROOT / "pipelines" / "dataset" / "split_upload.py")
    su = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(su)   # its SigV4 signer and the lab-s3 key, in memory
    manifest = json.loads((dest / "lab-manifest.json").read_text())
    names = [x["path"] for x in manifest["files"]] + ["SHA256SUMS", "lab-manifest.json"]
    pf = subprocess.Popen([su.KUBECTL, "port-forward", "-n", "lab-data", "svc/seaweedfs-all-in-one", f"{su.PORT}:8333"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = pf.stdout.readline()
        if not line.startswith("Forwarding from"):
            sys.exit(f"port-forward did not open: {line.strip()}")
        s3 = su.S3(*su.s3_key())
        s3.conn.timeout = 3600
        sent = skipped = 0
        for name in names:
            path, key = dest / name, PREFIX + name
            size = path.stat().st_size
            if s3.size(key) == size:
                skipped += 1
                continue
            p = "/" + su.BUCKET + "/" + urllib.parse.quote(key)
            h = s3._sign("PUT", p, "UNSIGNED-PAYLOAD") | {"Content-Length": str(size)}
            with open(path, "rb") as body:
                s3.conn.request("PUT", p, body=body, headers=h)
                r = s3.conn.getresponse()
                data = r.read()
            if r.status != 200:
                sys.exit(f"PUT {key}: HTTP {r.status} {data[:200]!r}")
            sent += size
            print(f"{key}  {size:,}  sent", flush=True)
        bad = [n for n in names if s3.size(PREFIX + n) != (dest / n).stat().st_size]
        print(f"{len(names)} objects under s3://{su.BUCKET}/{PREFIX}: {sent:,} bytes sent, {skipped} already there; "
              f"sizes read back: {len(names) - len(bad)} equal, {len(bad)} differ {bad}")
        if bad:
            sys.exit("an object's size differs from its file")
    finally:
        pf.terminate()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("download", "upload"):
        (download if sys.argv[1] == "download" else upload)(sys.argv[2])
    else:
        sys.exit(__doc__.split("\n\n")[1])
