#!/usr/bin/env python3
"""One detector variant's GPU memory in a fresh Triton process (docs/specs/serving.md#box-budget, F16's reading).

Runs inside Triton's pod, with the image's own Python and nvidia-smi; restart the server first so its memory pools
start empty (the pod, its GPU and its Kueue admission are kept):

    P=$(kubectl get pods -n lab-serve -l app=triton -o name)
    for n in detector_onnx_fp32 detector_trt_fp32 detector_trt_fp16 detector_trt_int8; do
      r0=$(kubectl get $P -n lab-serve -o jsonpath='{.status.containerStatuses[0].restartCount}')
      kubectl exec -n lab-serve $P -c triton -- kill 1
      until [ "$(kubectl get $P -n lab-serve -o jsonpath='{.status.containerStatuses[0].restartCount}')" -gt "$r0" ] &&
            [ "$(kubectl get $P -n lab-serve -o jsonpath='{.status.containerStatuses[0].ready}')" = true ]; do sleep 3; done
      kubectl exec -i -n lab-serve $P -c triton -- python3 -I - $n < infra/tests/triton-vram.py
    done

Prints the fresh server's memory, then the change after loading the variant and after one zero-filled inference.
Triton's own card metric is too coarse for this (a 2-second refresh, and the card also holds other processes).
"""

import json
import subprocess
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8000/v2"


def post(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body or {}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=120).read()


def server_mib():
    time.sleep(2)
    out = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True).stdout
    return sum(int(line.split(",")[1]) for line in out.strip().splitlines() if line.strip())


def main():
    name = sys.argv[1]
    base = server_mib()
    post(f"/repository/models/{name}/load")
    loaded = server_mib()
    zeros = {"inputs": [{"name": "images", "shape": [1, 3, 640, 640], "datatype": "FP32",
                         "data": [0.0] * (3 * 640 * 640)}]}
    post(f"/models/{name}/infer", zeros)
    ran = server_mib()
    print(f"{name}: fresh server {base} MiB; loaded {loaded - base:+d}; after one inference {ran - base:+d} MiB "
          f"(the server's total {ran})")


if __name__ == "__main__":
    main()
