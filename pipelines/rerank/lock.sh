#!/usr/bin/env bash
# Lock what the rerank steps add to the Ultralytics image, with hashes (docs/specs/serving.md#decisions, row 17),
# against the serving steps' image constraints, so the --no-deps install never shadows the image's own packages.
# Run: bash pipelines/rerank/lock.sh   (needs the internet: VPN off)
set -euo pipefail
cd "$(dirname "$0")"
skip=(torch torchvision numpy scipy pillow triton sympy mpmath networkx jinja2 markupsafe filelock fsspec setuptools)
args=()
for p in "${skip[@]}"; do args+=(--no-emit-package "$p"); done
~/.local/bin/uv pip compile -q requirements.in -o requirements.txt --python-version 3.12 \
  --python-platform x86_64-manylinux_2_28 --generate-hashes --no-header -c ../serving/image-constraints.txt "${args[@]}"
echo "requirements.txt: $(grep -c '^[a-z]' requirements.txt) packages"
