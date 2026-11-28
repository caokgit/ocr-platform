#!/usr/bin/env python3
"""Download every object under an S3 prefix into a folder, with the standard library only.

    S3_ENDPOINT=http://... AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... python3 -I s3get.py <prefix> <dest>

Spec: docs/specs/serving.md#decisions, row 3. Runs as Triton's init container, in the Triton image, which has Python
but no S3 client; requests are signed with AWS Signature Version 4 (path-style, region us-east-1, as SeaweedFS
expects). Prints each file's key and size and the total, never the key pair. Exits non-zero on any error, so the pod
never starts with a partial repository. MAX_MBPS (optional) caps the write rate and syncs every 32 MiB, so a large
download reaches the spinning disk as a steady stream, not as one long flush that stalls k3s's own database there
(docs/journal/2026-11-24-phase-3a-step-3.md, the incident of k3s exiting under large writes).
"""

import datetime
import hashlib
import hmac
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

BUCKET = os.environ.get("LAB_BUCKET", "lab-lake")
REGION = "us-east-1"
EMPTY = hashlib.sha256(b"").hexdigest()
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def quote(s, safe="-_.~"):
    return urllib.parse.quote(s, safe=safe)


def signed_get(path, query=None):
    """GET endpoint/path?query with a SigV4 Authorization header; returns the response object."""
    endpoint = urllib.parse.urlsplit(os.environ["S3_ENDPOINT"])
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    canonical_uri = quote(path, safe="/-_.~")
    canonical_query = "&".join(f"{quote(k)}={quote(v)}" for k, v in sorted((query or {}).items()))
    headers = {"host": endpoint.netloc, "x-amz-content-sha256": EMPTY, "x-amz-date": amz_date}
    signed = ";".join(sorted(headers))
    canonical = "\n".join(["GET", canonical_uri, canonical_query,
                           "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, EMPTY])
    scope = f"{day}/{REGION}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + os.environ["AWS_SECRET_ACCESS_KEY"]).encode()
    for part in (day, REGION, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    auth = (f"AWS4-HMAC-SHA256 Credential={os.environ['AWS_ACCESS_KEY_ID']}/{scope}, SignedHeaders={signed}, "
            f"Signature={signature}")
    url = f"{endpoint.scheme}://{endpoint.netloc}{canonical_uri}" + (f"?{canonical_query}" if canonical_query else "")
    req = urllib.request.Request(url, headers={"Authorization": auth, "x-amz-content-sha256": EMPTY,
                                               "x-amz-date": amz_date})
    return urllib.request.urlopen(req, timeout=60)


def list_keys(prefix):
    keys, token = [], None
    while True:
        query = {"list-type": "2", "prefix": prefix}
        if token:
            query["continuation-token"] = token
        root = ET.fromstring(signed_get(f"/{BUCKET}", query).read())
        keys += [(c.find(f"{NS}Key").text, int(c.find(f"{NS}Size").text)) for c in root.findall(f"{NS}Contents")]
        if root.findtext(f"{NS}IsTruncated") != "true":
            return keys
        token = root.findtext(f"{NS}NextContinuationToken")


def main():
    prefix, dest = sys.argv[1], Path(sys.argv[2])
    keys = list_keys(prefix)
    if not keys:
        sys.exit(f"nothing under s3://{BUCKET}/{prefix}")
    total, mbps = 0, float(os.environ.get("MAX_MBPS") or 0)
    t0 = time.monotonic()
    for key, size in keys:
        out = dest / key[len(prefix):]
        out.parent.mkdir(parents=True, exist_ok=True)
        with signed_get(f"/{BUCKET}/{key}") as r, open(out, "wb") as f:
            done = 0
            while block := r.read(1 << 20):
                f.write(block)
                done += len(block)
                if mbps and done % (32 << 20) < len(block):   # every 32 MiB: to disk, then hold the rate
                    f.flush()
                    os.fsync(f.fileno())
                    ahead = (total + done) / (mbps * 1e6) - (time.monotonic() - t0)
                    if ahead > 0:
                        time.sleep(ahead)
        if out.stat().st_size != size:
            sys.exit(f"{key}: {out.stat().st_size} bytes written, {size} listed")
        total += size
        print(f"{key}  {size:,}", flush=True)
    print(f"{len(keys)} files, {total:,} bytes from s3://{BUCKET}/{prefix} in {time.monotonic() - t0:.0f} s"
          + (f" (at most {mbps:g} MB/s)" if mbps else ""), flush=True)


if __name__ == "__main__":
    main()
