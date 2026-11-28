# Phase 3a: model serving

The story of phase 3a in one read: built from 2026-11-24 to 2026-11-27, and closed with the lab on 2026-11-28, when
four checks had still found no window on the shared machine. It covers what the phase delivered, what ran, the
decisions, what went wrong and what it taught. It points to where each fact lives: the [spec](../specs/serving.md)
(why) and the [runbook](../runbooks/serving.md) (how, with every output). The phase before it:
[2b, the training platform](phase-2b-training-platform.md).

## 1. The phase in one picture

**Nothing is served before it is measured against today's system, and nothing changes a name in the gateway without a
gate report that passed. Built that way, the detector on the GPU answered a page in 16.0 ms against 28.8 ms on the CPU,
within its loss limits; the 4B vision-language model lost to GPT on the gold set ("not yet"); and the shared machine's
RAM, not its GPUs, stopped the last checks.**

```mermaid
flowchart LR
  ch["@champion<br/>MLflow version 1"] --> bld["build-detector-engines<br/>ONNX on CPU, plans by trtexec"]
  bld --> tri["Triton 26.10<br/>4 variants, T5 met"]
  cl(["lab client<br/>Argo workflow"]) --> tri
  cl --> gw["LiteLLM gateway<br/>a key per caller"]
  gw --> vl["vLLM, Qwen3-VL-4B FP8<br/>0.70 of one card"]
  gw -->|"fallback, too long"| az["GPT<br/>(the client's, Microsoft Foundry)"]
  gate{"gold-set gate<br/>130 real choices"} -.->|"routes.yaml,<br/>only after a pass"| gw
  ram["the machine's RAM<br/>shared with other work"] -.->|"blocked F7, F19, F20"| vl
```

Words in the picture: Triton is NVIDIA's inference server, here serving the detector in four precisions; vLLM serves
the vision-language model (VLM) within a fixed share of one card; LiteLLM is the gateway, one OpenAI-compatible
endpoint with a key per caller, a budget and a fallback; the gold set is 130 real choices people made in the client's
system, against which a route is scored; `routes.yaml` names which route the gateway's model name points at, changed
only by a passing report.

## 2. What it delivered

