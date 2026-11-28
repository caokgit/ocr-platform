"""The gold-set gate's scoring, a pure function of the answers files and the gold questions (T4: the same files give
the same numbers).

    python gold_gate.py noise <answers of run 1> <answers of run 2>     # F11: GPT against itself, m3
    python gold_gate.py gate <champion's noise report run id> <candidate answers>   # F12, F14: a route against it
    python gold_gate.py rebuild <report run id>                         # F13: the report again from its stored files
    MANIFEST=renders/doc-01a15494/manifest.json python gold_gate.py document <answers>   # F19: one document's reranks

Spec: docs/specs/serving.md#decisions (rows 10, 11, 14) and #the-gold-set-gate. Top-1 is the share of questions whose
first label is the person's pick (an unparsed or failed answer counts as wrong, and is counted). The interval: 2,000
resamples of the gold set's results (the clusters), seed 0, the 2.5th and 97.5th percentiles of the pooled
difference, as the 2b gate resamples documents.

noise: run 2 minus run 1; m3 is the larger absolute end of that interval, not below 0.02 (row 10).
gate: the champion is the current route in routes.yaml, judged by its recorded noise report: its two runs' answers
and its m3, both fixed before any candidate call. A question's champion score is the mean of its two runs (0, 1/2 or
1), so the champion's own noise is halved rather than one run picked. The candidate passes when the lower end of the
interval of candidate minus champion is at least -m3, and is better when it is above 0. Also reported: the fit share
(answers from the candidate's own deployment, not a fallback), GPT calls and input tokens avoided per result, cost
and latency per route.
rebuild: reads a report's stored answers, recomputes every answer's correctness from its raw reply against the gold
questions (their sha256 checked against the manifest), and compares the scores' sha256 with the report's tag. A
rebuild runs this file at the synced commit; a report scored by an older scorer (its tag lab/git-commit) rebuilds
equal only if the scoring did not change in between, so the line also prints both commits.

Every mode recomputes `correct` from the raw reply and the gold answer, so a report depends only on the gold snapshot
(through the questions file) and the replies. The report goes to MLflow (experiment rerank-gate) with every answers
file it used, the scores and the scores' sha256; the gate never edits routes.yaml (promote_route.py does)."""
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import numpy as np

RESAMPLES, SEED, M3_FLOOR = 2000, 0, 0.02
EXPERIMENT = "rerank-gate"
ROUTES = Path(os.environ.get("ROUTES", "/code/routes.yaml"))


def parse(reply, labels):
    """The first label a reply names: {"first": label} in a JSON object, else the first label-shaped token."""
    text = (reply or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    first = None
    if m:
        try:
            first = json.loads(m.group(0)).get("first")
        except (json.JSONDecodeError, AttributeError):
            first = None
    if first not in labels:
        hit = re.search(r"C\d\d", text)
        first = hit.group(0) if hit and hit.group(0) in labels else None
    return first


def read(path):
    return [json.loads(line) for line in open(path)]


def rescore(lines, answers):
    """Each line's correctness again, from its raw reply and the gold answer of its question."""
    out = []
    for x in lines:
        first = parse(x["reply"], x["labels"]) if x["status"] == 200 and x["reply"] else None
        out.append(x | {"first": first, "correct": first is not None and x["labels"][first] == answers[x["question"]]})
    return out


def gold():
    """The questions' gold answers, from the bucket, checked against the manifest (and so the gold snapshot)."""
    import boto3
    s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name="us-east-1")
    key = os.environ.get("MANIFEST") or "renders/manifest.json"
    manifest = json.loads(s3.get_object(Bucket="lab-lake", Key=key)["Body"].read())
    raw = s3.get_object(Bucket="lab-lake", Key=manifest["questions"]["object"])["Body"].read()
    if hashlib.sha256(raw).hexdigest() != manifest["questions"]["sha256"]:
        sys.exit("questions.jsonl differs from the manifest")
    qs = [json.loads(line) for line in raw.decode().splitlines()]
    return manifest, {q["id"]: q["answer_unit"] for q in qs}


def clusters(lines):
    by = defaultdict(list)
    for x in lines:
        by[x["result_id"]].append(x["question"])
    return [by[k] for k in sorted(by)]


def top1(lines):
    return sum(x["correct"] for x in lines) / len(lines)


