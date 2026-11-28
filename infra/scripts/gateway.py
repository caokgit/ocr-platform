#!/usr/bin/env python3
"""The gateway's callers, from the laptop: register the caller keys, and check what each may call (F9, F10).

    KUBECONFIG=$PWD/.scratch_kube/config python3 -I infra/scripts/gateway.py keys    # register the missing keys
    KUBECONFIG=$PWD/.scratch_kube/config python3 -I infra/scripts/gateway.py check   # each key calls each name

Spec: docs/specs/serving.md#decisions, rows 12 and 15, and #acceptance (F9, F10). Through a port-forward to the
gateway; the master key and the caller keys are read from their Secrets (made by lab-credentials.py) into this
process and never printed. `keys` registers each caller key under its alias with the names it may call, a budget and
a rate limit, and leaves a key that is already registered as it is. `check` calls rerank-gpt and rerank-vlm with
each key, then one name a key may not call, and reads the spend log back: who called, which name, which deployment
answered, the tokens and the cost.
"""

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = str(ROOT / ".toolchain" / "bin" / "kubectl")
PORT = 14000
CALLERS = {  # alias -> (Secret namespace, Secret name, names it may call, budget in USD per 30 days, requests a minute)
    "ai-engineer": ("ai-team", "gateway-ai-engineer", ["rerank", "rerank-gpt", "rerank-vlm", "rerank-vlm-kv8"], 10.0, 60),
    "ocr": ("lab-serve", "gateway-ocr", ["rerank", "rerank-gpt", "rerank-vlm"], 2.0, 30),
}


def secret(ns, name, key):
    r = subprocess.run([KUBECTL, "get", "secret", name, "-n", ns, "-o", f"jsonpath={{.data.{key}}}"],
                       capture_output=True, text=True)
    if r.returncode or not r.stdout:
        sys.exit(f"{ns}/{name}: missing (run infra/scripts/lab-credentials.py)")
    return base64.b64decode(r.stdout).decode()


def api(method, path, key, body=None, timeout=300):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, json.loads(r.read() or b"{}"), \
                time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, {"error": e.read().decode()[:300]}, \
            time.monotonic() - t0


def keys(master):
    for alias, (ns, name, models, budget, rpm) in CALLERS.items():
        key = secret(ns, name, "key")
        # the key asks about itself, so it never sits in a URL (an access log would keep it)
        status, _, info, _ = api("GET", "/key/info", key)
        if status == 200:
            i = info.get("info", {})
            print(f"{alias}: registered; names {i.get('models')}; budget {i.get('max_budget')} per "
                  f"{i.get('budget_duration')}; {i.get('rpm_limit')} a minute; spend {i.get('spend')}")
            continue
        status, _, out, _ = api("POST", "/key/generate", master, {
            "key": key, "key_alias": alias, "models": models, "max_budget": budget, "budget_duration": "30d",
            "rpm_limit": rpm, "metadata": {"secret": f"{ns}/{name}", "spec": "docs/specs/serving.md#decisions"}})
        if status != 200:
            sys.exit(f"{alias}: /key/generate HTTP {status} {out.get('error', '')[:200]}")
        print(f"{alias}: registered now; names {models}; budget {budget} USD per 30d; {rpm} a minute")


def check(master):
    rows = []
    calls = [(a, n) for a in CALLERS for n in ("rerank-gpt", "rerank-vlm")] + [("ocr", "rerank-vlm-kv8")]
    for alias, name in calls:
        ns, sec = CALLERS[alias][:2]
        status, h, out, secs = api("POST", "/v1/chat/completions", secret(ns, sec, "key"), {
            "model": name, "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
            "metadata": {"check": "F9"}})
        usage = out.get("usage") or {}
        print(f"{alias:12} {name:15} HTTP {status}  answered by {h.get('x-litellm-model-id')}  fallbacks "
              f"{h.get('x-litellm-attempted-fallbacks')}  tokens {usage.get('prompt_tokens')}+"
              f"{usage.get('completion_tokens')}  cost {h.get('x-litellm-response-cost')}  {secs:.1f} s"
              + ("" if status == 200 else f"  {out.get('error', '')[:120]}"))
        # the spend log keys a success by the provider's response id, a failure by the gateway's call id; a call
        # that fell back is logged under the name that answered
        rows.append(out.get("id") if status == 200 else h.get("x-litellm-call-id"))
    want = {r for r in rows if r}
    for _ in range(18):   # the spend log is written in batches
        status, _, logs, _ = api("GET", "/spend/logs?summarize=false", master)
        got = [x for x in (logs if isinstance(logs, list) else logs.get("data", [])) if x.get("request_id") in want]
        if len(got) >= len(want):
            break
        time.sleep(10)
    print(f"spend log: {len(got)} of {len(want)} calls")
    for x in sorted(got, key=lambda x: x.get("startTime", "")):
        md = x.get("metadata") or {}
        print(f"  key {md.get('user_api_key_alias')}  name {x.get('model_group')}  deployment {x.get('model_id')}  "
              f"model {x.get('model')}  tokens {x.get('prompt_tokens')}+{x.get('completion_tokens')}  "
              f"spend {x.get('spend')}")


def main():
    if not os.environ.get("KUBECONFIG"):
        sys.exit("Set KUBECONFIG=$PWD/.scratch_kube/config (lab-up writes it).")
    if sys.argv[1:] not in (["keys"], ["check"]):
        sys.exit(__doc__.split("\n\n")[1])
    master = secret("lab-serve", "litellm-keys", "master")
    pf = subprocess.Popen([KUBECTL, "port-forward", "-n", "lab-serve", "svc/litellm", f"{PORT}:4000"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = pf.stdout.readline()
        if not line.startswith("Forwarding from"):
            sys.exit(f"port-forward did not open: {line.strip()}")
        (keys if sys.argv[1] == "keys" else check)(master)
    finally:
        pf.terminate()


if __name__ == "__main__":
    main()
