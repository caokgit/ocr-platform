# Model serving

Stage 7c of the [map](README.md): the detector on Triton, the gateway and vLLM, and the gold-set gate, as the
[serving spec](../specs/serving.md) builds them ([D7](../design.md#decisions), [D20](../design.md#decisions)). Written
step by step as each one first ran: steps 0 to 3 and step 4 in part (2026-11-24 to 27); 3h and 4e were not run, since
the lab closed on 2026-11-28 ([the 3a review](../phases/phase-3a-serving.md#8-what-the-next-phase-inherits)).
Last verified: 2026-11-24 and 25, step 0, step 1, step 2, step 3.

## Overview

```mermaid
flowchart LR
  p0["0. The probes (F0)<br/>renders, the Azure key,<br/>Triton on the driver"] --> p1["1. The detector<br/>on Triton (T5)"]
  p1 --> p2["2. Renders copied;<br/>the gateway, GPT's noise"]
  p2 --> p3["3. vLLM and<br/>the gold-set gate"]
  p3 --> p4["4. Day 2,<br/>one document"]
```

## Prerequisites

| Needs | Check | If not |
|---|---|---|
| Where and mode: probes (a) and (b) anywhere, no VPN, Auto; probe (c) the box (office, or home with the VPN on), Manual (2026-11-24: Auto by the owner's choice, watching) | | [Which mode](../../AGENTS.md#which-mode-a-session-runs-in-owner-2026-10-25) |
| `az` logged in, tokens in `.scratch_az/` | `az account show` prints `<client-dev-subscription> Enabled` | Data access, step 1 (the lab's private runbook) |
| The copy of the client's tables on the laptop | `ls data/snapshots/2026-11-01-ffcc03c52aea` lists `dev_odoo dev_svc stg_odoo stg_svc` | [Data path, step 1](data-path.md#1-take-the-snapshot-laptop) |
| For (c): the lab can start | [Lab session](lab-session.md) | |
| For step 2: cosign in `.toolchain/bin` (3.1.4, its sha256 checked against the release's `cosign_checksums.txt`) | `.toolchain/bin/cosign version` prints `v3.1.4` | [Step 2a](#2-the-renders-the-gateway-gpts-noise) |
| For step 2 from home: `BOX=gpu-box-relay` for Ansible | `echo $BOX` | [Row](../known-failure-modes.md) |

## Steps

### 0. The probes (F0)

Why: three facts the spec could not read from a desk decide its rows before any build ([F0](../specs/serving.md#acceptance)).

**(a) Do the renders the gold set needs survive in the client's Blob?** The gold set is rebuilt on the laptop by the same join
as `gold.py`, then each document's `renders/` folder is listed (read-only; the account key is fetched in memory by
`az` per call):

```bash
python3 -I pipelines/rerank/gold_renders.py data/snapshots/2026-11-01-ffcc03c52aea $OUT/gold_renders.json
AZURE_CONFIG_DIR=$PWD/.scratch_az python3 -I pipelines/rerank/probe_renders.py $OUT
```

(`$OUT` a folder outside the repo.) Output (REAL, 2026-11-24, home, no VPN):

```text
picks 200 {'dev': 90, 'stg': 110}; excluded 50 {'page image gone': 50}; kept service first 172
candidates per pick: median 2, max 27, with none 8
distinct annotated renders needed 110 by service env {'stg': 98, 'dev': 12}; runs 21
documents listed: 20; renders needed 110 {'stg': 98, 'dev': 12}; present 110 {'stg': 98, 'dev': 12}
bytes of the present annotated renders: 93,884,731
picks with every candidate's render present: 192; partly: 0; with no candidate: 8
```

Check: the first line equals B10 ([data path, step 5](data-path.md#5-the-gold-sets-box-then-laptop)); every needed
render present. Of the 192 picks with candidates, 130 are a real choice (2 or more candidates) from 12 results, 62
have one ([spec, decision 9](../specs/serving.md#decisions)).
If you see `ErrorCode:NoAuthenticationInformation` on the stg account: `az` looked for its key in the default
subscription (dev); the script names each account's subscription.

**(b) Can the owner's Azure role give the gateway a key?** Roles only, with groups; no key is fetched:

```bash
export AZURE_CONFIG_DIR=$PWD/.scratch_az
ME=$(az ad signed-in-user show --query id -o tsv)
ID=$(az cognitiveservices account show --subscription <client-dev-subscription> -g <client-foundry-rg> -n <client-foundry-account> --query id -o tsv)
az role assignment list --assignee "$ME" --scope "$ID" --include-inherited --include-groups \
  --query "[].{role:roleDefinitionName, at:scope}" -o tsv | sed -E 's#/subscriptions/[0-9a-f-]+#/subscriptions/<sub>#'
az role definition list --name "Foundry User" --query "[0].permissions[0].actions" -o tsv | grep -i listkeys
```

Output (REAL, 2026-11-24; the management group's path shortened):

```text
User Access Administrator   /
Owner                       /subscriptions/<sub>
Foundry User                /subscriptions/<sub>/resourceGroups/<client-foundry-rg>/providers/Microsoft.CognitiveServices/accounts/<client-foundry-account>
Owner                       /managementGroups/<mg>
Microsoft.CognitiveServices/accounts/listkeys/action
```

Check: a role that holds `listkeys` on the account; the account's `disableLocalAuth` is `false`
(`az cognitiveservices account list --subscription <client-dev-subscription> --query "[].{n:name, local:properties.disableLocalAuth}"`).
If you see only User Access Administrator and Foundry User: `--include-groups` is missing; Owner comes through a group.

**(c) Does the Triton image start on the box's driver?** Start the lab ([lab session, step 2](lab-session.md#2-start-the-lab)),
open the tunnel (step 3), then one pod on GPU 1 with an empty model repository,
[triton-probe.yaml](../../infra/tests/triton-probe.yaml):

```bash
.toolchain/bin/kubectl apply -f infra/tests/triton-probe.yaml
.toolchain/bin/kubectl logs -f triton-probe 2>&1 | python3 tools/mask.py
.toolchain/bin/kubectl logs triton-probe | grep -E '^(CUDA_VERSION|TRT_VERSION)=' | tr . _
.toolchain/bin/kubectl get pod triton-probe -o jsonpath='{.status.containerStatuses[0].imageID}'
.toolchain/bin/kubectl delete pod triton-probe
```

Output (REAL, 2026-11-24 11:38 to 11:51, home with the VPN on; the image pulled in about 12 minutes; trimmed):

```text
NVIDIA_TRITON_SERVER_VERSION=26.10
TRITON_SERVER_VERSION=2.74.0
libnvinfer.so.11.4.0
0, GPU-<uuid>, 610.43.02, 915 MiB
{"name":"triton","version":"2.74.0","extensions":[...]}
--- ready: 200
"CUDA memory pool is created on device 0 with size 67108864"
"Started GRPCInferenceService at 0.0.0.0:8001"
"Started HTTPService at 0.0.0.0:8000"
"Started Metrics Service at 0.0.0.0:8002"
CUDA_VERSION=13_4_3_001
TRT_VERSION=11_4_0_106
nvcr.io/nvidia/tritonserver@sha256:b404f7de5dbeeefe0b17d7d149745a50d0989a25d0d831433b5ba63c716c2fcd
```

Check: ready 200; the GPU's UUID is GPU 1's; TensorRT 11.4.0.106.
Then stop the lab ([lab session, step 4](lab-session.md#4-stop-the-lab)).
If you see `CUDA_VERSION=<ip>`: `tools/mask.py` reads a dotted version of four numbers as an address; print it with
the dots changed, as above ([row](../known-failure-modes.md)).
If you see `lab-up` fail at the GPU reservation with `failed calling webhook "mpod.kb.io" ... no endpoints available
for service "kueue-webhook-service"`: Kueue was not back yet; `lab-up` now waits for it, and a rerun completes
([row](../known-failure-modes.md)).
If you see `kubectl` time out (`TLS handshake timeout`) during the pull: the box's disk is busy (13 to 15% IO wait on
2026-11-24); wait, the pull goes on.

### 1. The detector on Triton (T5)

Why: serve `@champion` in four precisions and measure each against today's CPU on the 341 test pages before anything
is served ([spec, decisions 2 to 5 and 7](../specs/serving.md#decisions)). The lab up ([lab session](lab-session.md)),
the tunnel open, `KUBECONFIG=$PWD/.scratch_kube/config`.

**1a. Install: push, the credentials, the placeholder as a queue workload.** Argo CD installs the queue's new quotas
and LocalQueues ([queue.yaml](../../infra/argocd/lab-ml/queue.yaml)) and the [serving chart](../../pipelines/serving/)
from Git; the two S3 identities are made by hand, straight into the cluster; `lab-up` then recreates the GPU 0
placeholder as a workload of the LocalQueue `reserve`. Push with the VPN off, then:

```bash
.toolchain/bin/kubectl get applications -n argocd serving lab-ml
python3 -I infra/scripts/lab-credentials.py
.toolchain/bin/kubectl rollout restart deployment/seaweedfs-all-in-one -n lab-data
.venv/bin/ansible-playbook infra/ansible/lab-up.yml --check --diff | python3 tools/mask.py
.venv/bin/ansible-playbook infra/ansible/lab-up.yml | python3 tools/mask.py
python3 -I infra/scripts/serve.py status
```

Output (REAL, 2026-11-24 12:30 to 12:34, home with the VPN on; trimmed):

```text
serving   Synced   Healthy
lab-ml    Synced   Healthy
S3 identity serving: missing; ai-team/serving-s3: missing
S3 identity triton: missing; lab-serve/triton-s3: missing
ai-team/serving-s3: created
lab-serve/triton-s3: created
seaweedfs-s3-config: identities added; restart SeaweedFS to load them
    "try 1: ai-team-docker-gpu0 is not a reserve workload; recreating it",
    "try 2: ai-team-docker-gpu0 holds nvidia1 ",
    "ai-team-docker-gpu0 holds /dev/nvidia0 (nvidia0 ), try 3"
queue lab-gpu: GPUs 1 of 2 in use; CPU 1m of 7; memory 32Mi of 12Gi
placeholder ai-team-docker-gpu0: Running reserve
NAME     WANT   READY
triton   0      <none>
```

Check: `serve.py status` shows the placeholder `Running reserve` and **1 of 2 GPUs in use** (the placeholder counted);
Triton at 0. Then each S3 identity writes only where it may (a key read from its Secret into the process, never
printed): `serving` writes `serving/scope-test.txt` and is refused at the root and under `models/`; `triton` is
refused everywhere (REAL, 12:35).
If you see a `git push` fail right after the VPN goes off: [reach the box, step 7](reach-the-box.md#7-turn-the-vpn-on-and-off-from-wsl-home).

**1b. Build `@champion`'s four variants (the AI engineer, once per version).** One command; `resolve` finds the
version and skips the rest when the bucket already holds its four variants (`-p rebuild=true` forces it); `export`
makes the three ONNX files on the CPU in the Ultralytics image; `plans` builds the TensorRT plans with the Triton
image's own `trtexec` on GPU 1, queued; `publish` writes the repository and an MLflow run
([build_engines.py](../../pipelines/serving/build_engines.py), [sync_champion.py](../../pipelines/serving/sync_champion.py)):

```bash
export KUBECONFIG=$PWD/.scratch_kube/ai-engineer
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/build-detector-engines -o name
```

Output (REAL, 2026-11-24 15:22 to 15:38, `build-detector-engines-8l9c9`; trimmed, the dotted version printed with
`_` so the mask leaves it):

```text
{"champion": "1", "weights_sha256": "8aa69a75...", "in_bucket": {... all false}, "build": true}
calibration: 500 of 1699 non-test pages, seed 0, sha256 a4577b7db4c5f2d56b830f6e1eae1ce4d54e70240da6497d69de764cea453513; in the test list: 0
ONNX FP32: {'input': [('images', [1, 3, 640, 640])], 'output': [('output0', [1, 5, 8400])]}, end2end False, opset 18
[modelopt][onnx] - INFO - Converted 366/368 nodes (99.46%) to fp16
"files": {"fp32": {"bytes": 9793528}, "fp16": {"bytes": 5011311}, "int8": {"bytes": 5294924}}, "seconds": 102.7
{"gpu_name": "NVIDIA GeForce RTX 3060", "gpu_uuid": "GPU-<uuid>", "gpu_free_mib_at_start": 11097, "device": "nvidia1"}
fp32: 67,905,316 bytes in 87.8 s, TensorRT 11_4_0_106
fp16: 52,244,260 bytes in 83.4 s, TensorRT 11_4_0_106
int8: 30,291,740 bytes in 403.6 s, TensorRT 11_4_0_106
s3://lab-lake/serving/models/detector_trt_int8/1/model.plan  30,291,740  6c11fa7e...
{"version": "1", "run": "44cf8202aa494f2f888a1b648ca50e97", "published": ["detector_onnx_fp32", "detector_trt_fp32", "detector_trt_fp16", "detector_trt_int8"]}
```

Check: the workflow `Succeeded`; the calibration list has 0 pages in the test list (F6); every plan by TensorRT
11.4.0.106 on GPU 1's UUID (F2); MLflow's experiment `region-detector-serving` has the run `build-v1` with the files'
sha256, the calibration list, the three `trtexec` logs, and version 1 carries the tag `serving_build_run_id`.
The ONNX keeps the raw head (`(1, 5, 8400)`): the client runs the NMS at the service's setting, as the gate scores the
`.pt` ([spec, decision 2](../specs/serving.md#decisions)).
If you see `export` `OOMKilled`: its memory below 10 GiB; if it runs for hours with tqdm bars of 1,558 steps: ModelOpt's
`calibrate_per_node` is on, one pass per image ([row](../known-failure-modes.md)).
If you see `argo stop` refused for `ai-engineer`: by design (2b); the platform engineer stops a workflow.

**1c. Start Triton (the platform engineer).** [serve.py](../../infra/scripts/serve.py) checks the box's memory and the
queue, scales Triton to one, waits for it, and prints the card it got:

```bash
export KUBECONFIG=$PWD/.scratch_kube/config
python3 -I infra/scripts/serve.py up triton
```

Output (REAL, 15:38):

```text
node memory available 16983 MiB; triton needs 5120 MiB (its limit plus 2048)
queue lab-gpu: 1 GPU free of 2; placeholder: Running reserve
triton-648b65555b-fcv4p Ready
card: NVIDIA GeForce RTX 3060, GPU-<uuid>, 826 MiB, 12288 MiB; device nvidia1 ; free 11095 MiB, floor 2000 MiB
8 files, 160,241,240 bytes from s3://lab-lake/serving/models/
```

Check: Ready in about 45 s; the card is GPU 1 (`nvidia1`, `GPU-1366f1b8...`), the placeholder still on GPU 0; the
server runs as `triton-server` (uid 1000: `kubectl exec ... -c triton -- id`).

**1d. T5: measure today's CPU and each variant (the AI engineer).** `cpu` times the `.pt` in a 2-CPU pod at 2 torch
threads; `triton` loads each variant alone, checks the response's `model_version`, scores it with the 2b gate's own
code and times it ([t5_measure.py](../../pipelines/serving/t5_measure.py)):

```bash
export KUBECONFIG=$PWD/.scratch_kube/ai-engineer
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/t5-measure -o name
```

Output (REAL, 15:56 to 16:04, `t5-measure-xbw26`; the MLflow run `t5-v1`, `1f961cde...`):

```text
T5, region-detector v1: 341 pages of 26 documents (test split dad44960...); intervals 2000 resamples of the documents, seed 0
row                  mAP50-95  recall  mAP50   prec  p50 ms  p95 ms   pages/s at 1,2,4,8  verdict
.pt on 640x640          0.953   0.950  0.990  0.965                                       F3's reference; minus the .pt on rect: mAP50_95 -0.0040, recall_service +0.0034
CPU (.pt, 2 CPUs)       0.957   0.947  0.990  0.962    28.8    31.3                 34.4  today's baseline (i7-14700K)
detector_onnx_fp32      0.953   0.950  0.990  0.965    15.5    18.7  59.7,100.5,135.3,114.3  conversion sane (within 0.002 of the .pt on 640x640, F3)
detector_trt_fp32       0.953   0.949  0.990  0.965    17.5    22.8  50.9,89.4,133.4,108.1   conversion sane
detector_trt_fp16       0.953   0.949  0.990  0.965    16.0    21.4  58.7,97.1,136.4,44.7    accepted (loss at most 0.005)
detector_trt_int8       0.937   0.944  0.989  0.967    15.9    21.4  58.2,98.2,150.1,67.6    accepted (loss at most 0.02)
detector_trt_fp16 minus detector_onnx_fp32: mAP50_95 -0.0001 [-0.0010, +0.0012], recall_service -0.0017 [-0.0052, +0.0000]
detector_trt_int8 minus detector_onnx_fp32: mAP50_95 -0.0157 [-0.0213, -0.0103], recall_service -0.0068 [-0.0145, +0.0015]
Triton compute per request: onnx_fp32 3.66 ms, trt_fp32 3.14, trt_fp16 1.52, trt_int8 1.47; queue 0.07 ms; served version 1 (= @champion) for all four
```

Check: every row's verdict as above (F3, F5); `served version 1 (= @champion)` for all four (F2); the CPU row's
`torch_threads` 2 in its JSON line (F4).
How to read it: Triton's own compute is 1.5 to 3.7 ms of a 16 ms page; the rest is the client's work (read the JPEG,
letterbox, HTTP, NMS). Throughput past 4 clients falls because the client pod has 4 CPUs, not because Triton does. The
`.pt` loses 0.004 mAP@50-95 when given the served graph's fixed 640×640 input instead of the gate's `rect` batches: a
cost of the fixed shape, not of the conversion.
**GPU memory** comes from Triton's own process, one fresh process per variant (the table's own column is too coarse:
Triton's card metric refreshes every 2 s and GPU 1 also holds the AI team's work). [triton-vram.py](../../infra/tests/triton-vram.py) restarts the server in place between variants (`kill 1`: the pod,
its GPU and its admission kept) and reads `nvidia-smi` inside the pod; the loop is in its header. Output (REAL, 16:06
to 16:12, run then as a scratch copy of the same steps):

```text
detector_onnx_fp32: fresh server 953 MiB; loaded +16; after one inference +150 MiB (the server's total 1103)
detector_trt_fp16: fresh server 1045 MiB; loaded +24; after one inference -2 MiB (the server's total 1043)
detector_trt_fp32: fresh server 941 MiB; loaded +122; after one inference +124 MiB (the server's total 1065)
detector_trt_int8: fresh server 1043 MiB; loaded -30; after one inference +70 MiB (the server's total 1113)
```

Check: the server's total 1,043 to 1,113 MiB; a variant's own share is within the fresh server's spread (941 to 1,045).
If you see the CPU row with `torch_threads` 8: Ultralytics' first `predict` resets torch's threads to
`min(8, CPUs - 1)`, and the pod sees the host's 28; set them after the warm-up ([row](../known-failure-modes.md)).
If you see `greenlet.error: Cannot switch to a different thread`: tritonclient's HTTP client shared across threads; one
process per client ([row](../known-failure-modes.md)).

**1e. Placement (F7, step 1's half).** With Triton up, a GPU pod in the AI team's queue must wait; the init check must
refuse a card below its floor:

```bash
export KUBECONFIG=$PWD/.scratch_kube/config
.toolchain/bin/kubectl apply -f infra/tests/queue-probe.yaml
.toolchain/bin/kubectl get pod queue-probe -n ai-team -o jsonpath='{.status.phase} {.spec.schedulingGates}'
python3 -I infra/scripts/serve.py status | head -1
```

Output (REAL, 15:40, Triton and the placeholder admitted):

```text
Pending [{"name":"kueue.x-k8s.io/admission"},{"name":"kueue.x-k8s.io/topology"}]
queue lab-gpu: GPUs 2 of 2 in use; CPU 2001m of 7; memory 3104Mi of 12Gi
```

Then, when a GPU of the count frees (on 2026-11-24 a Triton restart freed it at 15:43:57), the probe is admitted and
lands on GPU 1 (`NVIDIA GeForce RTX 3060, GPU-<uuid>...`, `nvidia1`); delete it after reading its log. The refusal
is tested through Git, since Argo CD's self-heal undoes a `kubectl patch` before the pod starts: a commit sets
`minFreeMiB.triton` to 13000 in [values.yaml](../../pipelines/serving/values.yaml), then `serve.py up triton`, then the
revert (REAL, 13:47):

```text
card: NVIDIA GeForce RTX 3060, GPU-<uuid>, 835 MiB, 12288 MiB; device nvidia1 ; free 11070 MiB, floor 13000 MiB
card busy: not starting
the card's free VRAM is below the floor (exit 75); scaled back to zero
```

Check: the probe `SchedulingGated` while the count is full, then on GPU 1; the refusal at exit 75 with Triton back at 0.
Then `serve.py down triton`, and stop the lab ([lab session, step 4](lab-session.md#4-stop-the-lab)): `lab-down` scales
`lab-serve` to zero first (`no server up` when it already is).

### 2. The renders, the gateway, GPT's noise

Why: the gold-set gate needs the candidates' renders in the bucket, one gateway in front of every model, and GPT's own
noise measured before any VLM is scored, since that noise sets the margin m3 ([spec, decisions 8 to 15](../specs/serving.md#decisions),
[the gold-set gate](../specs/serving.md#the-gold-set-gate)). Steps 2a and 2b run on the laptop with the VPN **off**;
the rest needs the lab up, the tunnel open, and from home the VPN **on**.

**2a. Read and verify the gateway's image (laptop, VPN off, once per LiteLLM version).** The newest patch labelled
LTS on the [release page](https://github.com/BerriAI/litellm/releases), its keyless signature checked with
[cosign](https://github.com/sigstore/cosign/releases) (installed into `.toolchain/bin` after its sha256 matched the
release's `cosign_checksums.txt`), its user read from the registry, and Trivy:

```bash
export DOCKER_CONFIG=$PWD/.scratch_cosign TUF_ROOT=$PWD/.scratch_cosign/sigstore GH_CONFIG_DIR=$PWD/.scratch_gh
.toolchain/bin/gh api 'repos/BerriAI/litellm/releases?per_page=40' -q '.[] | [.tag_name, .published_at, .name] | @tsv' | grep 1.108
.toolchain/bin/cosign verify \
  --certificate-identity https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com ghcr.io/berriai/litellm-non_root:v1.108.15 \
  | python3 -c "import json,sys; [print(s['critical']['image']['docker-manifest-digest'], s['optional']['githubWorkflowSha']) for s in json.load(sys.stdin)]"
TRIVY_CACHE_DIR=$PWD/.scratch_trivy .toolchain/bin/trivy image --quiet --scanners vuln --format json -o .scratch_trivy/litellm.json \
  ghcr.io/berriai/litellm-non_root@sha256:58f6d7c22857e2a755a3d3aee8d55d1662524a2a29b8035d58eafbbf45d88274
python3 -c "import json; d=json.load(open('.scratch_trivy/litellm.json')); print([(r['Target'][-28:], r['Class'], len(r.get('Vulnerabilities') or [])) for r in d['Results']])"
```

Output (REAL, 2026-11-24 16:42 to 16:49, home, Trivy 0.76.1; trimmed):

```text
v1.108.16   2026-11-23T22:12:26Z   v1.108.16
v1.108.15   2026-11-21T21:35:07Z   1.108.15 (LTS)
The following checks were performed on each of these signatures:
  - The cosign claims were validated
  - Existence of the claims in the transparency log was verified offline
  - The code-signing certificate was verified using trusted certificate authority certificates
sha256:58f6d7c22857e2a755a3d3aee8d55d1662524a2a29b8035d58eafbbf45d88274 ff7354704d3ae5a319e8ca48f0ab17037b042e84
[('...88274 (wolfi 20230201)', 'os-pkgs', 0), ('Node.js', 'lang-pkgs', 0), ('Python', 'lang-pkgs', 0)]
```

Check: the digest is the one pinned in [values.yaml](../../pipelines/rerank/values.yaml) and is not one the vendor
lists as compromised (1.107.0's `sha256:1bbcb144...`, [incident page](https://docs.litellm.ai/blog/security-incident-oct-21-2026));
the image's user is `65534` (its config blob on ghcr.io); 0 findings.
If you see `--key` refused or no signature found with a key: from 1.108.10 the images are signed keyless; the key of
2026-10-23 covers only the releases of 2026-10-24 to 2026-11-15 ([spec, decision 12](../specs/serving.md#decisions)).

**2b. The renders and the questions (laptop).** [prepare_renders.py](../../pipelines/rerank/prepare_renders.py)
rebuilds the gold picks by `gold.py`'s join on the copy, keeps the 130 real choices, and downloads every render the
gold set needs from the client's Blob (each account's key held in memory by the process):

```bash
AZURE_CONFIG_DIR=$PWD/.scratch_az python3 -I pipelines/rerank/prepare_renders.py download data/snapshots/2026-11-01-ffcc03c52aea data/renders
```

Output (REAL, 16:53, 60 s for the first 99):

```text
picks 200; real choices 130 from 12 results; renders 110 {'stg': 98, 'dev': 12}, of which the real choices ask 99
{'kept': 99, 'downloaded': 11}
renders 110, 93,884,731 bytes; questions 130, sha256 1722eee31577d71ba57022a929ca4a2be975391969ccb9da656af2b1cc7bb136; manifest sha256 d3d3a4f0684ace42bf6b0d339b77406023dc96281c10080740815f3511673221
candidates per question: median 2, max 27; sheets of 2: 315; the service's first pick kept in 110 of 130
```

Check: 130 real choices from 12 results and 110 renders of 93,884,731 bytes, F0 (a)'s numbers.

**2c. Install: push, the credentials, the renders into the bucket.** Argo CD installs the `litellm` role and database
([postgres.yaml](../../infra/argocd/lab-data/postgres.yaml)) and the [rerank chart](../../pipelines/rerank/) (the
gateway, its NetworkPolicies, `gate-rerank`) from Git; the credentials script makes the gateway's Secrets and, with
`--azure`, reads the Foundry key through `az` straight into its Secret:

```bash
export KUBECONFIG=$PWD/.scratch_kube/config AZURE_CONFIG_DIR=$PWD/.scratch_az
.toolchain/bin/kubectl get applications -n argocd rerank lab-data
python3 -I infra/scripts/lab-credentials.py --azure | grep -v ': exists'
python3 -I pipelines/rerank/prepare_renders.py upload data/renders
```

Output (REAL, 20:08 to 20:11, home with the VPN on; trimmed):

```text
rerank     Synced   Progressing
lab-data   Synced   Healthy
lab-data/lab-pg-litellm: created
lab-serve/litellm-db: created
lab-serve/litellm-keys: created
ai-team/gateway-ai-engineer: created
lab-serve/gateway-ocr: created
lab-serve/litellm-azure: created
112 objects under s3://lab-lake/renders/: 94,140,609 bytes sent, 0 already there; read back: 112 match the manifest's sha256, 0 differ
```

Check: `rerank` `Synced`, `Healthy` once the Secrets exist (the gateway Ready about 15 s later); its log applies 220
Prisma migrations to `litellm`; `kubectl exec -n lab-serve deploy/litellm -- id` prints `uid=65534(nobody)`;
`/health/readiness` returns `{'status': 'healthy', 'db': 'connected'}`.

**2d. The client's GPT account for the session (owner's go).** The account is private; each GPT session allowed the
office's address alone and restored it after (2g).

**2e. The callers and the fallback (F9, F10's first half).** [gateway.py](../../infra/scripts/gateway.py) registers the
two caller keys with their names, budgets and limits (a rerun changes nothing), then calls `rerank-gpt` and
`rerank-vlm` with each key, one name the `ocr` key may not call, and reads the spend log back:

```bash
python3 -I infra/scripts/gateway.py keys
python3 -I infra/scripts/gateway.py check | python3 tools/mask.py
for r in "get secret/litellm-azure -n lab-serve" "create pods -n ai-team" "create workflows.argoproj.io -n ai-team"; do
  echo "$r: $(.toolchain/bin/kubectl auth can-i ${=r} --as system:serviceaccount:ai-team:ai-engineer)"; done
```

Output (REAL, 20:11 and 20:23; trimmed):

```text
ai-engineer: registered now; names ['rerank', 'rerank-gpt', 'rerank-vlm', 'rerank-vlm-kv8']; budget 10.0 USD per 30d; 60 a minute
ocr: registered now; names ['rerank', 'rerank-gpt', 'rerank-vlm']; budget 2.0 USD per 30d; 30 a minute
ai-engineer  rerank-gpt      HTTP 200  answered by gpt-dev  fallbacks 0  tokens 13+4  cost 3.3e-06  1.7 s
ai-engineer  rerank-vlm      HTTP 200  answered by gpt-dev  fallbacks 1  tokens 13+4  cost 3.3e-06  1.7 s
ocr          rerank-gpt      HTTP 200  answered by gpt-dev  fallbacks 0  tokens 13+4  cost 3.3e-06  1.5 s
ocr          rerank-vlm      HTTP 200  answered by gpt-dev  fallbacks 1  tokens 13+4  cost 3.3e-06  1.3 s
ocr          rerank-vlm-kv8  HTTP 403  ... The requested model 'rerank-vlm-kv8' is not available for this API key
spend log: 4 of 4 calls
  key ai-engineer  name rerank-gpt  deployment gpt-dev  model azure/<client-gpt-deployment>  tokens 13+4  spend 3.3e-06
  key ocr  name rerank-gpt  deployment gpt-dev  model azure/<client-gpt-deployment>  tokens 13+4  spend 3.3e-06
get secret/litellm-azure -n lab-serve: no
create pods -n ai-team: no
create workflows.argoproj.io -n ai-team: yes
```

Check (F9): one base URL; each key answered, each record naming the key, the name, the deployment, the tokens and the
cost (the price map's $0.10 and $0.50 per million: 13 in and 4 out make $0.0000033); `ai-engineer` reads no Secret.
(F10, first half): with vLLM absent, `rerank-vlm` is answered by `gpt-dev` with `x-litellm-attempted-fallbacks: 1`.
If you see `rerank-gpt` HTTP 403 `Public access is disabled`: 2d is not done or not yet applied ([row](../known-failure-modes.md)).
If you see `spend log: 0 of 4`: the log keys a success by the provider's response id (`chatcmpl-...`), not the
gateway's call id; `gateway.py` matches both. A call that fell back is logged under the name that answered.

**2f. GPT's noise (F11, the AI engineer).** `gate-rerank` asks `rerank-gpt` the 130 questions twice in parallel,
two calls at a time each, through the gateway with the `ai-engineer` key, then scores both runs and writes the report
to MLflow ([client.py](../../pipelines/rerank/client.py), [gold_gate.py](../../pipelines/rerank/gold_gate.py)). A
3-question trial first:

```bash
export KUBECONFIG=$PWD/.scratch_kube/ai-engineer
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p limit=3 --wait
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -o name
```

Output of the full run (REAL, 20:46 to 20:55, `gate-rerank-687dt`; trimmed):

```text
ask: retries 0: {}; final statuses {200: 130}
ask: {"route": "rerank-gpt", "run": "1", "questions": 130, "http_200": 130, "parsed": 130, "top1": 0.5462, "sheets": 315, "input_tokens": 415133, "output_tokens": 37801, "cost": 0.0594, "deployments": ["gpt-dev"], "p50_s": 4.819}
ask: {"route": "rerank-gpt", "run": "2", "questions": 130, "http_200": 130, "parsed": 130, "top1": 0.5692, "sheets": 315, "input_tokens": 415133, "output_tokens": 38257, "cost": 0.0531, "deployments": ["gpt-dev"], "p50_s": 5.371}
score:  "prompt_sha256": "018ef808dfd06fbce22e493c8227cde8c35af705cb572122d809cd2d4d751719",
score: scores sha256 ac6cbb82ac658cb696fafd5ae24c69474e9f84d59b7ed6df3d0662f965547f76
score: m3 = 0.0764 (interval of run 2 minus run 1: [-0.0168, +0.0764], floor 0.02); top-1 0.5462 and 0.5692; the same first label in 115 of 130
score: MLflow run 922c7223d53147d5929c530610d30f03 in rerank-gate
```

Check (F11): 130 of 130 parsed in each run; the report's `prompt_sha256` equals `routes.yaml`'s; m3 written in the
[spec](../specs/serving.md#acceptance) before any VLM call. How to read it: GPT with the lab prompt picks the person's
crop in about 55% of the real choices and changes its first label on 15 of 130 between two runs of the same sheets;
the VLM may be worse than GPT by up to m3 and still pass. An earlier run (`-s2vl8`, the prompt without its final
newline) gave 0.5615 twice and m3 0.05: the margin itself moves by a few points from one pair of runs to the next.
If you see many `429 Too Many Requests` and `Connection reset by peer`: more calls at once than the key and the
deployment take; the client retries them, two calls a run ([row](../known-failure-modes.md)).
If you see `prompt_sha256` differ from `routes.yaml`'s: the served file lost a byte; `client.py` now stops on it
([row](../known-failure-modes.md)).

**2g. Restore the client's GPT account (before `lab-down`).** Its network access goes back to private, and the box's
calls are refused again; then stop the lab ([lab session, step 4](lab-session.md#4-stop-the-lab)).

### 3. vLLM and the gold-set gate

Why: the VLM on GPU 1 in two rows, each judged by the gold-set gate against GPT's recorded runs with the margin m3
measured in step 2, the report rebuilt from its answers, a worse prompt blocked by the same rule, and both servers at
once in decision 7's order ([spec, decisions 6, 7, 10, 11, 14](../specs/serving.md#decisions),
[the gold-set gate](../specs/serving.md#the-gold-set-gate)). Step 3a runs on the laptop with the VPN **off**; the rest
needs the lab up, the tunnel open, and from home the VPN **on**.

**3a. Read vLLM's image and copy the checkpoint (laptop, VPN off, once per version).** The image's digest and
user from Docker Hub's registry, the flags from vLLM's source at the tag's commit, Trivy; the checkpoint at its
pinned revision by [copy_vlm.py](../../pipelines/serving/copy_vlm.py), each weight shard checked against Hugging
Face's own sha256:

```bash
TOK=$(curl -s "https://auth.docker.io/token?service=registry.docker.io&scope=repository:vllm/vllm-openai:pull" | python3 -c "import json,sys; print(json.load(sys.stdin)['token'])")
curl -sI -H "Authorization: Bearer $TOK" -H 'Accept: application/vnd.docker.distribution.manifest.list.v2+json' \
  https://registry-1.docker.io/v2/vllm/vllm-openai/manifests/v0.33.0 | grep -i docker-content-digest
TRIVY_CACHE_DIR=$PWD/.scratch_trivy .toolchain/bin/trivy image --quiet --scanners vuln --timeout 60m --format json -o .scratch_trivy/vllm.json \
  docker.io/vllm/vllm-openai@sha256:91ee972ab751fb7180bc71c175865e36b091686600dca783d52b2511399810b3
python3 -I pipelines/serving/copy_vlm.py download data/vlm
```

Output (REAL, 2026-11-24 21:38 to 21:52, home; trimmed):

```text
docker-content-digest: sha256:d825baf9ce4b1b6bfc5ecc7b79880c7e6748c65a72d697ce3d47607aafa84c6e
amd64 sha256:91ee972ab751...: 40 layers, 9,738,495,250 bytes; created 2026-11-01; user None; CUDA_VERSION=13.0.2; TORCH_CUDA_ARCH_LIST=7.5 8.0 8.6 8.9 9.0 10.0 12.0
Trivy: ubuntu 24.04 os-pkgs 4,652 (CRITICAL 49, HIGH 806); Python 13 (HIGH 6); every CRITICAL in linux-libc-dev 6.8.0-147
model-00001-of-00002.safetensors  5,366,863,440  39c3e38447b0fe8b  = HF
model-00002-of-00002.safetensors  654,372,016  ece22ccb44f97514  = HF
12 files, 6,036,504,050 bytes at fefbb44cbcce8d1bb7e20b920b94f77432b3446d; SHA256SUMS sha256 a7ab26b5205b11ba77b0e2dd5439e729c6ab3935ee48e8252a921a1cdc1d61d8
```

Check: the index digest is the one pinned in [values.yaml](../../pipelines/serving/values.yaml); both shards `= HF`.
How to read Trivy: all 49 critical findings are in `linux-libc-dev`, the kernel's header files, which a container
never runs (it runs on the box's kernel); the highs in Python (`dnspython`, `msgpack`, `setuptools`, `urllib3`) are
written down, and vLLM takes calls only from the gateway and reaches only DNS and the bucket
([spec, decision 16](../specs/serving.md#decisions)). The image sets no user: the pod runs it as uid 1000.

**3b. Install: push, the image pulled ahead, the checkpoint into the bucket (one large write at a time).** Argo CD
installs vLLM's two Deployments, their Service and NetworkPolicy from the [serving chart](../../pipelines/serving/)
(both at 0 replicas). The image is pulled ahead, **alone**, and k3s's restarts are counted around it: `/mnt/data` is a
spinning disk that also holds k3s's database, and unpacking about 20 GB there stalled it until k3s exited
([row](../known-failure-modes.md)). Then the checkpoint, alone:

```bash
export KUBECONFIG=$PWD/.scratch_kube/config
.toolchain/bin/kubectl get applications -n argocd serving rerank
ssh -F .scratch_ssh/config $BOX 'r0=$(systemctl show k3s -p NRestarts --value)
  sudo -n /usr/local/bin/k3s crictl pull docker.io/vllm/vllm-openai:v0.33.0@sha256:d825baf9ce4b1b6bfc5ecc7b79880c7e6748c65a72d697ce3d47607aafa84c6e | tail -1
  echo "k3s restarts during the pull: $(( $(systemctl show k3s -p NRestarts --value) - r0 ))"' 2>&1 | python3 tools/mask.py
python3 -I pipelines/serving/copy_vlm.py upload data/vlm
```

Output (REAL, 2026-11-24, home with the VPN on; the pull's third try, 22:32 to 22:38; the copy, 22:38 to 23:20, about 2.4 MB/s through the VPN's relay):

```text
serving   Synced   Healthy
rerank    Synced   Healthy
Image is up to date for sha256:ce429874fcb2f22e87abec76226e454b90390720c14fc3e5238d0ec564008a27
k3s restarts during the pull: 0
serving/vlm/qwen3-vl-4b-instruct-fp8/fefbb44cbcce8d1bb7e20b920b94f77432b3446d/model-00001-of-00002.safetensors  5,366,863,440  sent
serving/vlm/qwen3-vl-4b-instruct-fp8/fefbb44cbcce8d1bb7e20b920b94f77432b3446d/model-00002-of-00002.safetensors  654,372,016  sent
14 objects under s3://lab-lake/serving/vlm/qwen3-vl-4b-instruct-fp8/fefbb44cbcce8d1bb7e20b920b94f77432b3446d/: 6,036,479,326 bytes sent, 4 already there; sizes read back: 14 equal, 0 differ []
```

Check: no restart of k3s during the pull; every object's size read back equal (the content is checked by sha256 in
vLLM's pod at every start, so the 6 GB are not read back over the VPN).
If you see the pull end `rpc error: code = Unavailable desc = error reading from server: EOF`: k3s exited under the
disk's load (`systemctl show k3s -p NRestarts` grew); systemd restarts it in about 12 s; pull again, alone: what was
downloaded and unpacked is kept (2026-11-24: the third try finished; [row](../known-failure-modes.md)).
If you see `serving` stay `OutOfSync` on the commit before a fix: its retrying sync is pinned to that commit; end it
([row](../known-failure-modes.md)).

**The image pulled again, and pinned (decision 19).** `/mnt/data` sits at 85 to 88% used, where the kubelet deletes
unused images, so a server's image can be gone when it is next started; `lab-up` pins every image of `lab-serve`'s
Deployments it finds, and `serve.py up` refuses one it does not. A missing image is pulled alone, with the box's memory
watched, by [pull-alone.sh](../../infra/scripts/pull-alone.sh): the pull in the background, memory pressure,
`MemAvailable` and k3s's memory every 5 s, the pull killed above the stop, then the image pinned. Run it when the box
has room (the pull costs k3s's service up to 9.2 GB of RAM), the lab up:

```bash
ssh -F .scratch_ssh/config $BOX 'bash -s docker.io/vllm/vllm-openai:v0.33.0@sha256:d825baf9ce4b1b6bfc5ecc7b79880c7e6748c65a72d697ce3d47607aafa84c6e 10' \
  < infra/scripts/pull-alone.sh | python3 tools/mask.py
```

Output (REAL, 2026-11-26 16:03 to 16:12, office, the slim lab up; trimmed):

```text
16:03:16 start: avail 13288 MiB, k3s 2197 MiB, swap used 20135 MiB
16:10:16 pressure10 0.00 avail 15909 k3s 8941
16:10:26 pressure10 9.07 avail 15305 k3s 7899
16:12:06 pull exit 0: Image is up to date for sha256:ce429874fcb2f22e87abec76226e454b90390720c14fc3e5238d0ec564008a27; max pressure10 9.07, min avail 12232 MiB, k3s max 9232 MiB (memory.peak since its start 9319 MiB); k3s restarts during the pull: 0
pinned: "pinned":true
```

Check: exit 0, `"pinned":true`, no restart of k3s. The pressure's 9.07 came five seconds after the AI team started a
training's data workers on the box (16:10:21), with 15.3 GB still available; the pull alone held it at 0 to 1.75.
If you see `STOP: pressure ... the pull killed`: the box is busy; what was downloaded is kept, pull again later.

**3c. Start a vLLM row (the platform engineer, F8).** [serve.py](../../infra/scripts/serve.py) checks the box's
memory and the queue, scales the row's Deployment to one, and waits: the card check, the checkpoint fetched from the
bucket at most 60 MB/s and checked against `SHA256SUMS`, then vLLM loads and compiles. One row at a time (`vllm`:
FP16 cache; `vllm-kv8`: FP8 e4m3 cache), always on the lab's card while the placeholder holds the reserved one
(`gpu_reserve_minor` in [vars.yml](../../infra/ansible/vars.yml): GPU 1 was the lab's card on the day below, GPU 0 since
2026-11-25). The init check's floor is the row's measured process plus 400 MiB: 8,734 for `vllm`, 9,228 for `vllm-kv8`:

```bash
export KUBECONFIG=$PWD/.scratch_kube/config
python3 -I infra/scripts/serve.py up vllm
P=$(.toolchain/bin/kubectl get pods -n lab-serve -l lab/row=vllm --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}')
.toolchain/bin/kubectl logs -n lab-serve $P -c vllm | grep -E 'Model loading took|Available KV cache|GPU KV cache size|attention backend'
.toolchain/bin/kubectl exec -n lab-serve $P -c vllm -- sh -c 'id -u; nvidia-smi --query-compute-apps=used_memory --format=csv,noheader'
```

Output (REAL, 2026-11-24 23:42 to 23:50, home with the VPN on; trimmed):

```text
node memory available 21057 MiB; vllm needs 10240 MiB (the limits plus 2048)
queue lab-gpu: 1 GPU free of 2; placeholder: Running reserve
vllm-74b5d75967-bwrvv Ready in 472 s
card: NVIDIA GeForce RTX 3060, GPU-<uuid>, 268 MiB, 12288 MiB; device nvidia1 ; free 11650 MiB, floor 9000 MiB
14 files, 6,036,507,539 bytes from s3://lab-lake/serving/vlm/qwen3-vl-4b-instruct-fp8/fefbb44cbcce8d1bb7e20b920b94f77432b3446d/ in 114 s (at most 60 MB/s)
sha256: 12 files equal SHA256SUMS (a7ab26b5205b11ba)
Using FLASH_ATTN attention backend out of potential backends: ['FLASH_ATTN', 'FLASHINFER', 'TRITON_ATTN', 'FLEX_ATTENTION'].
Model loading took 5.85 GiB memory and 133.115731 seconds
Available KV cache memory: 2.02 GiB
GPU KV cache size: 14,688 tokens, Maximum concurrency for 8,192 tokens per request: 1.79x
1000
8334 MiB
```

`serve.py` first checks that the row's image is in k3s's store, then the box's `MemAvailable` (read through the
placeholder's `/proc/meminfo`) against each server's measured peak, or its limit until measured, plus 2,048 MiB
([spec, decision 19](../specs/serving.md#decisions)). The refusal of a missing image, before anything is scaled (REAL,
2026-11-26 15:59):

```text
not starting: vllm's image is not in k3s's store: docker.io/vllm/vllm-openai:v0.33.0@sha256:d825baf9ce4b1b6bfc5ecc7b79880c7e6748c65a72d697ce3d47607aafa84c6e; the kubelet's clean-up may have deleted it. Pull it alone first, the memory pressure watched (runbook serving, 3b)
```

The `vllm-kv8` row (REAL, 2026-11-25 00:32 to 00:40): `Ready in 465 s`; `Using FLASHINFER attention backend out of
potential backends: ['FLASHINFER', 'TRITON_ATTN']`; `Using KV cache scaling factor 1.0 for fp8_e4m3`;
`GPU KV cache size: 29,952 tokens, Maximum concurrency for 8,192 tokens per request: 3.66x`; 8,828 MiB.

Check (F8): the card is the lab's (`nvidia1` that day; `nvidia0` since the flip); uid 1000; the weights 5.85 GiB; the KV cache's tokens beside the
[spec's arithmetic](../specs/serving.md#box-budget): FP16 14,688 to 15,552 (activations 0.17 to 0.23 GiB, not the
1.0 to 1.5 assumed), FP8 twice that. `serve.py down vllm` before `up vllm-kv8`.
If you see the pod in `Pulling image` (`kubectl get events -n lab-serve`) and the box's memory pressure rising: the
kubelet deleted the unused image (`/mnt/data` above 85% used) and the start is pulling 9.74 GB, 6.6 to 9.2 GB of RAM in
k3s's service; scale the row to 0 at once and pull the image alone as in 3b when the RAM allows (2026-11-26, the AI
team's processes went to swap; [row](../known-failure-modes.md), [spec, decision 19](../specs/serving.md#decisions)).
Since 2026-11-26 `serve.py` refuses such a start and `lab-up` pins the image once present.
If you see the kv8 row in `CrashLoopBackOff` with `ValueError: fp8_e5m2 kv-cache is not supported with fp8
checkpoints`: the row must use `fp8` (e4m3) with this checkpoint ([spec, decision 6](../specs/serving.md#decisions)).
If you see the pod `Failed` with `UnexpectedAdmissionError: ... no healthy devices present` or `ContainerStatusUnknown`:
k3s exited during the start (`systemctl show k3s -p NRestarts` grew) and the returning kubelet rejected the GPU pod;
the Deployment makes a new one; see [the rows](../known-failure-modes.md); the cause was fixed on 2026-11-25 by k3s's database on the NVMe.

**3d. Open the client's Foundry account for the VLM rows (owner's choice).** 8 of the 130 questions do not fit the VLM and
go to GPT, so the account is opened as in [2d](#2-the-renders-the-gateway-gpts-noise) for all the GPT-bound runs at
once, then closed as in 2g (REAL, 2026-11-24 23:51 to 2026-11-25 00:46). With it open and vLLM up, both keys reach
both models on one URL (F15, REAL, 23:52):

```text
ai-engineer  rerank-gpt      HTTP 200  answered by gpt-dev  fallbacks 0  tokens 13+4  cost 3.3e-06  7.1 s
ai-engineer  rerank-vlm      HTTP 200  answered by qwen3-vl-4b-fp8  fallbacks 0  tokens 15+2  cost None  0.2 s
ocr          rerank-gpt      HTTP 200  answered by gpt-dev  fallbacks 0  tokens 13+4  cost 3.3e-06  1.4 s
ocr          rerank-vlm      HTTP 200  answered by qwen3-vl-4b-fp8  fallbacks 0  tokens 15+2  cost None  0.2 s
```

**3e. The gate: a candidate route against the champion (the AI engineer, F12, F10).** `mode=gate` asks the
candidate route the 130 questions once and judges it against the champion's recorded noise report (its two runs and
m3; [gold_gate.py](../../pipelines/rerank/gold_gate.py)):

```bash
export KUBECONFIG=$PWD/.scratch_kube/ai-engineer
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p mode=gate -p route=rerank-vlm -o name
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p mode=gate -p route=rerank-vlm-kv8 -o name
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p mode=gate -p route=rerank-gpt -p prompt=rerank-v2-worse.txt -o name
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p mode=gate -p route=rerank-gpt -p prompt=rerank-v3-worse.txt -o name
```

Output (REAL, 2026-11-24 23:53 to 2026-11-25 00:46; the score lines):

```text
FAILED: rerank-vlm with rerank-v1.txt top-1 0.5308 against the champion's 0.5577 (rerank-gpt, runs [0.5462, 0.5692]); interval of candidate minus champion [-0.1827, +0.1384], m3 0.0764; fit share 0.9385 (122 by the candidate, 8 by a fallback)
MLflow run 75802ce609b149ceb41dd4744ef1573f in rerank-gate
FAILED: rerank-vlm-kv8 with rerank-v1.txt top-1 0.5231 against the champion's 0.5577 (rerank-gpt, runs [0.5462, 0.5692]); interval of candidate minus champion [-0.1535, +0.0982], m3 0.0764; fit share 0.9385 (122 by the candidate, 8 by a fallback)
MLflow run 88f2f364dd514b3f88e5158b0dba3dde in rerank-gate
PASSED: rerank-gpt with rerank-v2-worse.txt top-1 0.5769 against the champion's 0.5577 (rerank-gpt, runs [0.5462, 0.5692]); interval of candidate minus champion [-0.0233, +0.0680], m3 0.0764
MLflow run c0b24e84916842469b76f1b173331608 in rerank-gate
FAILED: rerank-gpt with rerank-v3-worse.txt top-1 0.3846 against the champion's 0.5577 (rerank-gpt, runs [0.5462, 0.5692]); interval of candidate minus champion [-0.3192, -0.0591], m3 0.0764; fit share 1.0 (130 by the candidate, 0 by a fallback)
MLflow run 0a6c71fc88a04928b4b7508e82976ec4 in rerank-gate
```

(The v3 line is REAL from 2026-11-25 06:46, with the client's account opened at 06:33 and closed at 06:46.)

Check (F12): every verdict by decision 10; the fit share 0.9385; each report's answers in MLflow. (F10): the 8
questions of 9 and 14 sheets answered by `gpt-dev` with `attempted_fallbacks` 1 in the answers file, and
vLLM's log holds only HTTP 200: the gateway's pre-call check sent them to GPT before vLLM saw them.
How to read it: the VLM is 2 to 3.5 points below GPT on average, but the two models pick differently on enough
questions that the interval's lower end is about −0.15 to −0.18, far below −m3 = −0.076: **"not yet"**. The worse
prompt v2 (no element name) is not worse for GPT, because the element's code carries the meaning, and the gate let it
pass; v3 (neither code nor name) falls to 0.385, near a random pick's 0.364, and is blocked.
If you see `fit share 0.0` for a GPT candidate: a scorer before `3066ad8` counted "the candidate's own" by deployment
name; it now reads the gateway's fallback header.

**3f. Rebuild a report; promote only on a pass (F13, F14).** `mode=rebuild` scores a report again from its stored
raw replies and the gold questions, no model call; [promote_route.py](../../pipelines/rerank/promote_route.py) reads a
report's tags through MLflow (port-forward on local port **5000**: MLflow's Host guard allows only `localhost:5000`):

```bash
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p mode=rebuild -p report=75802ce609b149ceb41dd4744ef1573f --wait
KUBECONFIG=$PWD/.scratch_kube/config .toolchain/bin/kubectl port-forward -n mlflow svc/mlflow 5000:5000 &
python3 -I pipelines/rerank/promote_route.py 75802ce609b149ceb41dd4744ef1573f
```

Output (REAL, 2026-11-25 00:56 to 00:57; trimmed):

```text
rebuilt gate report 75802ce609b149ceb41dd4744ef1573f from its 3 answers files and the gold questions: scores sha256 980ddae06d04e429ce090eb28fd4807052eaf453673c3a3b704265c90acf863c; the report's 980ddae06d04e429ce090eb28fd4807052eaf453673c3a3b704265c90acf863c: EQUAL (scored at 280e0a0, rebuilt at 0c4fb59)
rebuilt gate report dc7001583bdf485b9d53c6d4fa41f332 ... EQUAL (scored at 280e0a0, rebuilt at 0c4fb59)
REFUSED: report 75802ce609b149ceb41dd4744ef1573f (rerank-vlm with rerank-v1.txt): the report did not pass: top-1 0.5308 against 0.5577, m3 0.0764, verdict failed
routes.yaml unchanged: rerank is rerank-gpt with prompts/rerank-v1.txt
REFUSED: report 0a6c71fc88a04928b4b7508e82976ec4 (rerank-gpt with rerank-v3-worse.txt): the report did not pass: top-1 0.3846 against 0.5577, m3 0.0764, verdict failed
```

Check (F13): EQUAL; the fresh run `dc700158...` (top-1 0.5385) is a new report, the same first label on 121 of the
VLM's 122 answers, within m3 of the first. (F14): a failing report refused, `routes.yaml` unchanged. A passing report
(the worse prompt, `c0b24e84...`) is promoted into `routes.yaml`, uncommitted: revert with `git checkout
pipelines/rerank/routes.yaml` unless a person means it.
Step 2's noise report also rebuilds EQUAL (`ac6cbb82...`, REAL, 22:10).

**3g. Close the account; stop the lab.** As in [2g](#2-the-renders-the-gateway-gpts-noise) (REAL, 00:46: `Disabled`,
`Allow`, 0 rules, the private endpoint `Approved`; `rerank-gpt` HTTP 403 for both keys), then `lab-down`.

**3h. Both servers at once (F7's second half): not run** (the lab closed on 2026-11-28). `serve.py up both vllm` starts the vLLM row on the lab's
card, releases the placeholder, then starts Triton, which can only land on the reserved card; `serve.py down both` stops
Triton, puts the placeholder back on the reserved card, then stops vLLM. On 2026-11-25 00:51 k3s exited during the vLLM step, and `up both` stopped
there with the placeholder still on GPU 0; the cause, k3s's database on the spinning disk, was fixed on 2026-11-25 by
moving it to the NVMe ([teardown inventory](../specs/gpu-box-platform.md#what-the-lab-adds-to-the-box)).


### 4. Day 2: the lineage walk, lab-down and lab-up, the teardown preview

Why: the platform's promises after it is built: every answer leads back to its record (F14), a stop and start
loses nothing (F17), and teardown still covers everything the box holds (F18)
([spec, acceptance](../specs/serving.md#acceptance)). The lab up, the tunnel open.

**4a. The lineage walk (F14).** [lineage-walk.py](../../infra/tests/lineage-walk.py) sends one page to Triton and
reads one answer of a gate report, then follows each back (Triton up alone, `serve.py up triton`):

```bash
KUBECONFIG=$PWD/.scratch_kube/config UV_CACHE_DIR=$PWD/.scratch_uv ~/.local/bin/uv run -q --no-project \
  --with numpy==2.3.5 --with pillow==12.0.0 python -I infra/tests/lineage-walk.py <page.jpg> 0a6c71fc88a04928b4b7508e82976ec4 | python3 tools/mask.py
```

Output (REAL, 2026-11-25 06:50; the dotted TensorRT version masked as `<ip>`; trimmed):

```text
1. Triton answered <page>.jpg: model detector_trt_fp16 version 1, output output0 [1, 5, 8400], 35 candidate boxes at confidence 0.65 before NMS
2. its config.pbtxt: commit 532976043deadc4b, ..., mlflow_version 1, precision fp16, tensorrt_version <ip>, weights_sha256 8aa69a75a344b25f
3. registry region-detector version 1 (@champion is 1): weights the production weights, sha256 8aa69a75a344b25f EQUAL to the served one; dataset unknown
4. its gate run 4570986b (v1-vs-v1): result passed, dataset 2026-09-24-4a208a33d4ca, test split sha256 dad44960e5cc6074, margin 0.02, champion version 1
5. its serving build run 44cf8202: calibration_in_test 0, calibration_sha256 a4577b7db4c5f2d5, git_commit 532976043deadc4b, sha256.detector_trt_fp16 436a43fa07eee261, ...
6. answer to question q000 in report 0a6c71fc: route rerank-gpt, first C02 (correct False), deployment gpt-dev, response id chatcmpl-EnuKs8cVbe1uVyw..., prompt rerank-v3-worse.txt sha256 ff5b6c76ce9e0cd1 EQUAL to Git's
7. the gateway's spend log row found: key ai-engineer, name rerank-gpt, deployment gpt-dev, tokens 5132+835, spend 0.0009307
8. report 0a6c71fc: kind gate, verdict failed, gold snapshot 4822107291937725850, questions sha256 1722eee31577d71b, scores sha256 846f462324bb7f7a, champion report 922c7223
lineage walk: complete
```

Check: `complete`; both `EQUAL`. `dataset unknown` is version 1's own record: the production weights were trained by
the AI team (question 10).
If you see `Unable to listen on port 5000`: another MLflow port-forward is open; stop it by its process id.

**4b. Lab-down and lab-up keep the gateway's state (F17).** `gateway.py keys` before `lab-down` and after `lab-up`
([lab session](lab-session.md)):

```text
ai-engineer: registered; names ['rerank', 'rerank-gpt', 'rerank-vlm', 'rerank-vlm-kv8']; budget 10.0 per 30d; 60 a minute; spend 0.4514630399999998
ocr: registered; names ['rerank', 'rerank-gpt', 'rerank-vlm']; budget 2.0 per 30d; 30 a minute; spend 0.0008014000000000001
```

(REAL, 2026-11-25 06:50 and again at 07:00, the same lines.) Check: the same names, budgets, limits and spend;
`serve.py status` shows Triton, `vllm` and `vllm-kv8` at 0; `lab-down` printed `lab mounts: 0` (k3s's database
unmounted too).

**4c. The teardown preview and the footprint (F18), the lab down:**

```bash
.venv/bin/ansible-playbook infra/ansible/teardown.yml --check --diff | python3 tools/mask.py
.venv/bin/ansible-playbook infra/ansible/footprint.yml -e "since='2026-10-30 14:54'" -e label=after-lab-down | python3 tools/mask.py
```

Output (REAL, 2026-11-25 06:52 to 06:53; trimmed to the new rows):

```text
TASK [Step 5, the lab's systemd files and the kubelet's folder on /mnt/data] ***
changed: [box] => (item=/etc/systemd/system/mnt-data-k3s-server-db.mount)
changed: [box] => (item=/var/lib/lab-k3s-db)
box : ok=35   changed=10   unreachable=0    failed=0    skipped=14
```

Check: every row of the [inventory](../specs/gpu-box-platform.md#teardown) has its task; in the footprint, the lab's
paths outside the data dir are the inventory's (`/var/lib/lab-k3s-db` and its three files the new ones); the rest
of the scan is the AI team's own work, and the saved scan stays in `.scratch_box/checks/`, never in Git.

**4d. One document (F19): its inputs, and the detector half.** On the laptop, with the VPN **off** (the client's Blob),
[prepare_document.py](../../pipelines/rerank/prepare_document.py) builds run `01a15494`'s questions and pages from the
copy and fetches its renders; with the lab up and the VPN on, `upload` puts them in the bucket:

```bash
AZURE_CONFIG_DIR=$PWD/.scratch_az python3 -I pipelines/rerank/prepare_document.py download data/snapshots/2026-11-01-ffcc03c52aea 01a15494 data/doc
KUBECONFIG=$PWD/.scratch_kube/config python3 -I pipelines/rerank/prepare_document.py upload data/doc
```

Output (REAL, 2026-11-25 07:17 and 07:20):

```text
run 01a15494 (dev): 10 pages, 8 recorded YOLO boxes on pages [1, 2]; 13 reranked elements, candidates [2, 2, 2, 2, 2, 2, 2, 2, 2, 3, 4, 4, 5]; renders to fetch 15
{'downloaded': 15}; renders 15, 5,612,208 bytes; questions sha256 98a983f3d91ea6d9, pages sha256 77eb1dcfbe404bf3
18 objects under s3://lab-lake/: 5,635,530 bytes sent, 0 already there; read back: 18 match the manifest's sha256, 0 differ
```

The detector half, `document-detect`, as the AI engineer (the run below had Triton alone on GPU 1, a test of the
code; F19 runs it with both servers up, Triton on GPU 0):

```bash
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/document-detect -o name
```

Output (REAL, 2026-11-25 07:21 to 07:23, `document-detect-4994t`; trimmed):

```text
page  1: detector_trt_fp16 v1; found 3, recorded 4, matched at IoU 0.5 3 (mean IoU 0.988); 14061 ms
page  2: detector_trt_fp16 v1; found 3, recorded 4, matched at IoU 0.5 3 (mean IoU 0.989); 47 ms
page  3: detector_trt_fp16 v1; found 2, recorded 0, matched at IoU 0.5 0; 93 ms
...
{"run": "01a1549470487abdbd2cfda358e74fc7", "variant": "detector_trt_fp16", "champion_version": "1", "versions": ["1"], "version_ok": true, "pages": 10, "recorded": 8, "matched": 6, ...}
MLflow run fc1b3e97c7594fc3aa9ba62cfcb10239 in region-detector-serving
```

Check: every page `v1` (`@champion`); on pages 1 and 2, where the service ran YOLO, the boxes found match the
recorded ones at an IoU near 0.99. Two recorded boxes are not found at confidence 0.65 on the 300 DPI render; the
service ran YOLO on its 150 DPI render, which the copy does not keep. The first page's 14 s is the client's first
call (Ultralytics loading its Triton backend).
If you see the download hang with the VPN on: the client's Blob over WSL ([row](../known-failure-modes.md)); turn it off.

The rerank half: `gate-rerank` in `document` mode with vLLM up (no GPT call: every element fits):

```bash
.toolchain/bin/argo submit -n ai-team --from workflowtemplate/gate-rerank -p mode=document -p route=rerank-vlm -p manifest=renders/doc-01a15494/manifest.json -o name
```

**4e. Both servers at once (F7's second half) and F19 on them: not run** (the lab closed on 2026-11-28; the steps stay as
the procedure for a restart). Both need vLLM, whose start needs
8,734 MiB free on the lab's card (GPU 0 since the flip of 2026-11-25; Triton on GPU 1, [spec, decision 7](../specs/serving.md#decisions)),
and the box's RAM for the slim lab (5,751 MiB at rest, [lab session, step 2](lab-session.md#2-start-the-lab)) plus
vLLM by its limit until measured (8,192 plus 2,048), for the 8 to 10 minutes of its start
([spec, decision 19](../specs/serving.md#decisions), F20). Decision 19 is built and passed and vLLM's image is pinned (3b).

Read the box first, the lab down, and start only when all of it holds: both cards' free VRAM, `MemAvailable`, the memory
pressure, `/mnt/data`'s free space (vLLM's first start writes 6 GB into its claim; `lab-up` stops below 50 GB), the
box's DNS (`resolvectl query github.com`: Argo Workflows pulls `Always`), and **no other large job starting** (the top
processes by RSS), since other work on the box took 7 to 13 GB within minutes:

```bash
ssh -F .scratch_ssh/config $BOX 'nvidia-smi --query-gpu=index,memory.free --format=csv,noheader; grep MemAvailable /proc/meminfo
  head -1 /proc/pressure/memory; df -h /mnt/data | tail -1; resolvectl query github.com | head -1
  ps -eo pid,lstart,rss,comm --sort=-rss | head -6' 2>&1 | python3 tools/mask.py
```

Then, the slim lab up: vLLM alone first, its pod's cgroup sampled every 5 s through its start by
[measure-pod.sh](../../infra/scripts/measure-pod.sh) (it scales vLLM to 0 above 10% pressure), the pod's uid read once
`serve.py up vllm` has scaled it:

```bash
python3 -u -I infra/scripts/serve.py up vllm &
UID_=$(.toolchain/bin/kubectl get pods -n lab-serve -l app=vllm,lab/row=vllm -o jsonpath='{.items[0].metadata.uid}')
ssh -F .scratch_ssh/config $BOX "bash -s $UID_ vllm 2400" < infra/scripts/measure-pod.sh | python3 -u tools/mask.py
```

Its peak working set goes into `serve.py`'s `peak_mib` and the profile's floor (spec first). Then `serve.py up both vllm`,
a GPU pod queued meanwhile ([queue-probe.yaml](../../infra/tests/queue-probe.yaml)) waits, `document-detect` and the
`document` mode (4d), the reserved card's VRAM read before, during and after, then `serve.py down both`.

Not run: from 2026-11-24 to 2026-11-28 every start met other work on the box holding a card or the RAM, and the floors
refused it; the one start that reached vLLM's checkpoint copy (2026-11-27, 17.5 GB available) was scaled back to 0 when
available memory fell by several GB within minutes (its cgroup's peak 712 MiB, mostly page cache), and the lab stopped.
If you see `MemAvailable` fall by several GB within minutes while vLLM starts: other work on the box
began; `serve.py down vllm` before it loads (a partial copy in the claim has no `.lab-verified` marker, so the next
start deletes it and copies again).

## Verify end to end

F0's three answers, step 1's F1 (Triton's part), F2 to F6 and F7's step-1 half, and step 2's F1 (the gateway's
part), F9, F10's fallback half and F11, and step 3's F8, F10, F12, F13 and F15, and step 4's F14, F17 and F18 are written in the
[spec](../specs/serving.md#acceptance). Not run, since the lab closed on 2026-11-28: F7's both-servers half (3h), F16's
vLLM host RAM, F19 on both servers and F20's full `lab-up` (4e).

## Roll back

| Step | Undo |
|---|---|
| 0 (c) | `kubectl delete pod triton-probe`; the image stays in k3s's store until teardown step 3 |
| 0 (a), (b) | Nothing written outside the laptop's gitignored scratch folder |
| 3 | `serve.py down both`; the client's Foundry account closed again (2g) if a session stopped between 3d and 3g; an uncommitted `routes.yaml` reverted (`git checkout`); vLLM's Deployments, Service and NetworkPolicy removed by reverting [vllm.yaml](../../pipelines/serving/templates/vllm.yaml); `serving/vlm/` deleted with the platform identity; `data/vlm` on the laptop deleted; the image in k3s's store and the rest gone with the data dir at teardown; the Debezium operator's 512Mi is a fix, not part of 3a's footprint |
| 2 | The client's Foundry account closed again (2g) if a session stopped between 2d and 2g; the caller keys deleted by `/key/delete` with the master key, the gateway's Secrets and the `litellm` role and database removed by reverting [postgres.yaml](../../infra/argocd/lab-data/postgres.yaml) and deleting the Secrets; the Application `rerank` removed from [apps](../../infra/argocd/apps/rerank.yaml); `renders/` deleted with the platform identity; `data/renders` on the laptop deleted; all of it on the box gone with the data dir at teardown |
| 1 | `serve.py down triton`; the variants stay in `s3://lab-lake/serving/models/` (delete the prefix with the platform identity to rebuild from nothing); the queue's quotas back to 1 GPU, 4 CPUs, 8 GiB and the placeholder without its queue label by reverting [queue.yaml](../../infra/argocd/lab-ml/queue.yaml) and [lab-up.yml](../../infra/ansible/lab-up.yml), then `lab-up`; the S3 identities `serving` and `triton` removed from `seaweedfs-s3-config` with their Secrets; all of it gone with the data dir at teardown |
