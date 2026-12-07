#!/usr/bin/env bash
# Web Lab Direct Environment Setup (Linux / Ubuntu + NVIDIA RTX 4000 Pro + JupyterLab)
set -euo pipefail

echo "=== [1/4] Verifying NVIDIA GPU via nvidia-smi ==="
if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "ERROR: nvidia-smi not found on Web Lab host." >&2
  exit 1
fi
nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv

echo "=== [2/4] Installing PyTorch CUDA (cu128 for Blackwell/Ada/Ampere) + Core Dependencies ==="
python3 -m pip install --upgrade pip
# Install CUDA-enabled PyTorch compatible with Ada (sm_89) and Blackwell (sm_120)
python3 -m pip install --index-url https://download.pytorch.org/whl/cu128 torch torchvision
python3 -m pip install -r requirements.txt
python3 -m pip install -e .

echo "=== [3/4] Optional Faiss CPU/GPU for PatchCore kNN acceleration ==="
python3 -m pip install faiss-cpu || echo "Warning: faiss-cpu skipped; PyTorch chunked cdist fallback will be used."

echo "=== [4/4] Running Pre-Flight Gate #0 (NB00 verification) ==="
python3 scripts/verify_env.py
echo "=== Web Lab setup complete. Launch JupyterLab with: jupyter lab --ip=0.0.0.0 --no-browser ==="
