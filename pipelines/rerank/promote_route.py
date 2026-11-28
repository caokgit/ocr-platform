"""Move the rerank step's champion route to a candidate, only on a gate report that passed against the current one.

    MLFLOW_TRACKING_URI=http://localhost:5000 python3 -I pipelines/rerank/promote_route.py <report run id>

Spec: docs/specs/serving.md#decisions, row 14. Reads the report's tags from MLflow's REST API (no package needed) and
edits pipelines/rerank/routes.yaml only when the report is a gate report (kind gate), it passed, and it judged the
candidate against the route routes.yaml names now (the same gateway model and prompt sha256), and the candidate's
prompt file in Git still has the sha256 the report recorded. Otherwise it refuses, says why, and changes nothing
(exit 1). It never commits: a person reads the diff and commits it, and Argo CD syncs the gateway from Git.
"""
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUTES = HERE / "routes.yaml"


def tags(run_id):
    url = os.environ.get("MLFLOW_TRACKING_URI", "http://localhost:5000").rstrip("/")  # MLflow allows only localhost:5000
    q = urllib.parse.urlencode({"run_id": run_id})
    with urllib.request.urlopen(f"{url}/api/2.0/mlflow/runs/get?{q}", timeout=30) as r:
        run = json.load(r)["run"]
    return {t["key"]: t["value"] for t in run["data"].get("tags", [])}


def current(text):
    block = re.search(r"^rerank:\n((?:[ \t]+.*\n?)+)", text, re.M).group(1)
    return {k: v for k, v in re.findall(r"^\s+(\w+):\s*(\S+)", block, re.M)}


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.split("\n\n")[1])
    report = sys.argv[1]
    t = tags(report)
    text = ROUTES.read_text()
    now = current(text)
    why = []
    if t.get("kind") != "gate":
        why.append(f"the run is not a gate report (kind {t.get('kind')})")
    elif t.get("passed") != "True":
        why.append(f"the report did not pass: top-1 {t.get('top1_candidate')} against {t.get('top1_champion')}, "
                   f"m3 {t.get('m3')}, verdict {t.get('verdict')}")
    if t.get("kind") == "gate" and (t.get("champion_route"), t.get("champion_prompt_sha256")) != \
            (now["model"], now["prompt_sha256"]):
        why.append(f"it judged {t.get('champion_route')} with prompt {str(t.get('champion_prompt_sha256'))[:8]}, "
                   f"not the current champion {now['model']} with {now['prompt_sha256'][:8]}")
    prompt = HERE / "prompts" / str(t.get("candidate_prompt"))
    if t.get("kind") == "gate" and (not prompt.is_file() or
                                     hashlib.sha256(prompt.read_bytes()).hexdigest() != t.get("candidate_prompt_sha256")):
        why.append(f"prompts/{t.get('candidate_prompt')} in Git is not the file the report scored")
    if why:
        print(f"REFUSED: report {report} ({t.get('candidate_route')} with {t.get('candidate_prompt')}): " + "; ".join(why))
        print(f"routes.yaml unchanged: rerank is {now['model']} with {now['prompt']}")
        sys.exit(1)
    new = {"model": t["candidate_route"], "prompt": f"prompts/{t['candidate_prompt']}",
           "prompt_sha256": t["candidate_prompt_sha256"], "report": report}
    for key, value in new.items():
        text = re.sub(rf"(^rerank:\n(?:[ \t]+.*\n)*?[ \t]+{key}:[ \t]*)\S+", rf"\g<1>{value}", text, count=1, flags=re.M)
    ROUTES.write_text(text)
    print(f"PROMOTED in routes.yaml (not committed): rerank {now['model']} -> {new['model']}, prompt {new['prompt']}, "
          f"report {report} ({t.get('verdict')}, top-1 {t.get('top1_candidate')} against {t.get('top1_champion')})")


if __name__ == "__main__":
    main()
