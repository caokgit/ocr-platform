#!/usr/bin/env python3
"""Start or stop a server in lab-serve, after checking the box's memory and the queue.

    KUBECONFIG=$PWD/.scratch_kube/config python3 -I infra/scripts/serve.py up triton|vllm|vllm-kv8
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I infra/scripts/serve.py up both [vllm|vllm-kv8]
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I infra/scripts/serve.py down triton|vllm|vllm-kv8|both
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I infra/scripts/serve.py status

Spec: docs/specs/serving.md#decisions, row 7, and #layout. Two cards by role: the reserved card, the AI team's, held
by the placeholder at device minor gpu_reserve_minor (infra/ansible/vars.yml, read here as lab-up reads it; GPU 1 since
2026-11-25), and the lab's card, the other. One server alone lands on the lab's card, since the placeholder holds the
reserved one and Kueue counts it. `up both` follows row 7's start order: a vLLM row first (the lab's card), then the
placeholder deleted, then Triton, which can only land on the reserved card; it refuses when a server is already up or a
workload waits in the queue (it would take the freed card), and puts the placeholder back if Triton does not land on
the reserved card. `down` stops Triton first, then recreates the placeholder if it is gone and checks it holds the
reserved card (lab-up's own check), then stops vLLM. `up` refuses (decision 19) when a server's image is not in k3s's
store (the kubelet's clean-up may have deleted it, and a start would pull it beside the AI team: pull it alone first,
runbook serving 3b), when the box's MemAvailable is below what the servers need plus a margin (each server's measured
peak working set, or its limit until measured), and when the queue has no GPU left (the server would only wait, gated);
it waits for the pod to be Ready and prints the card it got: the device minor inside the pod and the init check's line.
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = str(ROOT / ".toolchain" / "bin" / "kubectl")
NS = "lab-serve"
# memory_mib is the limit (the kernel's cap); peak_mib the measured peak working set through a start and F19's load
# (docs/specs/serving.md#decisions, row 19), which the check uses once measured
SERVERS = {"triton": {"memory_mib": 3072, "peak_mib": 2277, "wait_s": 600},   # REAL 2026-11-26
           "vllm": {"memory_mib": 8192, "peak_mib": None, "wait_s": 1800},     # the first start copies 6 GB into its claim
           "vllm-kv8": {"memory_mib": 8192, "peak_mib": None, "wait_s": 1800}}
VLLM_ROWS = ("vllm", "vllm-kv8")
MARGIN_MIB = 2048
VARS = ROOT / "infra" / "ansible" / "vars.yml"
# the pod keeps its 2b name whatever card it holds; the card is vars.yml's gpu_reserve_minor, as in lab-up
RESERVE = {"ns": "gpu-reserve", "pod": "ai-team-docker-gpu0", "queue": "reserve",
           "minor": int(re.search(r"^gpu_reserve_minor:\s*(\d+)", VARS.read_text(), re.MULTILINE).group(1))}


def kubectl(*args, check=True):
    r = subprocess.run([KUBECTL, *args], capture_output=True, text=True)
    if check and r.returncode:
        sys.exit(f"kubectl {' '.join(args[:3])}: {r.stderr.strip()}")
    return r.stdout


def node():
    return kubectl("get", "nodes", "-o", "jsonpath={.items[0].metadata.name}")


def kubelet_available_mib():
    """The kubelet's count: capacity minus the box's working set (higher than MemAvailable, 1.6 GB on 2026-11-26)."""
    stats = json.loads(kubectl("get", "--raw", f"/api/v1/nodes/{node()}/proxy/stats/summary"))
    return stats["node"]["memory"]["availableBytes"] >> 20


def box_available_mib():
    """The kernel's MemAvailable, the count lab-up's pre-check reads: a container sees the host's /proc/meminfo, so it is
    read through a running pod of the lab (the placeholder's busybox, or a server's pod once the placeholder is released)."""
    pods = [(RESERVE["ns"], RESERVE["pod"], "hold")]
    for name in running():
        pods += [(NS, p, "vllm" if name in VLLM_ROWS else name) for p in kubectl(
            "get", "pods", "-n", NS, "-l", selector(name), "--field-selector=status.phase=Running",
            "-o", "jsonpath={.items[*].metadata.name}").split()]
    for ns, pod, container in pods:
        out = kubectl("exec", pod, "-n", ns, "-c", container, "--", "cat", "/proc/meminfo", check=False)
        m = re.search(r"^MemAvailable:\s+(\d+) kB", out, re.MULTILINE)
        if m:
            return int(m.group(1)) >> 10
    sys.exit("not starting: no running pod to read the box's MemAvailable through (the placeholder or a server)")


def need_mib(names):
    """What the servers need: each one's measured peak, or its limit until measured, plus the margin."""
    parts = [(n, SERVERS[n]["peak_mib"] or SERVERS[n]["memory_mib"],
              "measured peak" if SERVERS[n]["peak_mib"] else "limit, not yet measured") for n in names]
    return sum(m for _, m, _ in parts) + MARGIN_MIB, "; ".join(f"{n} {m} ({how})" for n, m, how in parts)


