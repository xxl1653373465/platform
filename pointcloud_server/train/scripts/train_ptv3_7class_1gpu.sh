#!/usr/bin/env bash
# Single-GPU WSL launcher for seven-class PTV3 transfer training.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
DATA_ROOT="${DATA_ROOT:-${ROOT}/data/ptv3_752}"
CONFIG="${CONFIG:-configs/airplane/semseg-sonata-v1m1-airplane-sixclass-752-corrected.py}"
SAVE_PATH="${SAVE_PATH:-exp/airplane/semseg-sevenclass-752-1gpu}"
MODEL_WEIGHT="${MODEL_WEIGHT:-${ROOT}/Pointcept/exp/airplane/model_best_7class_init.pth}"

[[ -f "${MODEL_WEIGHT}" ]] || { echo "ERROR: missing seven-class initialization checkpoint: ${MODEL_WEIGHT}" >&2; exit 2; }
[[ -d "${DATA_ROOT}" ]] || { echo "ERROR: missing dataset: ${DATA_ROOT}" >&2; exit 3; }

export PYTHONPATH="${ROOT}/Pointcept:${ROOT}/Pointcept/libs${PYTHONPATH:+:${PYTHONPATH}}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"
export WANDB_MODE="${WANDB_MODE:-offline}"

cd "${ROOT}/Pointcept"
python tools/train.py \
  --config-file "${CONFIG}" \
  --num-gpus 1 \
  --options \
    weight="${MODEL_WEIGHT}" \
    save_path="${SAVE_PATH}" \
    data_root="${DATA_ROOT}" \
    data.train.data_root="${DATA_ROOT}" \
    data.val.data_root="${DATA_ROOT}" \
    data.test.data_root="${DATA_ROOT}" \
    batch_size=1 \
    batch_size_val=1 \
    batch_size_test=1 \
    gradient_accumulation_steps=16 \
    num_worker=0
