"""The lab's rerank client: for each gold question, the candidates' crops on sheets, one call through the gateway to
one route, one answer line kept whole.

    python client.py <route> <prompt file> <run label> <answers.jsonl>

Spec: docs/specs/serving.md#decisions (rows 8 to 11, 14) and #the-gold-set-gate. Environment: GATEWAY_URL,
GATEWAY_KEY (the caller's key, never printed), S3_ENDPOINT and the read-only S3 identity, CONCURRENCY, LIMIT (0 for
every question), REPORT (an id the calls carry in their metadata). A 429, a 5xx or a dropped connection is retried
(Retry-After when given, else a growing wait), up to 8 attempts; each line keeps the statuses it retried.

The questions and renders come from s3://lab-lake/renders/ (prepare_renders.py); the questions file's sha256 must be
the manifest's. A sheet is a 1,024 x 1,024 JPEG holding two crops side by side, each fitted into a 512-pixel cell
under a banner "C03 · PAGE 2" (the page counted from 1, as printed on it); the candidates of a question are shuffled by a seed fixed per question, so every run
and every route sees the same sheets and labels. The model answers {"first": label, ...}; top-1 is whether that
label's unit is the person's pick. Each line keeps the raw reply, the parsed label, the tokens, the cost and the
deployment the gateway names in its response headers (T4: the report is rebuilt from these lines)."""
import base64
import collections
import concurrent.futures as cf
import hashlib
import io
import json
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import boto3
from PIL import Image, ImageDraw, ImageFont

from gold_gate import parse   # one parser for the client's line and the gate's rescoring

SHEET, CELL_W, BANNER = 1024, 512, 48
SEED = 0
MAX_ATTEMPTS = 8
CACHE = Path(os.environ.get("WORK", "/tmp")) / "renders"


def s3():
    return boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name="us-east-1")


def load_inputs(client):
    key = os.environ.get("MANIFEST") or "renders/manifest.json"   # the gold set's, or a document's (F19)
    manifest = json.loads(client.get_object(Bucket="lab-lake", Key=key)["Body"].read())
    raw = client.get_object(Bucket="lab-lake", Key=manifest["questions"]["object"])["Body"].read()
    got = hashlib.sha256(raw).hexdigest()
    if got != manifest["questions"]["sha256"]:
        sys.exit(f"questions.jsonl sha256 {got} is not the manifest's {manifest['questions']['sha256']}")
    return manifest, [json.loads(line) for line in raw.decode().splitlines()]


def render(client, env, key, sha):
    path = CACHE / env / key
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        client.download_file("lab-lake", f"renders/{env}/{key}", str(path))
    if sha and hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        sys.exit(f"render {key}: sha256 differs from the manifest")
    return path


def font():
    try:
        return ImageFont.load_default(size=30)
    except TypeError:   # Pillow older than 10.1
        return ImageFont.load_default()


def labelled(q):
    """The candidates in a fixed shuffled order, labelled C01, C02, ..."""
    cands = list(q["candidates"])
    random.Random(f"{SEED}:{q['id']}").shuffle(cands)
    return [(f"C{n:02d}", c) for n, c in enumerate(cands, 1)]


def sheets(client, q, shas):
    out, f = [], font()
    pairs = labelled(q)
    for i in range(0, len(pairs), 2):
        sheet = Image.new("RGB", (SHEET, SHEET), "white")
        draw = ImageDraw.Draw(sheet)
        for j, (label, c) in enumerate(pairs[i:i + 2]):
            x0 = j * CELL_W
            with Image.open(render(client, c["render_env"], c["render_key"], shas.get(c["render_key"]))) as im:
                im = im.convert("RGB")
                w, h = im.size
                b = c["box"]
                crop = im.crop((int(b[0] * w), int(b[1] * h), max(int(b[2] * w), int(b[0] * w) + 1),
                                max(int(b[3] * h), int(b[1] * h) + 1)))
            crop.thumbnail((CELL_W - 8, SHEET - BANNER - 8))
            sheet.paste(crop, (x0 + (CELL_W - crop.width) // 2, BANNER + (SHEET - BANNER - crop.height) // 2))
            draw.rectangle((x0, 0, x0 + CELL_W - 1, BANNER - 1), fill=(225, 225, 225))
            draw.text((x0 + 12, 8), f"{label} · PAGE {c['page'] + 1}", fill="black", font=f)   # page_index counts from 0
            if j == 1:
                draw.line((CELL_W, 0, CELL_W, SHEET), fill=(150, 150, 150), width=2)
        buf = io.BytesIO()
        sheet.save(buf, "JPEG", quality=90)
        out.append(buf.getvalue())
    return pairs, out


def call(route, prompt, images, meta):
    body = {"model": route,
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}] + [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b).decode(),
                                                    "detail": "high"}} for b in images]}],
            "response_format": {"type": "json_object"},
            "metadata": meta}
    req = urllib.request.Request(os.environ["GATEWAY_URL"].rstrip("/") + "/v1/chat/completions",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + os.environ["GATEWAY_KEY"]})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.status, dict(r.headers), json.loads(r.read()), time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), {"error": e.read().decode(errors="replace")[:2000]}, time.monotonic() - t0
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:   # a dropped connection: status 0, retried
        return 0, {}, {"error": f"{type(e).__name__}: {e}"[:2000]}, time.monotonic() - t0


