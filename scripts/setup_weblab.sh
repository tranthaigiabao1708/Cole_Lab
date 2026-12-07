#!/usr/bin/env bash
# Web Lab Direct Environment Setup (Linux / Ubuntu + NVIDIA RTX PRO 4000 Blackwell + JupyterLab)
# Handles read-only system /opt/venv automatically by creating a user-writable overlay venv (~/aoi_venv)
# that inherits pre-installed CUDA PyTorch without re-downloading multi-GB wheels.
set -euo pipefail

echo "=== [1/5] Verifying NVIDIA GPU via nvidia-smi ==="
if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "ERROR: nvidia-smi not found on Web Lab host." >&2
  exit 1
fi
nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version,compute_cap --format=csv

echo "=== [2/5] Preparing writable Python environment (inheriting /opt/venv CUDA PyTorch if present) ==="
BASE_SITE=$(python3 -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")

if [ -w "${BASE_SITE}" ]; then
  echo "Base site-packages (${BASE_SITE}) is writable; using active Python directly."
  PY_BIN="$(command -v python3)"
else
  VENV_DIR="${HOME}/aoi_venv"
  echo "Base site-packages (${BASE_SITE}) is read-only; creating overlay venv at ${VENV_DIR}..."
  if [ ! -d "${VENV_DIR}" ]; then
    python3 -m venv "${VENV_DIR}"
  fi
  OVERLAY_SITE="${VENV_DIR}/lib/python${PY_VER}/site-packages"
  # Inherit pre-installed /opt/venv site-packages (keeps torch+cu128 without re-downloading!)
  echo "${BASE_SITE}" > "${OVERLAY_SITE}/weblab_base_venv.pth"
  # shellcheck disable=SC1090
  source "${VENV_DIR}/bin/activate"
  PY_BIN="${VENV_DIR}/bin/python"
fi

echo "=== [3/5] Checking PyTorch CUDA & installing missing lightweight dependencies ==="
TORCH_OK=$("${PY_BIN}" -c "import torch; print('1' if torch.cuda.is_available() else '0')" 2>/dev/null || echo "0")
if [ "${TORCH_OK}" != "1" ]; then
  echo "CUDA PyTorch not detected; installing PyTorch cu128..."
  "${PY_BIN}" -m pip install --upgrade pip
  "${PY_BIN}" -m pip install --index-url https://download.pytorch.org/whl/cu128 torch torchvision
else
  "${PY_BIN}" -c "import torch; print('Using inherited PyTorch:', torch.__version__, 'CUDA:', torch.version.cuda, 'GPU:', torch.cuda.get_device_name(0))"
fi

# Install core packages without touching pre-installed torch/torchvision
"${PY_BIN}" -m pip install -q \
  pydantic PyYAML tqdm nvidia-ml-py fastapi "uvicorn[standard]" python-multipart \
  pytest httpx nbformat ipykernel \
  opencv-python-headless scikit-image scikit-learn matplotlib pandas psutil \
  huggingface-hub safetensors einops

# Install timm with --no-deps so pip never overwrites inherited torch+cu128
"${PY_BIN}" -m pip install -q --no-deps timm
"${PY_BIN}" -m pip install -q -e . --no-deps

# Optional Faiss CPU acceleration for PatchCore kNN
"${PY_BIN}" -m pip install -q faiss-cpu || echo "Note: faiss-cpu skipped; PyTorch chunked cdist fallback active."

echo "=== [4/5] Registering JupyterLab kernel 'Python (AOI Web Lab)' ==="
"${PY_BIN}" -m ipykernel install --user --name aoi-weblab --display-name "Python (AOI Web Lab)"

echo "=== [5/5] Running Pre-Flight Hardware Gate #0 (scripts/verify_env.py) ==="
"${PY_BIN}" scripts/verify_env.py

echo ""
echo "=== Web Lab setup complete! ==="
echo "In terminal, activate with: source ~/aoi_venv/bin/activate"
echo "In JupyterLab, select kernel: Python (AOI Web Lab)"
