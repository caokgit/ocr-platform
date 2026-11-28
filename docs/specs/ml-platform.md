# Spec: the ML platform, the concept design

**The whole platform the lab builds on the shared GPU machine: one path from a versioned dataset to a model that is
gated, served and observed, for the AI team who build the OCR's models and the service that calls them.**

![The ML platform in one picture: six layers from data to retrieval, observability across them, the foundation under them; the foundation, the data layer, training, the registry and gate, serving and the gateway are built; retrieval and observability were not built, the lab closed on 2026-11-28](../diagrams/ml-platform-map.svg)

- **Where it fits:** it answers the [problem statements](../../README.md#problem-statements) with the
  [outcomes](../design.md#outcomes) T1 to T9, and rests on decisions [D6, D7, D15 and D20](../design.md#decisions).
- **Built:** the foundation ([phase 1](gpu-box-platform.md)), the data layer ([phase 2a](data-path.md)), training
  with the registry and gate ([phase 2b](training-platform.md)), and model serving with the gateway
  ([phase 3a](serving.md)).
- **Where it ended:** the lab closed on 2026-11-28 after phase 3a, and the shared machine went back to its state
  before the lab ([the 3a review](../phases/phase-3a-serving.md)); retrieval (3b) and observability (3c) were not
  built.

**State: set 2026-11-11, before phase 2b was built; its states updated after 2b (2026-11-15) and after 3a and the lab's close (2026-11-28).** Values marked
**REAL** are measured, with their date; everything else is **PLANNED**.

## The one idea

**One path from a versioned dataset to a model that is gated, served and observed, for the engineers who build the
models; every step leaves an id the next step records, and every result is measured against today's system.**

| Problem | Outcome | Layer | Phase | Status |
|---|---|---|---|---|
| [P1](../../README.md#problem-statements) training cannot be reproduced | [T1](../design.md#outcomes) reproducible detector training | Training | 2b | Not met as written: reruns equal, production's own score not reached ([why](#t1s-baseline-measured-ahead-of-2b)) |
| P2 no trustworthy evaluation | T2 frozen test split, gold set, scoreboard | Data; registry and gate | 2a, 2b, 3a | Done (the datasets 2026-11-01, the scoreboard 2026-11-15, the rerank routes' gate reports in MLflow 2026-11-24 and 25) |
| P3 no gate, no lineage | T7 one gate and full lineage | Registry and gate; gateway | 2b, 3a | Done (a worse detector blocked 2026-11-15; a worse prompt blocked and every gateway answer naming its prompt hash and deployment, 2026-11-25) |
| P4 no dataset can be rebuilt | T4 versioned datasets from CDC | Data; registry and gate | 2a, 3a | Done (an edit in silver in 31.7 s; a gate report rebuilt to an equal hash, 2026-11-25) |
| P5 every element goes to GPT | T3 fewer GPT calls by a self-hosted vision-language model (VLM) | Serving; gateway | 3a | Not yet (the VLM 0.53 and 0.52 against GPT's 0.56 on the gold set, 2026-11-25) |
| P6 the detector on CPU | T5 GPU serving with measured trade-offs | Serving | 3a | Met (FP16 within its loss limits, 16.0 ms a page at p50 against 28.8 on CPU, 2026-11-24) |
| P7 no self-service on the team's GPUs | T8 one command per task, a queue within quotas | Training; gateway | 2b, 3a | Mostly done (training one command, a second job waits, 2026-11-15; one model URL with a key per caller, 2026-11-24); a training queued while both servers run (F7's second half) not run |
| P8 past picks never reused | T9 retrieval of past picks | Retrieval | 3b | Not built: the lab closed on 2026-11-28 |
| P9 no view of serving health | T6 serving and GPU observability | Observability | 3c | Not built: the lab closed on 2026-11-28 |

Each outcome's metric, baseline and target are in [the design](../design.md#outcomes); this spec does not repeat them.

## The map

**Six layers in a line, each handing the next an id; the AI team reaches them by hand and through its OCR service.**

```mermaid
flowchart LR
  ae(["AI engineer<br/>trains, promotes"]):::user
  svc(["OCR service<br/>the AI team's"]):::user
  d["1 Data<br/>built, 2a"]:::built
  t["2 Training<br/>built, 2b"]:::built
  r["3 Registry and gate<br/>built, 2b, @champion"]:::built
  s["4 Serving<br/>built, 3a: Triton, vLLM"]:::built
  g["5 Gateway<br/>built, 3a: LiteLLM"]:::built
  x["6 Retrieval<br/>3b: not built"]:::planned
  az["GPT deployments<br/>Microsoft Foundry"]:::ext
  d -->|"dataset id"| t -->|"run id"| r -->|"version"| s
  d -->|"human picks"| x
  ae --> t
  ae --> r
  ae -->|"by hand"| g
  x -->|"past picks"| svc
  svc -->|"detector"| s
  svc -->|"GPT steps"| g
  g -->|"VLM calls"| s
  g -->|"or"| az
  classDef built fill:#d1fae5,stroke:#047857,color:#064e3b
  classDef planned fill:#f3f4f6,stroke:#6b7280,color:#1f2937,stroke-dasharray:4 3
  classDef user fill:#e0e7ff,stroke:#4338ca,color:#1e1b4b
  classDef ext fill:#ffffff,stroke:#6b7280,color:#1f2937
```

Green is built, grey dashed was planned and not built; `@champion` is the alias of the model version in use
([below](#an-ai-engineer-retrains-and-promotes-the-detector)). Under every layer: **7 Observability** (3c: DCGM,
NVIDIA's GPU metrics; Prometheus; SLOs; it would watch
training, serving and the gateway; not built) and the **foundation** (built in phase 1: the machine, k3s, the GPU
Operator, Argo CD; removed with the lab on 2026-11-28), both the platform engineer's to build and run.

## The users and their interfaces

**The platform's user is the AI team, who train the detector, own the prompts, and build and run the OCR service that
calls the models ([who is involved](../use-case.md#who-is-involved)); I am the platform engineer, and I build and run
the platform for them.** Odoo calls the OCR service, not the platform, so it is the service's caller and not a user
here. The AI team uses the platform in two ways: by hand, to train and promote; and through its service, which calls
the models.

Each row of 2b and 3a is a runbook section with its real output ([training](../runbooks/training-platform.md),
[serving](../runbooks/serving.md)); the rows of 3b and 3c were not built.

| User | Wants to | Uses | Phase |
|---|---|---|---|
| AI engineer | Retrain the detector on a named dataset | One command: submit the job template with a dataset id and recipe parameters | 2b |
| AI engineer | Compare runs, promote a model, roll back | The MLflow UI; moving an alias | 2b |
| AI engineer | Try an LLM or the VLM by hand | One OpenAI-compatible endpoint with their own key | 3a |
| The OCR service (built by the AI team) | Detect regions on a page | Triton's HTTP or gRPC endpoint, the model by name | 3a |
| The OCR service | Score and rank crops | The same gateway endpoint, a model name, optional retrieved examples | 3a, 3b |
| Platform engineer (me) | Start and stop the lab, upgrade, read alerts, set quotas | `lab-up`, `lab-down` ([lab session](../runbooks/lab-session.md)), Grafana, Argo CD | 1, 3c |

### An AI engineer retrains and promotes the detector

```mermaid
sequenceDiagram
  actor AE as AI engineer
  participant WF as Job template
  participant Q as GPU queue
  participant ML as MLflow
  participant G as Gate
  participant T as Triton
  AE->>WF: submit dataset=2026-09-24-4a208a33d4ca, the production recipe
  WF->>Q: one pod, nvidia.com/gpu: 1
  Q-->>WF: admitted (or waits within the team's quota)
  WF->>ML: run: params, metrics, dataset id, commit, image digest
  WF->>ML: register version N (weights hash)
  WF->>G: version N on the test split, against @champion (first, the production weights)
  G->>ML: gate report on version N: passed or failed
  AE->>ML: move @champion to version N, only if it passed
  T->>ML: load models:/region-detector@champion
```

`@champion` is the alias of the version in use. The name comes from champion/challenger testing: every new model is
a challenger that must beat the one in use before it takes its place; MLflow's own docs name the production alias
`champion` ([model registry](https://mlflow.org/docs/latest/ml/model-registry/)). Here the
challenger is tested offline, on the frozen test split.

### The OCR service calls the gateway

```mermaid
sequenceDiagram
  participant S as OCR service
  participant X as Retrieval
  participant GW as Gateway
  participant V as vLLM
  participant AZ as GPT (Microsoft Foundry)
  S->>X: nearest past picks for element E
  X-->>S: 3 crops
  S->>GW: /v1/chat/completions, model "rerank", key "ocr"
  GW->>V: the VLM, if it passed the gate for this step
  GW-->>AZ: otherwise, or as fallback
  GW-->>S: answer + the deployment that answered + cost
```

## One document, today and on the platform

**REAL today:** one 10-page men's blazer document of Brand A, in development, with one GPT model: 28 GPT calls and
488,836 input tokens (2026-10-24). The steps are the use case's [flow](../use-case.md#the-flow); the band is
`auto`, `review` or `empty`, set per element at step 5.

```mermaid
flowchart TB
  subgraph today["Today (REAL)"]
    direction LR
    a1["10 pages rendered"] --> a2["3. first look:<br/>GPT x 10, 296,663 tokens"]
    a2 --> a3["4. closer look:<br/>YOLO on CPU, 2 pages;<br/>GPT x 4, 72,835 tokens"]
    a3 --> a4["5. choose:<br/>GPT x 13, 118,202 tokens;<br/>related elements:<br/>GPT x 1, 1,136 tokens"]
    a4 --> a5["band (auto, review, empty),<br/>Odoo"]
  end
  subgraph platform["On the platform (3a: REAL where measured)"]
    direction LR
    b1["10 pages rendered"] --> b2["3. first look:<br/>through the gateway"]
    b2 --> b3["4. closer look:<br/>YOLO on Triton (GPU),<br/>16.0 ms a page at FP16"]
    b3 --> b4["5. choose:<br/>through the gateway;<br/>the VLM not yet, GPT keeps it;<br/>retrieval not built"]
    b4 --> b5["band, Odoo;<br/>every call tagged"]
  end
  today ~~~ platform
```

| Step | Today (REAL) | On the platform (REAL where 3a measured it) | Outcome |
|---|---|---|---|
| Detector | The production weights on CPU, 2 vCPU, one page at a time | The same weights on Triton: 16.0 ms a page at p50 at FP16 against 28.8 ms on today's CPU at 2 threads, measured the same way, FP16 losing 0.0001 of mAP@50-95 (REAL, 2026-11-24); Triton's own compute 1.5 ms a page ([3a](serving.md#acceptance)) | T5 |
| GPT steps | 28 calls, routed by the service's own file | Through one gateway with a key per caller (REAL, 2026-11-24); the choosing step's VLM route "not yet": 0.53 and 0.52 against GPT's 0.56, so GPT keeps it (REAL, 2026-11-25) | T3, T7 |
| Context for choosing | None: each run starts from nothing | Not built: retrieval (3b) | T9 |
| Record | Tokens per step in the run | REAL: every gateway answer names its key, prompt hash, deployment, tokens and cost (2026-11-24); every Triton response its model version (2026-11-25, 26) | T7 |

**The lab does not change the service's code** ([D17](../design.md#decisions)). On the machine, its calls reach Triton
and the gateway in one of two ways:

- **the service's own image, pointed at them by configuration:** its routing file already names each GPT step's
  deployment through an environment variable;
- **a lab client** that makes the same calls on the same pages.

The detector moves to Triton only through the second route, since the service loads its weights inside its container.
The 3a spec chose the lab client ([decision 8](serving.md#decisions)); the results are a proposal the AI team can adopt
([the 3a review](../phases/phase-3a-serving.md)).

## The layers

**Every layer answers the same five questions** ([the design's context](../design.md#context)); security and tenancy
(2b, 3a) and day 2 (3c) cross them. Each phase spec grew its rows into sections. Built through 3a; layers 6 and 7 and
day 2's drills were not built (the lab closed on 2026-11-28).

| Layer | Who, through what | On what real thing | Under which constraint | How an engineer starts | Against today |
|---|---|---|---|---|---|
| Foundation (built) | Platform engineer: `lab-up`, `lab-down` | The shared machine, 2 x RTX 3060 | Runs only in sessions; the AI team first | [lab session](../runbooks/lab-session.md) | **REAL**: A1 to A11 passed 2026-10-30 |
| 1 Data (built) | AI engineer reads a dataset by id | The client's OCR tables (copy `2026-11-01-ffcc03c52aea`), the labelled pages' copy | `lab-data`'s 8 GiB quota (the data path's namespace) | [data path runbook](../runbooks/data-path.md) | **REAL**: B1 to B16 passed 2026-11-01 |
| 2 Training (built) | AI engineer: the job template | The production recipe, the 2,040 copied pages | One GPU per job; the AI team's use of the GPUs | [One submit command](../runbooks/training-platform.md#5-train-the-ai-engineers-one-command-t8) | **REAL**: E1 to E14, 12 passed 2026-11-15 ([2b](training-platform.md#acceptance)); before: a person in a cloud UI |
| 3 Registry and gate (built) | AI engineer: MLflow, the `@champion` alias | The production weights as the baseline; the test split, 26 garment specs, 341 pages | MLflow's store on the existing Postgres and bucket | The MLflow UI, [promote.py](../../pipelines/detector/promote.py) | **REAL**: a worse model blocked, 2026-11-15; before: weights named by file |
| 4 Serving (built 3a) | The OCR service: Triton; the gateway for the VLM | The production weights; Qwen3-VL-4B FP8 | 12 GB per card, minus the AI team's use ([the box plan](#the-box-plan)) | [serving runbook](../runbooks/serving.md) | **REAL**: T5 met, 16.0 ms a page at FP16 against 28.8 on CPU (2026-11-24); T3 not yet (2026-11-25) ([3a](serving.md#acceptance)); before: YOLO on CPU, GPT for every element |
| 5 Gateway (built 3a) | The OCR service and the AI engineer by hand: one endpoint, a key | The development GPT deployments in Microsoft Foundry, and vLLM | Keys and budgets in a database on the existing Postgres; the image pinned by digest, because a gateway holds every model key: one candidate, LiteLLM, had its own releases compromised twice in 2026 ([one incident](https://docs.litellm.ai/blog/security-incident-oct-21-2026)) | One base URL and a key | **REAL**: one URL, a key per caller, every call logged by key and deployment (2026-11-24, [3a F9, F15](serving.md#acceptance)); before: a routing file inside the service |
| 6 Retrieval (not built) | The OCR service, before its gateway call | The 200 human picks, their crops | pgvector, already in the lab's Postgres image (REAL: CloudNativePG's `standard` image) | A retrieval call per element | Not built (the lab closed on 2026-11-28); today: no reuse |
| 7 Observability (not built) | Platform engineer: Grafana, alerts | DCGM, Triton and vLLM metrics, the queue's or the jobs' metrics | The machine's memory | Dashboards, and alert rules with runbook rows | Not built (the lab closed on 2026-11-28); today: logs to stderr only |
| Security and tenancy | Platform engineer: namespaces, quotas, keys | The AI team's jobs; the GPT key | The AI team's jobs in their own namespace with a quota of 1 GPU and memory limits; one gateway key per caller (the OCR service, an AI engineer by hand), each with a budget; the GPT key held only by the gateway, as a cluster Secret made from the laptop by a script and never in Git ([3a, decision 13](serving.md#decisions)); images pinned by digest, non-root, NetworkPolicy ([D9](../design.md#decisions)) | A key per caller | No gateway between the service and GPT |
| Day 2 | Platform engineer: drills | MLflow's store, the cluster's versions | The upgrade drill (k3s, the GPU Operator, MLflow's database schema); MLflow's store backed up with the lab's Postgres and bucket; rollback by moving `@champion` | A runbook per drill | A rollback means finding an old weights file by its name and changing an environment variable |

## The lineage chain

**Each layer records the id it received and the id it made; the chain has two roots, because the detector learns from
the AI team's labelled pages and the GenAI steps are judged on the client's human picks.**

![The lineage chain with two roots: the labelled pages' copy 2026-09-24-4a208a33d4ca to a run, a version, a gate report against @champion, Triton and each response; the copy of the client's tables 2026-11-01-ffcc03c52aea to silver and gold.human_picks snapshot 4822107291937725850, then a gate report and a retrieval index, then each gateway call. Built boxes green, planned dashed](../diagrams/lineage-chain.svg)

The two roots are separate sources:

- **The detector's dataset** is the copy of the AI team's labelled pages ([data path, decision 20](data-path.md#decisions)).
- **`gold.human_picks`** is built from the copy of the client's tables through silver, and records the silver
  snapshots it read ([decision 19](data-path.md#decisions)); its snapshot was read twice with the same result (B10,
  [runbook](../runbooks/data-path.md#5-the-gold-sets-box-then-laptop)).

Built through 3a (REAL): the detector's chain from the copy to each Triton response, which names its model version
(version 1 in every response, 2026-11-25 and 26, [3a F19](serving.md#acceptance)); the GenAI chain from
`gold.human_picks` to the gate reports of the choosing step's routes and to each gateway call (2026-11-24 and 25). The
retrieval index was not built.

## The box plan

**The lab runs one GPU job at a time, on one card, with a memory budget that fits beside the heaviest use the AI team
has been seen to make of the lab's card; the other card, where their heavy work runs, is reserved for them
([2b, decision 5](training-platform.md#decisions)): GPU 0 until 2026-11-25 (a 10,126 MiB job on 2026-11-15), GPU 1 since
(their work at 97%, all day).**

![The box plan: two RTX 3060 cards of 12,288 MiB; the AI team's readings from 2026-10-25 to 2026-11-26; the lab's card since 2026-11-25, GPU 0, with vLLM's measured process: 5,741 MiB of weights, about 2,100 of KV cache, 955 free beside the AI team's 2,999; the start floor of 8,734 MiB; the lab's GPU jobs measured one at a time](../diagrams/box-plan.svg)

**REAL** readings, the AI team's own processes:

- 2026-10-25 14:04: 1,629 MiB on GPU 0 (8% busy) and 2,780 MiB on GPU 1 (99% busy).
- 2026-11-11 16:10: both cards idle (36 and 15 MiB, graphics only).
- 2026-11-25 14:13: 2,999 MiB on GPU 0; 5,557 MiB at 97% on GPU 1, all day.

Their containers claim **all** GPUs, so either card can be the busy one, and Kubernetes does not see them
([what Kubernetes cannot see](../notes/gpus-on-the-hosts-driver.md#what-kubernetes-cannot-see)). The plan was
therefore sized on the heaviest reading, on whichever card the lab gets; that card was GPU 1 in 2b and GPU 0 since
2026-11-25, where the AI team's 2,999 MiB and vLLM's 8,334 leave 955 MiB, and vLLM's start floor of 8,734 MiB free is
met with 555 to spare:

| On the lab's card | MiB | How |
|---|---|---|
| The card | 12,288 | REAL |
| The AI team's heaviest reading | 2,780 | REAL, GPU 1, 2026-10-25 |
| Free beside it | 9,508 | |
| vLLM's share at 0.80, a first budget | 9,830 | More than the free memory: vLLM would refuse to start |
| vLLM's share at **0.70** | 8,602 | Leaves 906 MiB for the AI team's process to grow |
| Left for the KV cache at 0.70 | about 1,400 to 1,900 as planned | After **5,741 of weights** (Qwen3-VL-4B-Instruct-FP8: its vision tower and embeddings stay BF16, from the checkpoint's parameter counts, 2026-11-16; a first estimate said about 5,000) and 1,000 to 1,500 of activations: about 9,700 to 13,200 tokens at 144 KiB a token; **measured in 3a: 14,688 to 15,552 tokens** (2.02 to 2.14 GiB: activations took only 0.17 to 0.23 GiB), and 29,952 with an FP8 cache (REAL, 2026-11-24 and 25, [serving budget](serving.md#box-budget)) |

| Phase | Budget (REAL where measured) | How it lives beside the AI team |
|---|---|---|
| 2b training | REAL, 2026-11-15: 2,107 MiB of VRAM at 88% GPU utilization (YOLO nano, 640 px, batch 8) | One training job at a time, held by Kueue; its first act reads its card's free memory and exits below the floor ([2b, decision 5](training-platform.md#decisions)) |
| 3a Triton | REAL: 1,043 to 1,113 MiB of VRAM with one variant (2026-11-24); host RAM peak 2,277 MiB (2026-11-26) | On demand during measurements; with vLLM, on the reserved card by start order |
| 3a vLLM | REAL: its process 8,334 MiB with an FP16 cache, 8,828 with FP8 (2026-11-24 and 25); starts only with 8,734 free | Never started while training runs |
| CPU and memory | `lab-up`'s floor, `lab-data`'s 8 GiB quota ([2a box budget](data-path.md#box-budget)); MLflow, the gateway and the queue add their own limits; a serving session's slim lab held 5,751 MiB at rest (REAL, 2026-11-26, [3a decision 19](serving.md#decisions)) | The pre-checks of [phase 1](gpu-box-platform.md#ansible-playbooks) |

How the lab is held to one card was decided in the 2b spec: **a placeholder pod reserves the AI team's card**, so the
lab's one GPU job gets the other ([2b, decision 5](training-platform.md#decisions)): GPU 0 was reserved after the AI team
was read holding 10,126 MiB at 98% on it (2026-11-15 08:28), and GPU 1 since 2026-11-25, when their work
held it all day; pinning the device plugin to one card was tried first and did not take. Since 3a (2026-11-24) the
reservation is released while both servers run: vLLM takes the lab's card first, then Triton (about 1,100 MiB) the
freed reserved card, by start order ([3a, decision 7](serving.md#decisions)). Both servers at once was never run: from
2026-11-24 to 2026-11-28 other work on the machine held GPU 0 or its memory at every start, and the lab closed on 2026-11-28
([the 3a review](../phases/phase-3a-serving.md)). Each phase reads `nvidia-smi` again before it starts.

## T1's baseline, measured ahead of 2b

**The production weights were scored before 2b on three page sets that differ in what the weights should have seen in
training; 2b's diagnostic run then showed that no page set of this copy is unseen by them, so their scores here are
close to training scores.**

Why ahead of 2b: T1's baseline is "the production weights on the test split", and the copy's own split labels (the
lab's copy of the AI team's labelled pages, `2026-09-24-4a208a33d4ca`) showed
that **321 of the test split's 341 pages, from 25 of its 26 documents, are in the AI team's training split**. Measuring
it beside cleaner sets shows what T1 compares against before 2b relies on it.

| Set | Pages | What the production weights should have seen |
|---|---|---|
| A. The test split (`dad44960...`, [data path, decision 20](data-path.md#decisions)) | 341 | 321 as training pages |
| B. The AI team's validation split, as in the copy | 146 | None of these pages; 99 come from 8 documents whose other pages are in training (the leak, P2) |
| C. The 7 documents whose every page is in that validation split | 47 | Nothing of these documents |

**REAL**, 2026-11-11, the laptop's CPU, Ultralytics 8.4.142 `val` at the recipe's `imgsz=640`, `single_cls`, its
default thresholds (confidence 0.001, NMS IoU 0.7); set A's list matched `dad44960...` first:

| Set | Pages | Boxes | Precision | Recall | mAP@50 | mAP@50-95 |
|---|---|---|---|---|---|---|
| A. The test split | 341 | 585 | 0.952 | 0.980 | 0.990 | 0.957 |
| B. The validation split | 146 | 354 | 0.964 | 0.972 | 0.989 | 0.962 |
| C. The unseen documents | 47 | 144 | 0.974 | 0.979 | 0.993 | 0.970 |

What it shows:

- **No page set in the copy can be shown unseen by the production weights.** Sets B and C score as high as the test split. In
  2b, the same recipe trained on the copy's own split (version 5, a diagnostic) scored 0.955 on the test split, which
  it trained on, but **0.759 on set B and 0.726 on set C**, which it did not: the normal gap between trained and
  unseen pages. The production weights show no such gap, so their scores here behave like training scores. Two
  explanations fit: the copy's split is not the one production trained with (the copy was updated 2026-09-24, after
  production's run of 2026-09-07, whose `train_args` name another dataset folder), or the labels were corrected with
  production's predictions (its own validation score at training time was 0.908, against 0.962 on the copy's
  validation labels). Which data made production is not recorded: that is problem P1, now measured
  ([2b, decision 16](training-platform.md#decisions)).
- **mAP@50 is near its ceiling.** At 0.99, a tolerance of 0.02 admits a clearly worse model, so the gate decides on
  mAP@50-95 with recall at the service's own setting as a guard, and T1 asks for mAP@50-95 within 0.02 and mAP@50
  within 0.01 ([2b, decisions 2 and 3](training-platform.md#decisions)).
- **Set C is small** (47 pages, 7 documents), so its interval is wide; the gate reports a bootstrap over documents.

Ultralytics reports precision and recall at the confidence that maximises F1, not at the service's threshold; mAP is
computed over all confidences. Inference averaged about 70 ms a page on the laptop's CPU, not the service's 2 vCPU, so
it is not T5's baseline.

## Acceptance at concept level

Each phase spec turns these into numbered checks; a target not fixed yet is set in that spec **before** its run
([outcomes](../design.md#outcomes)).

| Phase | Proves | First measured | Result |
|---|---|---|---|
| 2b | T1 (on the test split, mAP@50-95 within 0.02 of the production weights and mAP@50 within 0.01; a rerun from the dataset id within 0.005 on mAP@50-95), T2 (the scoreboard), T7 (a worse detector blocked), T8 (a second job waits) | The production weights on the test split | T1 not met as written; T2, T7, T8 met for training ([2b](training-platform.md#acceptance)) |
| 3a | T3, T4 (a gate report rebuilt from the gold set's snapshot id), T5 (at most 0.005 of mAP@50-95 and of recall at the service's setting lost at FP16, 0.02 at INT8; the metric moved from mAP@50 by the [3a spec](serving.md#decisions)), T7 (a worse prompt blocked, every output tagged), T8 (one endpoint) | Today's CPU latency; GPT's top-1 on the gold set | T5 met; T3 not yet; T4 and T7 met; T8 mostly ([3a](serving.md#acceptance)) |
| 3b | T9 | Retrieval recall@k on the gold set, the query's own document left out | Not built: the lab closed on 2026-11-28 |
| 3c | T6 | The SLO baselines from the first week of metrics | Not built: the lab closed on 2026-11-28 |

## Not chosen and deferred

| What | State | Why |
|---|---|---|
| The student ranker and active learning | Deferred to the extended work, not scheduled ([D14](../design.md#decisions) B) | Training a new model is the AI team's work; T3 is pursued by serving a VLM |
| Agents, built | Studied, not built ([D20](../design.md#decisions)) | The OCR is a fixed workflow; the layers an agent needs are built for the OCR first |
| More than one node | Not chosen | One machine; high availability is shown in the AWS track ([D18](../design.md#decisions)) |
| A real AWS account | Not chosen | The AWS track runs on LocalStack and kind |
| GPU sharing (time-slicing) | Not chosen; the 2b spec closed phase 1's decision 5 with a reservation instead | It adds pods, not memory: two pods on one card share its 12 GB |

## Settled, and left to the phase specs

Settled on 2026-11-11: the users (the AI team, by hand and through their service; the platform engineer builds and
runs the platform); retrieval called by the OCR service; the service's code unchanged; the alias `@champion`; security
and tenancy and day 2 as rows of the layers; T4's rebuild through the gold set (3a); [the box plan](#the-box-plan); the
T1 and T5 targets in the [outcomes](../design.md#outcomes).

| Left to | What |
|---|---|
| 2b spec | The orchestrator: Argo Workflows, or Airflow, which many on-premise data platforms already run ([D6](../design.md#decisions)). Settled 2026-11-15: Argo Workflows ([2b spec](training-platform.md#decisions)) |
| 2b spec | The queue: Kueue, or plain quotas. Settled 2026-11-15: Kueue |
| 2b spec | How the lab is held to one card. Settled 2026-11-15: GPU 0 reserved for the AI team by a placeholder pod |
| 3a spec | The VLM and its quantisation, the gateway, the route of the service's calls (its image by configuration, or a lab client), T3's target. Settled 2026-11-24: Qwen3-VL-4B FP8 in two rows, LiteLLM, a lab client, a margin from GPT's own noise ([3a spec](serving.md#decisions)) |
| 3b spec | The embedding model, T9's target (not written: the lab closed on 2026-11-28) |