def interval(a, b, groups):
    """b minus a over resampled results; a and b map a question to its score (0 to 1)."""
    rng = np.random.default_rng(SEED)
    n = len(groups)
    diffs = []
    for _ in range(RESAMPLES):
        qs = [q for i in rng.integers(0, n, n) for q in groups[i]]
        diffs.append(sum(b[q] for q in qs) / len(qs) - sum(a[q] for q in qs) / len(qs))
    lo, hi = np.percentile(diffs, [2.5, 97.5])
    return float(lo), float(hi)


def usage(lines):
    ok = [x for x in lines if x["status"] == 200]
    return {"calls": len(lines), "http_200": len(ok), "parsed": sum(x["first"] is not None for x in lines),
            "input_tokens": sum(x["usage"]["prompt_tokens"] for x in ok),
            "output_tokens": sum(x["usage"]["completion_tokens"] for x in ok),
            "cost_usd": round(sum(float(x["cost"] or 0) for x in ok), 6),
            "p50_s": sorted(x["seconds"] for x in ok)[len(ok) // 2] if ok else None,
            "p95_s": sorted(x["seconds"] for x in ok)[int(len(ok) * 0.95)] if ok else None,
            "deployments": sorted({x["deployment"] for x in ok if x["deployment"]}),
            "fallbacks": sum(1 for x in ok if x.get("attempted_fallbacks") not in (None, "0"))}


def same_inputs(runs, keys):
    first = runs[0][0]
    for key in keys:
        if {x[key] for r in runs for x in r} != {first[key]}:
            sys.exit(f"the runs differ in {key}")
    qsets = [{x["question"] for x in r} for r in runs]
    if any(q != qsets[0] for q in qsets):
        sys.exit("the runs answered different questions")
    sheets = [{x["question"]: x["sheets_sha256"] for x in r} for r in runs]
    if any(s != sheets[0] for s in sheets):
        sys.exit("the runs saw different sheets")


def noise_scores(r1, r2):
    same_inputs([r1, r2], ("route", "prompt_sha256", "questions_sha256", "gold_snapshot"))
    q1, q2 = {x["question"]: x for x in r1}, {x["question"]: x for x in r2}
    groups = clusters(r1)
    lo, hi = interval({q: x["correct"] for q, x in q1.items()}, {q: x["correct"] for q, x in q2.items()}, groups)
    return {"kind": "noise", "route": r1[0]["route"], "prompt_sha256": r1[0]["prompt_sha256"],
            "questions_sha256": r1[0]["questions_sha256"], "gold_snapshot": r1[0]["gold_snapshot"],
            "questions": len(q1), "results": len(groups), "resamples": RESAMPLES, "seed": SEED,
            "top1_run1": round(top1(r1), 4), "top1_run2": round(top1(r2), 4),
            "diff": round(top1(r2) - top1(r1), 4), "interval": [round(lo, 4), round(hi, 4)],
            "m3": round(max(abs(lo), abs(hi), M3_FLOOR), 4), "m3_floor": M3_FLOOR,
            "same_first": sum(q1[q]["first"] == q2[q]["first"] for q in q1),
            "service_first_top1": round(sum(x["service_first"] for x in r1) / len(r1), 4),
            "run1": usage(r1), "run2": usage(r2)}


def gate_scores(cand, ch1, ch2, m3, champion_report):
    same_inputs([cand, ch1, ch2], ("questions_sha256", "gold_snapshot"))
    same_inputs([ch1, ch2], ("route", "prompt_sha256"))
    c = {x["question"]: x for x in cand}
    a1, a2 = {x["question"]: x for x in ch1}, {x["question"]: x for x in ch2}
    champ = {q: (a1[q]["correct"] + a2[q]["correct"]) / 2 for q in c}
    groups = clusters(cand)
    lo, hi = interval(champ, {q: x["correct"] for q, x in c.items()}, groups)
    ok = [x for x in cand if x["status"] == 200]
    gpt = {x["deployment"] for x in ch1 + ch2 if x["deployment"]}
    own = [x for x in ok if x.get("attempted_fallbacks") in (None, "0")]   # answered by the candidate's own name
    # what GPT took for these questions in the champion's first run: the calls and input tokens the candidate avoided
    # (only answers from a deployment other than the champion's: a GPT candidate avoids no GPT call)
    off_gpt = [x for x in own if x["deployment"] and x["deployment"] not in gpt]
    avoided_tokens = sum(a1[x["question"]]["usage"]["prompt_tokens"] for x in off_gpt if a1[x["question"]]["usage"])
    cand_top1, champ_top1 = top1(cand), sum(champ.values()) / len(champ)
    passed, better = lo >= -m3, lo > 0
    return {"kind": "gate", "candidate_route": cand[0]["route"], "candidate_prompt": cand[0]["prompt_file"],
            "candidate_prompt_sha256": cand[0]["prompt_sha256"], "champion_route": ch1[0]["route"],
            "champion_prompt": ch1[0]["prompt_file"], "champion_prompt_sha256": ch1[0]["prompt_sha256"],
            "champion_report": champion_report, "questions_sha256": cand[0]["questions_sha256"],
            "gold_snapshot": cand[0]["gold_snapshot"], "questions": len(c), "results": len(groups),
            "resamples": RESAMPLES, "seed": SEED, "m3": m3,
            "top1_candidate": round(cand_top1, 4), "top1_champion": round(champ_top1, 4),
            "top1_champion_runs": [round(top1(ch1), 4), round(top1(ch2), 4)],
            "diff": round(cand_top1 - champ_top1, 4), "interval": [round(lo, 4), round(hi, 4)],
            "passed": passed, "better": better,
            "verdict": ("better" if better else "passed") if passed else "failed",
            "fit_share": round(len(own) / len(cand), 4), "answered_by_candidate": len(own),
            "answered_by_fallback": len(ok) - len(own),
            "gpt_calls_avoided_per_result": round(len(off_gpt) / len(groups), 2),
            "gpt_input_tokens_avoided_per_result": round(avoided_tokens / len(groups)),
            "candidate": usage(cand), "champion_run1": usage(ch1), "champion_run2": usage(ch2)}


def document_scores(lines):
    """One document's reranks: each answer against the service's own first pick (a reference, not a human's)."""
    ok = [x for x in lines if x["status"] == 200]
    return {"kind": "document", "route": lines[0]["route"], "prompt_sha256": lines[0]["prompt_sha256"],
            "run": lines[0]["result_id"], "questions_sha256": lines[0]["questions_sha256"], "elements": len(lines),
            "agree_with_service": sum(x["correct"] for x in lines), "usage": usage(lines),
            "answers": [{"element": x["element_code"], "first": x["first"], "deployment": x["deployment"],
                         "agrees": x["correct"], "seconds": x["seconds"]} for x in sorted(lines, key=lambda x: x["element_code"])],
            "all_by_own_name": all(x.get("attempted_fallbacks") in (None, "0") for x in ok)}


def digest(scores):
    return hashlib.sha256(json.dumps(scores, sort_keys=True).encode()).hexdigest()


def log(scores, files, run_name, extra_tags=None):
    sha = digest(scores)
    print(json.dumps(scores, indent=1))
    print(f"scores sha256 {sha}")
    if not os.environ.get("MLFLOW_TRACKING_URI"):
        return sha
    import mlflow
    mlflow.set_experiment(EXPERIMENT)
    tags = {k: str(v) for k, v in scores.items() if not isinstance(v, (dict, list))}
    with mlflow.start_run(run_name=run_name) as run:
        mlflow.set_tags(tags | (extra_tags or {}) | {"scores_sha256": sha,
                                                    "lab/git-commit": os.environ.get("LAB_GIT_COMMIT", ""),
                                                    "argo_workflow": os.environ.get("ARGO_WORKFLOW", "")})
        mlflow.log_metrics({k: float(v) for k, v in scores.items()
                            if isinstance(v, (int, float)) and not isinstance(v, bool)} |
                           ({"interval_lo": scores["interval"][0], "interval_hi": scores["interval"][1]}
                            if "interval" in scores else {}))
        for f in files:
            mlflow.log_artifact(f, "answers")
        mlflow.log_dict(scores, "scores.json")
        print(f"MLflow run {run.info.run_id} in {EXPERIMENT}")
    return sha


def download(run_id, dest):
    import mlflow
    path = Path(mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path="answers", dst_path=str(dest)))
    return {p.name: p for p in path.iterdir()}