def check_memory(names):
    have, (need, how) = box_available_mib(), need_mib(names)
    print(f"box MemAvailable {have} MiB (the kubelet's count {kubelet_available_mib()}); needs {need} MiB: {how}, "
          f"plus {MARGIN_MIB}")
    if have < need:
        sys.exit("not starting: the box is busy")


def selector(name):
    return f"app=vllm,lab/row={name}" if name in VLLM_ROWS else f"app={name}"


def repo_digest(image):
    """docker.io/x/y:tag@sha256:... as the node lists it: docker.io/x/y@sha256:... (a tag alone is returned as is)."""
    if "@" not in image:
        return image
    repo, digest = image.split("@", 1)
    if ":" in repo.rsplit("/", 1)[-1]:
        repo = repo.rsplit(":", 1)[0]
    return f"{repo}@{digest}"


def check_images(names):
    """Refuse a start whose image k3s's store does not hold: the start would pull it beside the AI team (2026-11-26)."""
    held = {n for img in json.loads(kubectl("get", "node", node(), "-o", "jsonpath={.status.images}") or "[]")
            for n in img.get("names", [])}
    for name in names:
        spec = json.loads(kubectl("get", "deployment", name, "-n", NS, "-o", "jsonpath={.spec.template.spec}"))
        images = sorted({c["image"] for c in spec.get("initContainers", []) + spec["containers"]})
        missing = [i for i in images if repo_digest(i) not in held and i not in held]
        if missing:
            sys.exit(f"not starting: {name}'s image is not in k3s's store: {', '.join(missing)}; the kubelet's clean-up "
                     f"may have deleted it. Pull it alone first, the memory pressure watched (runbook serving, 3b)")
        print(f"{name}: image in k3s's store ({', '.join(i.rsplit('@', 1)[-1][:19] for i in images)})")


def queue():
    cq = json.loads(kubectl("get", "clusterqueue", "lab-gpu", "-o", "json"))
    used = {r["name"]: r["total"] for f in cq["status"].get("flavorsUsage", []) for r in f["resources"]}
    quota = {r["name"]: r["nominalQuota"] for g in cq["spec"]["resourceGroups"] for f in g["flavors"]
             for r in f["resources"]}
    return used, quota


def pending():
    cq = json.loads(kubectl("get", "clusterqueue", "lab-gpu", "-o", "json"))
    return int(cq["status"].get("pendingWorkloads", 0))


def running():
    """The servers with replicas wanted, by Deployment name."""
    out = kubectl("get", "deployments", "-n", NS, "-o", "jsonpath={range .items[?(@.spec.replicas>0)]}"
                  "{.metadata.name}{\"\\n\"}{end}")
    return [d for d in out.split() if d in SERVERS]


def device(name):
    """The device minors inside a server's Ready pod (nvidia<RESERVE minor> is the AI team's card, the other the lab's)."""
    pod = kubectl("get", "pods", "-n", NS, "-l", selector(name), "--field-selector=status.phase=Running",
                  "-o", "jsonpath={.items[*].metadata.name}").split()   # a Failed pod a kubelet rejected may linger
    if not pod:
        return []
    out = kubectl("exec", pod[0], "-n", NS, "-c", "vllm" if name in VLLM_ROWS else name, "--", "ls", "/dev", check=False)
    return [d for d in out.split() if re.fullmatch(r"nvidia\d+", d)]


