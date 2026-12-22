#!/usr/bin/env bash
#SBATCH -J sonata8192
#SBATCH -p gnall
#SBATCH -N 1
#SBATCH --gres=gpu:8
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=56
#SBATCH -o logs/sonata8192.%j.out
#SBATCH -e logs/sonata8192.%j.err
#SBATCH --no-requeue

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
VENV="${VENV:-${ROOT}/venv}"
DATA_ROOT="${DATA_ROOT:-${ROOT}/data/sonata_8192/models}"
CONFIG="${CONFIG:-configs/sonata/pretrain-sonata-airplane-sonata8192-v1m1.py}"
SAVE_PATH="${SAVE_PATH:-exp/sonata/pretrain-sonata-airplane-sonata8192-v1m1-8gpu}"

module load compilers/gcc/v12.2.0
module load gpu/cuda/v12
source "${VENV}/bin/activate"

NVIDIA_LIBS="$(find "${VENV}/lib/python3.10/site-packages/nvidia" -path "*/lib" -type d | paste -sd: -)"
export LD_LIBRARY_PATH="${NVIDIA_LIBS}:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="${ROOT}/Pointcept"
export PIP_CACHE_DIR="${ROOT}/.cache/pip"
export TORCH_EXTENSIONS_DIR="${ROOT}/.cache/torch_extensions"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export WANDB_MODE="${WANDB_MODE:-offline}"

cd "${ROOT}/Pointcept"
mkdir -p exp/sonata

python tools/train.py \
  --config-file "${CONFIG}" \
  --num-gpus 8 \
  --options \
    save_path="${SAVE_PATH}" \
    batch_size=8 \
    gradient_accumulation_steps=2 \
    num_worker=16 \
    data.train.datasets.0.data_root="${DATA_ROOT}" \
    data.train.datasets.1.data_root="${DATA_ROOT}"