def champion_files(report, dest):
    """The champion's two recorded runs and its m3, from its noise report; it must be routes.yaml's current route."""
    import mlflow
    run = mlflow.get_run(report)
    if run.data.tags.get("kind") != "noise":
        sys.exit(f"{report} is not a noise report")
    files = download(report, dest)
    ch1, ch2 = read(files["answers-1.jsonl"]), read(files["answers-2.jsonl"])
    text = ROUTES.read_text()
    model = re.search(r"^rerank:\s*\n\s+model:\s*(\S+)", text, re.M).group(1)
    prompt_sha = re.search(r"^rerank:(?:\n\s+.*)*?\n\s+prompt_sha256:\s*([0-9a-f]{64})", text, re.M).group(1)
    if (ch1[0]["route"], ch1[0]["prompt_sha256"]) != (model, prompt_sha):
        sys.exit(f"{report} judged {ch1[0]['route']} with prompt {ch1[0]['prompt_sha256'][:8]}; the champion in "
                 f"routes.yaml is {model} with {prompt_sha[:8]}")
    return files, ch1, ch2, float(run.data.metrics["m3"])


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "noise":
        _, answers = gold()
        r1, r2 = rescore(read(args[1]), answers), rescore(read(args[2]), answers)
        scores = noise_scores(r1, r2)
        log(scores, args[1:], f"noise-{scores['route']}", {"kind": "noise"})
        print(f"m3 = {scores['m3']} (interval of run 2 minus run 1: [{scores['interval'][0]:+.4f}, "
              f"{scores['interval'][1]:+.4f}], floor {M3_FLOOR}); top-1 {scores['top1_run1']} and "
              f"{scores['top1_run2']}; the same first label in {scores['same_first']} of {scores['questions']}")
    elif len(args) == 3 and args[0] == "gate":
        _, answers = gold()
        with tempfile.TemporaryDirectory() as tmp:
            files, ch1, ch2, m3 = champion_files(args[1], tmp)
            cand = rescore(read(args[2]), answers)
            scores = gate_scores(cand, rescore(ch1, answers), rescore(ch2, answers), m3, args[1])
            log(scores, [args[2], files["answers-1.jsonl"], files["answers-2.jsonl"]],
                f"gate-{scores['candidate_route']}-{Path(scores['candidate_prompt']).stem}", {"kind": "gate"})
        print(f"{scores['verdict'].upper()}: {scores['candidate_route']} with {scores['candidate_prompt']} top-1 "
              f"{scores['top1_candidate']} against the champion's {scores['top1_champion']} "
              f"({scores['champion_route']}, runs {scores['top1_champion_runs']}); interval of candidate minus "
              f"champion [{scores['interval'][0]:+.4f}, {scores['interval'][1]:+.4f}], m3 {m3}; fit share "
              f"{scores['fit_share']} ({scores['answered_by_candidate']} by the candidate, "
              f"{scores['answered_by_fallback']} by a fallback)")
    elif len(args) == 2 and args[0] == "document":
        _, answers = gold()
        scores = document_scores(rescore(read(args[1]), answers))
        log(scores, [args[1]], f"document-{scores['run'][:8]}-{scores['route']}", {"kind": "document"})
        print(f"document {scores['run'][:8]}: {scores['route']} answered {scores['usage']['http_200']} of "
              f"{scores['elements']} elements, agreeing with the service's first pick on {scores['agree_with_service']}; "
              f"deployments {scores['usage']['deployments']}, every answer by its own name {scores['all_by_own_name']}; "
              f"p50 {scores['usage']['p50_s']} s")
    elif len(args) == 2 and args[0] == "rebuild":
        import mlflow
        run = mlflow.get_run(args[1])
        kind, want = run.data.tags.get("kind"), run.data.tags.get("scores_sha256")
        _, answers = gold()
        with tempfile.TemporaryDirectory() as tmp:
            files = download(args[1], tmp)
            if kind == "noise":
                scores = noise_scores(*(rescore(read(files[f"answers-{i}.jsonl"]), answers) for i in (1, 2)))
            elif kind == "gate":
                scores = gate_scores(rescore(read(files["answers-candidate.jsonl"]), answers),
                                     *(rescore(read(files[f"answers-{i}.jsonl"]), answers) for i in (1, 2)),
                                     float(run.data.tags["m3"]), run.data.tags["champion_report"])
            else:
                sys.exit(f"{args[1]}: kind {kind}, not a report")
        got = digest(scores)
        print(f"rebuilt {kind} report {args[1]} from its {len(files)} answers files and the gold questions: scores "
              f"sha256 {got}; the report's {want}: {'EQUAL' if got == want else 'DIFFERENT'} (scored at "
              f"{run.data.tags.get('lab/git-commit', '?')[:7]}, rebuilt at {os.environ.get('LAB_GIT_COMMIT', '?')[:7]})")
        if got != want:
            sys.exit(1)
    else:
        sys.exit(__doc__.split("\n\n")[1])


if __name__ == "__main__":
    main()
