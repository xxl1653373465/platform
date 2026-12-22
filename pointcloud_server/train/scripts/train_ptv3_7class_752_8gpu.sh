#!/usr/bin/env bash
#SBATCH -J ptv3_7class_752
#SBATCH -p gnall
#SBATCH -N 1
#SBATCH --gres=gpu:8
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=56
#SBATCH -o logs/ptv3_7class_752.%j.out
#SBATCH -e logs/ptv3_7class_752.%j.err
#SBATCH --no-requeue

# ============================================================
# 7-class PTV3 finetune on the intranet 8x A100 server.
# Runs with the SAME conda env used for inference ("infer",
# python 3.10 + torch 2.5.0+cu124). brep311 / OCC NOT needed.
#
# Usage (direct):     bash train_ptv3_752_8gpu.sh
# Usage (with slurm): sbatch train_ptv3_752_8gpu.sh
# Single-GPU fallback: NGPU=1 bash train_ptv3_752_8gpu.sh
#
# Overrides:  DATA_ROOT / SAVE_PATH / MODEL_WEIGHT / INFER_PY / NGPU
# wandb: pointcept guards `import wandb` with try/except and
#        enable_wandb=False in the config, so no wandb install needed.
# ============================================================

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"
DATA_ROOT="${DATA_ROOT:-${ROOT}/data/ptv3_752}"
CONFIG="${CONFIG:-configs/airplane/semseg-sonata-v1m1-airplane-sixclass-752-corrected.py}"
SAVE_PATH="${SAVE_PATH:-exp/airplane/semseg-sevenclass-752-8gpu}"
MODEL_WEIGHT="${MODEL_WEIGHT:-${ROOT}/Pointcept/exp/airplane/model_best_7class_init.pth}"

# ---------- 0. locate the infer conda env (created by install.sh) ----------
if ! command -v conda >/dev/null 2>&1; then
    for f in "$HOME/miniconda3/etc/profile.d/conda.sh" \
             "$HOME/anaconda3/etc/profile.d/conda.sh" \
             /opt/conda/etc/profile.d/conda.sh \
             /mnt/51T/anaconda3/etc/profile.d/conda.sh; do
        [ -f "$f" ] && . "$f" && break
    done
fi
CONDA_BASE="${CONDA_BASE:-$(conda info --base 2>/dev/null || echo /mnt/51T/anaconda3)}"
INFER_PY="${INFER_PY:-${CONDA_BASE}/envs/infer/bin/python}"

# ---------- 1. preflight checks ----------
[[ -x "${INFER_PY}" ]] || { echo "ERROR: infer env python not found: ${INFER_PY}" >&2; exit 1; }
if [[ ! -f "${MODEL_WEIGHT}" ]]; then
    echo "ERROR: seven-class init checkpoint not found: ${MODEL_WEIGHT}" >&2
    echo "       generate it from the deployed 6-class model_best.pth:" >&2
    echo "         ${INFER_PY} ${SCRIPT_DIR}/expand_segmentation_checkpoint.py \\" >&2
    echo "           --source <4PT_offline_deploy>/code/model_best.pth \\" >&2
    echo "           --output ${MODEL_WEIGHT}" >&2
    exit 2
fi
[[ -d "${DATA_ROOT}/train" && -d "${DATA_ROOT}/test" ]] || {
    echo "ERROR: dataset splits not found under: ${DATA_ROOT}" >&2; exit 3; }

# every training sample must carry the 7-class supervision file
MISSING=$(find "${DATA_ROOT}/train" -mindepth 1 -maxdepth 1 -type d \
              ! -exec test -f "{}/segment_new.npy" \; -print | head -5)
if [[ -n "${MISSING}" ]]; then
    echo "ERROR: segment_new.npy missing in sample dirs, e.g.:" >&2
    echo "${MISSING}" >&2
    exit 4
fi

echo "==== 7-class PTV3 training ===="
echo "python      : ${INFER_PY}"
"$INFER_PY" -c "import torch; print('torch       :', torch.__version__, '| cuda:', torch.cuda.is_available(), '| ngpu:', torch.cuda.device_count())"
echo "config      : ${CONFIG}"
echo "data_root   : ${DATA_ROOT} (train=$(ls "${DATA_ROOT}/train" | wc -l), test=$(ls "${DATA_ROOT}/test" | wc -l))"
echo "init weight : ${MODEL_WEIGHT}"
echo "save_path   : ${SAVE_PATH}"

# ---------- 2. environment ----------
NVIDIA_LIBS="$(find "${CONDA_BASE}/envs/infer/lib/python3.10/site-packages/nvidia" -path "*/lib" -type d 2>/dev/null | paste -sd: -)"
export LD_LIBRARY_PATH="${NVIDIA_LIBS}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH:-}}"
export PYTHONPATH="${ROOT}/Pointcept:${ROOT}/Pointcept/libs${PYTHONPATH:+:${PYTHONPATH}}"
export KMP_DUPLICATE_LIB_OK=TRUE
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export PIP_CACHE_DIR="${ROOT}/.cache/pip"
export TORCH_EXTENSIONS_DIR="${ROOT}/.cache/torch_extensions"

# ---------- NCCL / DDP (fixes verified working on this node 2026-09-02) ----------
# 1) bootstrap hang  -> force loopback NIC, disable IB probing
# 2) hang after Init COMPLETE (P2P/CUMEM first-collective stall)
#    -> force SHM transport (P2P off) + legacy allocator (CUMEM off).
#    Costs ~25ms/step at most; NCCL_P2P_DISABLE=0 prefix to re-enable NVLink.
export NGPU="${NGPU:-8}"
if [[ "${NGPU}" == "1" ]]; then
    unset NCCL_SOCKET_IFNAME NCCL_IB_DISABLE NCCL_P2P_DISABLE NCCL_CUMEM_ENABLE
else
    export NCCL_SOCKET_IFNAME="${NCCL_SOCKET_IFNAME:-lo}"
    export NCCL_IB_DISABLE="${NCCL_IB_DISABLE:-1}"
    export NCCL_P2P_DISABLE="${NCCL_P2P_DISABLE:-1}"
    export NCCL_CUMEM_ENABLE="${NCCL_CUMEM_ENABLE:-0}"
    export NCCL_DEBUG="${NCCL_DEBUG:-WARN}"
fi

cd "${ROOT}/Pointcept"
mkdir -p exp/airplane logs

# ---------- 3. launch training ----------
# batch_size=8 is the TOTAL across GPUs (Pointcept divides per GPU:
# 1/A100 at 8 GPUs, 8/GPU in the NGPU=1 fallback).
exec "$INFER_PY" tools/train.py \
  --config-file "${CONFIG}" \
  --num-gpus "${NGPU}" \
  --options \
    weight="${MODEL_WEIGHT}" \
    save_path="${SAVE_PATH}" \
    data_root="${DATA_ROOT}" \
    data.train.data_root="${DATA_ROOT}" \
    data.val.data_root="${DATA_ROOT}" \
    data.test.data_root="${DATA_ROOT}" \
    epoch=300 \
    eval_epoch=10 \
    batch_size=8 \
    batch_size_val=8 \
    batch_size_test=8 \
    gradient_accumulation_steps=2 \
    num_worker=16
