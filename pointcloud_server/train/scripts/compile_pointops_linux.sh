#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
VENV="${VENV:-${ROOT}/venv}"

module load compilers/gcc/v12.2.0
module load gpu/cuda/v12
source "${VENV}/bin/activate"

NVIDIA_LIBS="$(find "${VENV}/lib/python3.10/site-packages/nvidia" -path "*/lib" -type d | paste -sd: -)"
export LD_LIBRARY_PATH="${NVIDIA_LIBS}:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="${ROOT}/Pointcept"
export PIP_CACHE_DIR="${ROOT}/.cache/pip"
export TORCH_EXTENSIONS_DIR="${ROOT}/.cache/torch_extensions"
export TORCH_CUDA_ARCH_LIST="${TORCH_CUDA_ARCH_LIST:-7.0}"

cd "${ROOT}/Pointcept/libs/pointops"
python setup.py clean --all || true
python -m pip uninstall -y pointops || true
python -m pip install -v --no-build-isolation .
python -c "import pointops; print('pointops import ok:', pointops.__file__)"
