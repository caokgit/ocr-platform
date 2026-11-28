"""F0 (a): which of the renders the gold set needs still exist in the client's Blob. Read-only listings; prints counts.

    AZURE_CONFIG_DIR=$PWD/.scratch_az python3 -I pipelines/rerank/probe_renders.py <folder of gold_renders.py's out.json>

Spec: docs/specs/serving.md#acceptance (F0 a). `--auth-mode key`: az fetches each account's key in memory per call
(the owner's identity has no blob-data role, docs/lab/azure-data.md#storage); only `list` is run. Each account's
subscription is named, else az looks for the key in the default one and fails with NoAuthenticationInformation."""
import json, os, subprocess, sys, collections
S = sys.argv[1]
d = json.load(open(f"{S}/gold_renders.json"))  # written by gold_renders.py
ACC = {"dev": ("<client-dev-subscription>", "<client-dev-storage>"), "stg": ("<client-stg-subscription>", "<client-stg-storage>")}
prefixes = collections.defaultdict(set)
for key, env in d["need"].items():
    prefixes[env].add(key.split("/renders/")[0] + "/renders/")
found, sizes = {}, {}
for env, ps in prefixes.items():
    sub, acc = ACC[env]
    for p in sorted(ps):
        out = subprocess.run(["az", "storage", "blob", "list", "--subscription", sub, "--account-name", acc,
                              "--container-name", "garment spec-artifacts", "--auth-mode", "key", "--prefix", p,
                              "--query", "[].{n:name, s:properties.contentLength}", "-o", "json", "--only-show-errors"],
                             capture_output=True, text=True, timeout=180)
        if out.returncode:
            print(env, "listing failed:", out.stderr.strip().splitlines()[-1][:160]); continue
        for b in json.loads(out.stdout):
            found[b["n"]] = env; sizes[b["n"]] = b["s"]
have = {k for k in d["need"] if k in found}
by_env = collections.Counter(d["need"][k] for k in have); want = collections.Counter(d["need"].values())
print(f"documents listed: {sum(len(v) for v in prefixes.values())}; renders needed {len(d['need'])} {dict(want)}; present {len(have)} {dict(by_env)}")
print(f"bytes of the present annotated renders: {sum(sizes[k] for k in have):,}")
ok = sum(1 for keys in d["per_pick"] if keys and all(k in have for k in keys))
part = sum(1 for keys in d["per_pick"] if keys and any(k in have for k in keys) and not all(k in have for k in keys))
print(f"picks with every candidate's render present: {ok}; partly: {part}; with no candidate: {sum(1 for k in d['per_pick'] if not k)}")
json.dump(sorted(have), open(f"{S}/renders_present.json", "w"))