def placeholder_back():
    """Recreate the placeholder as lab-up does (its manifest, image and card from vars.yml), and check its card."""
    ns, pod, minor = RESERVE["ns"], RESERVE["pod"], RESERVE["minor"]
    if kubectl("get", "pod", pod, "-n", ns, "--ignore-not-found", "-o", "name").strip():
        print(f"placeholder {pod}: {placeholder()}")
        return
    image = re.search(r"^gpu_reserve_image:\s*(\S+)", VARS.read_text(), re.M).group(1)
    manifest = {"apiVersion": "v1", "kind": "Pod",
                "metadata": {"name": pod, "namespace": ns,
                             "labels": {"lab/role": "gpu-reserve", "kueue.x-k8s.io/queue-name": RESERVE["queue"]}},
                "spec": {"runtimeClassName": "nvidia", "restartPolicy": "Always",
                         "containers": [{"name": "hold", "image": image, "command": ["sleep", "infinity"],
                                         "resources": {"limits": {"nvidia.com/gpu": 1, "memory": "64Mi"},
                                                       "requests": {"cpu": "1m", "memory": "32Mi"}}}]}}
    r = subprocess.run([KUBECTL, "apply", "-f", "-"], input=json.dumps(manifest), capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"placeholder not created: {r.stderr.strip()}")
    kubectl("wait", "--for=condition=Ready", f"pod/{pod}", "-n", ns, "--timeout=120s")
    devs = kubectl("exec", pod, "-n", ns, "--", "ls", "/dev").split()
    held = [d for d in devs if re.fullmatch(r"nvidia\d+", d)]
    print(f"placeholder {pod} back: holds {' '.join(held)}")
    if held != [f"nvidia{minor}"]:
        sys.exit(f"the placeholder does not hold GPU {minor}: run lab-up's reservation (it retries until it does)")


def placeholder():
    out = kubectl("get", "pod", "ai-team-docker-gpu0", "-n", "gpu-reserve", "-o",
                  "jsonpath={.status.phase} {.metadata.labels.kueue\\.x-k8s\\.io/queue-name}", check=False)
    return out.strip() or "missing"


def status():
    used, quota = queue()
    print(f"queue lab-gpu: GPUs {used.get('nvidia.com/gpu', '0')} of {quota['nvidia.com/gpu']} in use; "
          f"CPU {used.get('cpu', '0')} of {quota['cpu']}; memory {used.get('memory', '0')} of {quota['memory']}")
    print(f"placeholder ai-team-docker-gpu0: {placeholder()}")
    print(kubectl("get", "deployments", "-n", NS, "-o", "custom-columns=NAME:.metadata.name,WANT:.spec.replicas,"
                  "READY:.status.readyReplicas").rstrip())
    for name in running():
        print(f"{name}: device {' '.join(device(name)) or '(no Ready pod)'}")
    print(f"box MemAvailable: {box_available_mib()} MiB; the kubelet's count: {kubelet_available_mib()} MiB")