def ask(route, prompt_file, run, out):
    client = s3()
    manifest, qs = load_inputs(client)
    limit = int(os.environ.get("LIMIT", "0"))
    qs = qs[:limit] if limit else qs
    template = Path(prompt_file).read_text()
    prompt_sha = hashlib.sha256(template.encode()).hexdigest()
    routes = Path(os.environ.get("ROUTES", "/code/routes.yaml"))
    if routes.exists():   # a prompt that routes.yaml names must be byte for byte the one it hashed
        text = routes.read_text()
        m = re.search(rf"prompt: prompts/{re.escape(Path(prompt_file).name)}\s+prompt_sha256: ([0-9a-f]{{64}})", text)
        if m and m.group(1) != prompt_sha:
            sys.exit(f"{Path(prompt_file).name}: sha256 {prompt_sha} is not routes.yaml's {m.group(1)}")
    shas = {f["key"]: f["sha256"] for f in manifest["files"]}
    for q in qs:   # fetch every render once before the calls start
        for c in q["candidates"]:
            render(client, c["render_env"], c["render_key"], shas.get(c["render_key"]))

    def one(q):
        pairs, imgs = sheets(client, q, shas)
        labels = {lab: c["unit_id"] for lab, c in pairs}
        prompt = string.Template(template).substitute(n=len(pairs), element_code=q["element_code"],
                                                      element_name=q["element_name"] or q["element_code"],
                                                      labels=", ".join(labels))
        meta = {"prompt_sha256": prompt_sha, "gold_snapshot": manifest["gold_snapshot"], "question": q["id"],
                "run": run, "report": os.environ.get("REPORT", "")}
        attempts, retried = 0, []
        while True:   # a 429, a 5xx or a dropped connection is retried; the answer is the last attempt's
            attempts += 1
            status, headers, resp, secs = call(route, prompt, imgs, meta)
            if status == 200 or (400 <= status < 500 and status != 429) or attempts == MAX_ATTEMPTS:
                break
            retried.append(status)
            wait = {k.lower(): v for k, v in headers.items()}.get("retry-after")
            time.sleep(min(float(wait), 120) if wait and wait.replace(".", "", 1).isdigit() else min(10 * attempts, 60))
        h = {k.lower(): v for k, v in headers.items()}
        reply = resp["choices"][0]["message"].get("content") if status == 200 else None
        first = parse(reply, labels) if reply else None
        return {"question": q["id"], "result_id": q["result_id"], "element_code": q["element_code"], "run": run,
                "route": route, "prompt_file": Path(prompt_file).name, "prompt_sha256": prompt_sha,
                "questions_sha256": manifest["questions"]["sha256"], "gold_snapshot": manifest["gold_snapshot"],
                "labels": labels, "sheets": len(imgs),
                "sheets_sha256": hashlib.sha256(b"".join(hashlib.sha256(b).digest() for b in imgs)).hexdigest(),
                "status": status, "attempts": attempts, "retried": retried, "seconds": round(secs, 3), "reply": reply,
                "error": resp.get("error") if status != 200 else None,
                "first": first, "picked_unit": labels.get(first), "answer_unit": q["answer_unit"],
                "correct": labels.get(first) == q["answer_unit"], "service_first": q["service_first"],
                "usage": resp.get("usage") if status == 200 else None, "response_model": resp.get("model"),
                "deployment": h.get("x-litellm-model-id"), "model_group": h.get("x-litellm-model-group"),
                "api_base": h.get("x-litellm-model-api-base"), "cost": h.get("x-litellm-response-cost"),
                "attempted_fallbacks": h.get("x-litellm-attempted-fallbacks"), "call_id": h.get("x-litellm-call-id"),
                "response_id": resp.get("id") if status == 200 else None}   # the spend log's key for a success

    t0 = time.monotonic()
    with cf.ThreadPoolExecutor(int(os.environ.get("CONCURRENCY", "4"))) as ex, open(out, "w") as f:
        done = 0
        for line in ex.map(one, qs):
            f.write(json.dumps(line, sort_keys=True, ensure_ascii=False) + "\n")
            done += 1
            if done % 10 == 0 or done == len(qs):
                print(f"{done}/{len(qs)} answered, {time.monotonic() - t0:.0f} s", flush=True)
    lines = [json.loads(x) for x in open(out)]
    seen = {}
    for x in lines:   # what failed, once per status (an error body holds no key)
        for st in x["retried"] + ([x["status"]] if x["status"] != 200 else []):
            seen.setdefault(st, x["error"] if x["status"] == st else "(retried, then answered)")
    retries = sum(len(x["retried"]) for x in lines)
    print(f"retries {retries}: {dict(collections.Counter(st for x in lines for st in x['retried']))}; "
          f"final statuses {dict(collections.Counter(x['status'] for x in lines))}")
    for st, err in seen.items():
        print(f"  first {st}: {str(err)[:300]}")
    ok = [x for x in lines if x["status"] == 200]
    tok_in = sum(x["usage"]["prompt_tokens"] for x in ok)
    tok_out = sum(x["usage"]["completion_tokens"] for x in ok)
    print(json.dumps({"route": route, "run": run, "questions": len(lines), "http_200": len(ok),
                      "parsed": sum(x["first"] is not None for x in lines),
                      "top1": round(sum(x["correct"] for x in lines) / len(lines), 4),
                      "sheets": sum(x["sheets"] for x in lines), "input_tokens": tok_in, "output_tokens": tok_out,
                      "cost": round(sum(float(x["cost"] or 0) for x in ok), 4),
                      "deployments": sorted({x["deployment"] for x in ok if x["deployment"]}),
                      "p50_s": sorted(x["seconds"] for x in ok)[len(ok) // 2] if ok else None}))


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__.split("\n\n")[1])
    ask(*sys.argv[1:])