Acceptance: **17 of 21 checks met, 4 in part** ([the table](../specs/serving.md#acceptance)); none failed. The four in
part each left one piece unrun before the lab closed: F7's second half and F19 needed both servers up, F16's missing
part vLLM alone (its host RAM peak), F20's last clause a full `lab-up`; each needed RAM to spare beside the other work
on the machine.

| # | State | Proof |
|---|---|---|
| F0 probes | Met 2026-11-24: 110 of 110 renders survive, 130 real choices from 12 results; the owner's Azure role can read the GPT key (the machine holds no Azure identity); Triton 26.10 starts on driver 610.43.02 | [runbook, step 0](../runbooks/serving.md#0-the-probes-f0) |
| F1 install | Met 2026-11-24: Triton, the gateway and vLLM by digest; the gateway's keyless signature verified, Trivy 0 findings; vLLM's 49 critical findings all in kernel headers | [runbook, step 2](../runbooks/serving.md#2-the-renders-the-gateway-gpts-noise), [step 3](../runbooks/serving.md#3-vllm-and-the-gold-set-gate) |
| F2 to F6, T5 | Met 2026-11-24 | [runbook, step 1](../runbooks/serving.md#1-the-detector-on-triton-t5) |
| F7 placement | **In part.** Step 1's half met 2026-11-24 (a training waited `SchedulingGated`, the init check exited 75). The both-servers half not run (section 6) | [spec, F7](../specs/serving.md#acceptance) |
| F8 vLLM's budget | Met 2026-11-24 and 25 | [runbook, step 3](../runbooks/serving.md#3-vllm-and-the-gold-set-gate) |
| F9, F10 gateway, fallback, fit | Met 2026-11-24 | [runbook, step 2](../runbooks/serving.md#2-the-renders-the-gateway-gpts-noise) |
| F11 GPT's noise | Met 2026-11-24: m3 = 0.0764 | [runbook, step 2](../runbooks/serving.md#2-the-renders-the-gateway-gpts-noise) |
| F12, T3 | Met as a check 2026-11-25, **T3 "not yet"** | [runbook, step 3](../runbooks/serving.md#3-vllm-and-the-gold-set-gate) |
| F13, T4 | Met 2026-11-25: every report rebuilt EQUAL | [runbook, step 3](../runbooks/serving.md#3-vllm-and-the-gold-set-gate) |
| F14, T7 | **Not met as written, then met** 2026-11-25 with the v3 prompt; the lineage walk passed | [runbook, step 4](../runbooks/serving.md#4-day-2-the-lineage-walk-lab-down-and-lab-up-the-teardown-preview) |
| F15, T8 | Met 2026-11-24 | [runbook, step 2](../runbooks/serving.md#2-the-renders-the-gateway-gpts-noise) |
| F16 memory | **In part.** Triton's VRAM and host RAM, vLLM's VRAM and the gateway measured; vLLM's host RAM not measured, so `lab-up`'s serving floor stayed 12 GiB | [spec, box budget](../specs/serving.md#box-budget) |
| F17, F18 lab-down and up, teardown preview | Met 2026-11-25 | [runbook, step 4](../runbooks/serving.md#4-day-2-the-lineage-walk-lab-down-and-lab-up-the-teardown-preview) |
| F19 one document on both servers | **In part.** The detector half ran twice, on GPU 1 (2026-11-25) and on GPU 0 (2026-11-26): every response version 1, 6 of 8 recorded boxes at IoU 0.99. The run on both servers not run | [runbook, step 4](../runbooks/serving.md#4-day-2-the-lineage-walk-lab-down-and-lab-up-the-teardown-preview) |
| F20 the slim lab | **In part.** The slim lab passed 2026-11-26 (5,751 MiB at rest against 7,356); vLLM's peak and the full `lab-up` bringing the stream back not run | [spec, decision 19](../specs/serving.md#decisions) |

The outcomes ([design](../design.md#outcomes)), with what the machine showed:

| Outcome | REAL |
|---|---|
| T5, the detector on GPU within its loss limits | **Met** (2026-11-24). Against ONNX FP32 on Triton, FP16 lost 0.0001 mAP@50-95 and 0.0017 recall, INT8 0.0157 and 0.0068: both within their limits. Measured the same way, a page took 16.0 ms at p50 at FP16 (15.5 ONNX FP32, 17.5 TensorRT FP32, 15.9 INT8) against 28.8 ms on today's CPU at 2 threads; 136.4 pages/s with 4 clients at FP16 against 34.4; Triton's own compute 1.5 ms a page at FP16 and INT8, 3.7 ms at ONNX FP32 ([table](../runbooks/serving.md#1-the-detector-on-triton-t5)) |
| T3, a step off GPT | **"Not yet"** (2026-11-25). Against the champion's 0.5577, `rerank-vlm` scored 0.5308 and `rerank-vlm-kv8` 0.5231, both lower ends below −m3. The fit share was 0.94, with p50 1.8 to 2.0 s against GPT's 4.8 s ([spec, F12](../specs/serving.md#acceptance)) |
| T4, the judgement rebuilt | **Met for the recorded answers**: every report rebuilt to an equal hash. A fresh VLM run at temperature 0 agreed on 121 of 122 answers, so it is close to repeatable, not exactly ([decision 11](../specs/serving.md#decisions)) |
| T7, one gate for a prompt | **Met with v3.** The v2 "worse" prompt passed (0.577) because the element codes carry the meaning; v3, with neither code nor name, scored 0.385 (chance 0.364) and was blocked ([decision 14](../specs/serving.md#decisions)) |
| T8, one endpoint, a key per caller | **3a's part met** (F9, F15, 2026-11-24): both keys on one URL, every call in the spend log by key and deployment ([spec, F15](../specs/serving.md#acceptance)). **T8 overall mostly done:** a training queued while both servers run (F7's second half) was not run |

## 3. What ran, and who installed it

Everything below lived inside k3s on the machine and was removed by the [teardown](../runbooks/gpu-box-teardown.md)
on 2026-11-28 ([inventory](../specs/gpu-box-platform.md#teardown)).

| Namespace | What | Installed by | Footprint (REAL) |
|---|---|---|---|
| `lab-serve` | Triton 26.10, scaled to zero by default | Argo CD, the `serving` Application | VRAM 1,043 to 1,113 MiB with one variant (2026-11-24); host RAM peak 2,277 MiB (2026-11-26) |
| `lab-serve` | vLLM 0.33.0, two Deployments (`vllm`, `vllm-kv8`), scaled to zero | Argo CD, `serving` | VRAM 8,334 and 8,828 MiB per process (2026-11-24 and 25); host RAM never measured |
| `lab-serve` | The LiteLLM 1.108.15 gateway, always on | Argo CD, the `rerank` Application | 746 to 804 MiB (2026-11-24 and 25) |
| `gpu-reserve` | The placeholder holding the reserved card, a Kueue workload since step 1 | `lab-up` | none |
| `ai-team` | `build-detector-engines`, `t5-measure`, `gate-rerank`, `document-detect` | Argo CD, the charts | only while a workflow runs |
| `lab-data`, `mlflow` | The `litellm` database on `lab-pg`; the bucket's `serving/` and `renders/`; the `rerank-gate` and `region-detector-serving` experiments | the credentials script, the workflows | inside 2a's and 2b's volumes |

Each figure comes from the [box budget](../specs/serving.md#box-budget).

## 4. Who does what

- **Triton** serves the detector in four precisions, one version folder per MLflow version, so each response names its
  weights ([decisions 1 to 3](../specs/serving.md#decisions)).
- **TensorRT 11 and ModelOpt** put the precision into the ONNX graph (FP16 by AutoCast, INT8 as Q/DQ); the server's own
  `trtexec` builds the plans ([decision 2](../specs/serving.md#decisions)).
- **vLLM** serves the VLM within a fixed share of one card ([decision 6](../specs/serving.md#decisions),
  [the box budget](../specs/serving.md#box-budget)).
- **LiteLLM** is the one endpoint: keys, budgets, fallbacks and the spend log
  ([decisions 12 and 13](../specs/serving.md#decisions)).
- **The gold-set gate** ([gold_gate.py](../../pipelines/rerank/gold_gate.py)) scores a candidate route against the
  champion route by decision 10's rule and stores every answer ([the gate](../specs/serving.md#the-gold-set-gate)).
- **Kueue and the placeholder** hand out the two cards by start order: one GPU goes to one pod
  ([decision 7](../specs/serving.md#decisions), [how one GPU is handed out](../notes/gpus-on-the-hosts-driver.md)).
- **[serve.py](../../infra/scripts/serve.py)** starts and stops the servers in that order and refuses a start the
  machine's RAM or VRAM cannot hold.

## 5. The decisions that shaped it

All in the [spec's decisions](../specs/serving.md#decisions):

| Decision | The reason that mattered |
|---|---|
| 1, 2: Triton 26.10 and the server's own TensorRT builds the plans | TensorRT 11 made quantisation explicit; one builder removes the question of whether a plan from a CUDA 12 wheel loads on a CUDA 13 server |
| 4: T5 on mAP@50-95 and recall against ONNX FP32 | mAP@50 sits at 0.990, near its ceiling (2b), so the stricter metric decides |
| 6: Qwen3-VL-4B FP8, two KV-cache rows | The largest licensed checkpoint that fits; one model in two precisions isolates what the cache lever costs |
| 7: two cards by role, by start order; the reserved card follows the AI team's heavy work (GPU 1 since 2026-11-25) | One GPU goes to one pod, and the AI team's work held GPU 1 all day (5,557 MiB at 97%) |
| 8: a lab client for every measured call | The client's service image and prompts are not the lab's to run ([D17](../design.md#decisions)); the service's own route becomes the proposal in section 7 |
| 10: T3's margin from GPT's own noise | GPT does not repeat itself, so a fixed 0.02 margin was either unprovable or unfair |
| 11: a report stores every answer | "The same numbers" can only hold for recorded answers |
| 12, 13: LiteLLM 1.108.15 LTS pinned by digest with a verified keyless signature; the Azure key held by the gateway alone | The gateway holds every model key, so it is the worst place for a moving tag |
| 19: a slim lab and a memory check on measured use | The machine's RAM, not a card, became the limit; floors are rebuilt on measured use, never lowered by hand |

## 6. What we learned

- **The shared machine decides when a check can run, not the plan.** The checks left needed vLLM, or both servers, or
  the full lab, started with RAM to spare: about 8.7 GB free on one card and about 12.5 GB of RAM at once. From
  2026-11-24 to 2026-11-28 every start met other work on the machine holding the card or the RAM: the AI team's
  5,557 MiB at 97% on one card and 6,056 MiB on the other; 6,133 to 12,107 MiB of RAM available with the lab down,
  against the 12 GiB floor. The floors refused every start but one: the exception, an image pull on 2026-11-26 that
  pushed the AI team into swap until a watcher stopped it at 14.8% memory pressure, is now prevented by pinning the
  servers' images ([decision 19](../specs/serving.md#decisions)). Quiet hours were not measured ahead. On a machine
  shared with work that comes unannounced, a serving test that needs two servers and 12 GB at once needs a machine of
  its own, or a booked window.
- **The disk was the first limit.** k3s's database on the spinning disk stalled under the VLM's 6 GB write until
  k3s exited. The fix moved the database to the NVMe and kept the checkpoint in a volume claim between starts.
- **A full disk deletes images.** The data disk sat at 85 to 94% used, and above 85% the kubelet removes unused
  images. Pinning the servers' images keeps them ([decision 19](../specs/serving.md#decisions), part 4).
- **Five corrections in step 1, each made in the spec before the code**: no TensorRT wheel,
  the raw head with NMS in the lab's client, two scoped S3 identities, whole-model INT8 calibration, and F3 on the same
  fixed input. Triton's process holds about 1,100 MiB, not 450.
- **A test prompt has to test something.** v2 kept the codes, which carry the meaning, so it passed. The rule
  worked; the example did not.
- **Measured headroom beat the plan.** The FP16 cache held 14,688 to 15,552 tokens against 9,700 to 13,200
  planned, because activations took 0.17 to 0.23 GiB, not 1 to 1.5.
- **The client's GPT account takes no public traffic.** Each GPT session opened it to the office's address alone and
  closed it after.
- **Bytes matter for lineage.** Helm's `|-` dropped a prompt's final newline, so its sha256 differed from Git's; the
  served prompt now keeps its bytes.

The rows, with each fix: [known failure modes](../known-failure-modes.md).

## 7. The proposal to the AI team

Decision 8 places the proposal here; it was not run before the lab closed. The OCR service can reach its GPT steps
through the gateway by configuration alone, an OpenAI-compatible base URL and a key of its own, without a code change
([what the spec found](../specs/serving.md#what-the-spec-found-before-it-chose)). That buys one endpoint, spend per
caller and the fallback to GPT. Moving the rerank step to the VLM waits for T3 to pass. The detector would need its
adapter to call Triton instead of loading its weights file.

## 8. What the next phase inherits

- **No machine.** On 2026-11-28, after the starts from 2026-11-24 found no window beside the other work on the machine,
  the lab closed: the machine is theirs first. What cannot be rebuilt was copied off it first: the bucket's `models/`,
  `mlflow/` and `serving/` and MLflow's database, 154 files, 239 MB, each checked by its sha256. Then the machine went
  back to its pre-lab state, k3s, its data and the lab's access removed, 94 GB of its data disk returned
  ([teardown runbook](../runbooks/gpu-box-teardown.md), [inventory](../specs/gpu-box-platform.md#teardown)).
- **Not run**: vLLM's host RAM peak and the serving floor revised to it; F7's both-servers half; F19 on both servers;
  F20's full `lab-up` bringing the stream back.
- **T3 "not yet"** stands until a stronger VLM fits the card, or the step's prompt shrinks.
- **The route table's champion** is still GPT with the lab prompt (`routes.yaml`, [decision 14](../specs/serving.md#decisions)).
- **For 3b and 3c**: a restart begins at the [runbooks' journey](../runbooks/README.md) and needs a machine with RAM
  to spare, or one of its own.

## 9. Catch up in order

1. [The spec](../specs/serving.md): the one rule, decisions 7, 10, 14 and 19, the box budget.
2. [The gold-set gate](../specs/serving.md#the-gold-set-gate): how a route is scored against GPT's own noise.
3. [The runbook](../runbooks/serving.md): steps 1 to 3 with their real outputs, then step 4 for the run that never fit.
4. [GPUs on the machine's own driver](../notes/gpus-on-the-hosts-driver.md): what Kubernetes sees of the AI team's
   GPU use.
5. [Known failure modes](../known-failure-modes.md): each trap above, with its fix.