def up(name):
    if name not in SERVERS:
        sys.exit(f"{name}: one of {', '.join(SERVERS)}, or both")
    if name in VLLM_ROWS and set(running()) & set(VLLM_ROWS):
        sys.exit(f"not starting: a vLLM row is up ({', '.join(set(running()) & set(VLLM_ROWS))}); one row at a time")
    check_images([name])
    check_memory([name])
    used, quota = queue()
    gpus = int(quota["nvidia.com/gpu"]) - int(used.get("nvidia.com/gpu", "0"))
    print(f"queue lab-gpu: {gpus} GPU free of {quota['nvidia.com/gpu']}; placeholder: {placeholder()}")
    if gpus < 1:
        sys.exit("not starting: no GPU left in the queue (a training or another server holds it)")
    kubectl("scale", f"deployment/{name}", "-n", NS, "--replicas=1")
    t0 = time.time()
    end = t0 + SERVERS[name]["wait_s"]
    sel = selector(name)
    while time.time() < end:
        pods = json.loads(kubectl("get", "pods", "-n", NS, "-l", sel, "-o", "json"))["items"]
        for p in pods:
            inits = {s["name"]: s for s in p["status"].get("initContainerStatuses", [])}
            card = inits.get("card", {}).get("state", {}).get("terminated", {}) or \
                inits.get("card", {}).get("lastState", {}).get("terminated", {})
            if card.get("exitCode") == 75:
                print(kubectl("logs", p["metadata"]["name"], "-n", NS, "-c", "card", check=False).rstrip())
                kubectl("scale", f"deployment/{name}", "-n", NS, "--replicas=0")
                sys.exit("the card's free VRAM is below the floor (exit 75); scaled back to zero")
            ready = any(c["type"] == "Ready" and c["status"] == "True" for c in p["status"].get("conditions", []))
            if ready:
                pod = p["metadata"]["name"]
                print(f"{pod} Ready in {time.time() - t0:.0f} s")
                print(kubectl("logs", pod, "-n", NS, "-c", "card", check=False).rstrip())
                print("\n".join(kubectl("logs", pod, "-n", NS, "-c", "fetch", check=False).rstrip().splitlines()[-2:]))
                return
        time.sleep(5)
    sys.exit(f"{name} not Ready after {SERVERS[name]['wait_s']} s: kubectl describe pod -n {NS} -l {sel}")


def up_both(row):
    if row not in VLLM_ROWS:
        sys.exit(f"{row}: one of {', '.join(VLLM_ROWS)}")
    if running():
        sys.exit(f"not starting: {', '.join(running())} already up; serve.py down both first")
    if placeholder() != "Running reserve":
        sys.exit(f"not starting: the placeholder is {placeholder()}, not Running reserve (lab-up places it)")
    if pending():
        sys.exit(f"not starting: {pending()} workload(s) wait in lab-gpu and would take the reserved card when it is released")
    check_images([row, "triton"])
    check_memory([row, "triton"])
    print(f"1. {row} first, while the placeholder holds the reserved card (GPU {RESERVE['minor']})")
    up(row)
    print(f"{row}: device {' '.join(device(row))}")
    print("2. the placeholder released")
    kubectl("delete", "pod", RESERVE["pod"], "-n", RESERVE["ns"], "--wait=true")
    print(f"3. Triton, which can only land on the reserved card (GPU {RESERVE['minor']})")
    up("triton")
    devs = device("triton")
    print(f"triton: device {' '.join(devs)}")
    if devs != [f"nvidia{RESERVE['minor']}"]:
        down("triton")
        placeholder_back()
        sys.exit(f"Triton did not land on GPU {RESERVE['minor']}: stopped, the placeholder put back")
    status()


def down(name):
    names = ["triton", *VLLM_ROWS] if name == "both" else [name]
    for n in [x for x in ("triton", *VLLM_ROWS) if x in names]:   # Triton first, the placeholder, then vLLM
        kubectl("scale", f"deployment/{n}", "-n", NS, "--replicas=0")
        kubectl("wait", "--for=delete", "pod", "-l", selector(n), "-n", NS, "--timeout=180s", check=False)
        print(f"{n}: 0 replicas, pods gone")
        if n == "triton":
            placeholder_back()


def main():
    if not os.environ.get("KUBECONFIG"):
        sys.exit("Set KUBECONFIG=$PWD/.scratch_kube/config (lab-up writes it).")
    args = sys.argv[1:]
    if args == ["status"]:
        status()
    elif args[:2] == ["up", "both"] and len(args) <= 3:
        up_both(args[2] if len(args) == 3 else "vllm")
    elif len(args) == 2 and args[0] == "up":
        up(args[1])
    elif len(args) == 2 and args[0] == "down" and (args[1] in SERVERS or args[1] == "both"):
        down(args[1])
    else:
        sys.exit(__doc__.split("\n\n")[1])


if __name__ == "__main__":
    main()
