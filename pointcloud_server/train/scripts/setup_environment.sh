#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
VENV="${VENV:-${ROOT}/venv}"
PYTHON_BIN="${PYTHON_BIN:-python3.10}"

module load compilers/gcc/v12.2.0
module load gpu/cuda/v12

"${PYTHON_BIN}" -m venv "${VENV}"
source "${VENV}/bin/activate"
python -m pip install --upgrade pip setuptools wheel ninja
python -m pip install torch==2.5.0 torchvision==0.20.0 torchaudio==2.5.0 \
  --index-url https://download.pytorch.org/whl/cu124
python -m pip install -r "${ROOT}/environment/requirements.txt"
python -m pip install torch-scatter torch-sparse torch-cluster \
  -f https://data.pyg.org/whl/torch-2.5.0+cu124.html
python -m pip install torch-geometric spconv-cu124
python "${ROOT}/scripts/check_dependencies.py"

echo "Environment ready: ${VENV}"
