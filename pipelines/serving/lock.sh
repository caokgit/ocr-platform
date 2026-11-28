#!/usr/bin/env bash
# Lock what the serving steps add to the Ultralytics image, with hashes (docs/specs/serving.md#decisions, row 17).
# The image's own torch 2.11.0 (CUDA 12.8.1) and its closure are resolved against and never emitted, so the
# --no-deps install never shadows them.   Run: bash pipelines/serving/lock.sh   (needs the internet: VPN off)
set -euo pipefail
cd "$(dirname "$0")"
skip=(torch torchvision numpy scipy pillow triton sympy mpmath networkx jinja2 markupsafe filelock fsspec setuptools
      cuda-toolkit cuda-bindings nvidia-cublas nvidia-cuda-cupti nvidia-cuda-nvrtc nvidia-cuda-runtime nvidia-cudnn-cu13
      nvidia-cufft nvidia-cufile nvidia-curand nvidia-cusolver nvidia-cusparse nvidia-cusparselt-cu13 nvidia-nccl-cu13
      nvidia-nvjitlink nvidia-nvshmem-cu13 nvidia-nvtx)
args=()
for p in "${skip[@]}"; do args+=(--no-emit-package "$p"); done
for f in requirements requirements-export; do
  ~/.local/bin/uv pip compile -q "$f.in" -o "$f.txt" --python-version 3.12 --python-platform x86_64-manylinux_2_28 \
    --generate-hashes --no-header -c image-constraints.txt "${args[@]}"
  echo "$f.txt: $(grep -c '^[a-z]' "$f.txt") packages"
done
