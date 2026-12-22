#!/usr/bin/env bash
# ============================================================================
#  start_services.sh — GridStar 服务器侧服务管理
#
#  用法:
#    ./start_services.sh start     启动全部（已在跑的跳过）
#    ./start_services.sh stop      停止全部
#    ./start_services.sh restart   重启
#    ./start_services.sh status    查看状态
#
#  所有配置都可用环境变量覆盖（也可以直接改下面的默认值）：
#    PYTHON           python 解释器（默认取 PATH 里的 python，即已激活的 conda 环境）
#    DATASET_ROOT     数据集根目录（9010 仓库与 9012 管理服务共用这一个）
#    DATASET_PORT     数据集服务端口（默认 9010）
#    DATASET_ADMIN_PORT  数据集管理 HTTP 服务端口（默认 9012，WebUI 直连它）
#    TRAIN_ROOT       训练包根目录（Pointcept 所在）；留空则不起训练服务
#    TRAIN_WORKSPACE  训练工作区
#    TRAIN_PORT       训练服务端口（默认 9011）
#    TRAIN_HTTP_PORT  训练服务 HTTP 端口（默认 9013，给 WebUI 直连）
#    TRAIN_CMD        训练命令模板（默认调 tools/train.py；slurm 环境可换 sbatch）
#    TRAIN_CONFIG     训练基础 config（默认取训练包里那份 7 类配置；TRAIN_ROOT 指 Pointcept 层）
#    TRAIN_INIT_WEIGHT  初始化权重（默认取 exp/airplane/model_best_7class_init.pth；不存在则不注入）
#    INFER_MODEL      推理权重；与 INFER_POINTCEPT 都给了才起推理服务
#    INFER_POINTCEPT  Pointcept 代码根（也给推理实例用；训练服务会自动接上）
#    INFER_PORT       推理服务端口（默认 9009）
#    INFER_HOST       推理实例写进 active.json 的对外地址（跨机部署填服务器 IP；缺省 127.0.0.1）
#    注：推理实例优先由训练服务按需拉起——WebUI「启用模型」→ /training/model/activate，
#        按领域候选端口（aircraft=9008|9108 / missile=9009|9109）自动选空端口、接管本领域旧实例，
#        并把实际端口写进 active.json；本脚本的 inference 段是“手动固定权重”路径，两者同一时刻只能用其一占同一端口。
#        端口/实例现状可用：python inference/port_manager.py status 9008 9009 9099 查看。
#    LOG_DIR / RUN_DIR  日志与 pid 目录
#
#  示例（已 conda activate 时最省事，PYTHON 会自动取当前 python）：
#    DATASET_ROOT=/mnt/51T/tangwenzong/datasets ./start_services.sh start
#
#  也可显式指定解释器：
#    PYTHON=/mnt/51T/anaconda3/envs/infer/bin/python \
#    DATASET_ROOT=/mnt/51T/tangwenzong/datasets \
#    TRAIN_ROOT=/mnt/51T/wangshajie/PointTransformer/4PT_train_7class \
#    ./start_services.sh start
# ============================================================================
set -u

SRV_DIR="$(cd "$(dirname "$0")" && pwd)"

# python 解释器：优先环境变量；否则用当前 PATH 里的 python（已激活 conda 时最省事）；
# 再退回到 infer 环境的绝对路径。
if [ -z "${PYTHON:-}" ]; then
  PYTHON="$(command -v python3 || command -v python || true)"
  [ -z "$PYTHON" ] && PYTHON="/mnt/51T/anaconda3/envs/infer/bin/python"
fi
LOG_DIR="${LOG_DIR:-$SRV_DIR/logs}"
RUN_DIR="${RUN_DIR:-$SRV_DIR/run}"

DATASET_ROOT="${DATASET_ROOT:-/mnt/51T/tangwenzong/datasets}"
DATASET_PORT="${DATASET_PORT:-9010}"
DATASET_ADMIN_PORT="${DATASET_ADMIN_PORT:-9012}"

TRAIN_ROOT="${TRAIN_ROOT:-}"
TRAIN_WORKSPACE="${TRAIN_WORKSPACE:-/mnt/51T/tangwenzong/gridstar_training}"
TRAIN_PORT="${TRAIN_PORT:-9011}"
TRAIN_HTTP_PORT="${TRAIN_HTTP_PORT:-9013}"
TRAIN_CMD="${TRAIN_CMD:-}"
# 训练基础 config：不给则用训练包里那份 7 类配置（submit 不带 base_config 时靠它）
# 注意：TRAIN_ROOT 指向 Pointcept 层（含 tools/ 与 configs/），故 config 在 $TRAIN_ROOT/configs/ 下
TRAIN_CONFIG="${TRAIN_CONFIG:-$TRAIN_ROOT/configs/airplane/semseg-sonata-v1m1-airplane-sixclass-752-corrected.py}"
# 初始化权重：默认拿训练包里的 7 类扩展权重；文件不在时训练服务会跳过（不注入 weight）
TRAIN_INIT_WEIGHT="${TRAIN_INIT_WEIGHT:-$TRAIN_ROOT/exp/airplane/model_best_7class_init.pth}"

INFER_MODEL="${INFER_MODEL:-}"
INFER_POINTCEPT="${INFER_POINTCEPT:-}"
INFER_PORT="${INFER_PORT:-9009}"
INFER_HOST="${INFER_HOST:-}"

mkdir -p "$LOG_DIR" "$RUN_DIR"

# ---------------------------------------------------------------------------
#  基础操作
# ---------------------------------------------------------------------------
port_busy() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}$"
  elif command -v netstat >/dev/null 2>&1; then
    netstat -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}$"
  else
    return 1
  fi
}

# 按端口停掉监听者（pid 文件丢失时的兜底：重拷代码、重启机器后常发生）
kill_port() {
  local port="$1"
  if command -v fuser >/dev/null 2>&1; then
    fuser -k -TERM "$port/tcp" >/dev/null 2>&1 || fuser -k "$port/tcp" >/dev/null 2>&1
  elif command -v lsof >/dev/null 2>&1; then
    local pids; pids="$(lsof -ti "tcp:$port" 2>/dev/null)"
    [ -n "$pids" ] && kill $pids 2>/dev/null
  else
    return 1
  fi
  return 0
}

start_service() {
  local name="$1"; shift
  local port=""
  if [ "${1:-}" = "--port" ]; then port="$2"; shift 2; fi
  local log="$LOG_DIR/$name.log"
  local pidf="$RUN_DIR/$name.pid"

  if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then
    echo "[$name] 已在运行 (pid $(cat "$pidf"))"
    return 0
  fi

  if [ -n "$port" ] && port_busy "$port"; then
    echo "[$name] 端口 $port 已被占用，跳过（那不是本脚本起的；要接管先停掉它）"
    return 0
  fi

  nohup "$@" > "$log" 2>&1 &
  echo $! > "$pidf"
  sleep 1
  if kill -0 "$(cat "$pidf")" 2>/dev/null; then
    echo "[$name] 已启动 (pid $(cat "$pidf"))  日志: $log"
  else
    echo "[$name] 启动失败，日志尾部："
    tail -n 20 "$log" 2>/dev/null
    rm -f "$pidf"
    return 1
  fi
}

stop_service() {
  local name="$1"; shift
  local port=""
  if [ "${1:-}" = "--port" ]; then port="$2"; shift 2; fi
  local pidf="$RUN_DIR/$name.pid"

  if [ -f "$pidf" ]; then
    local pid; pid="$(cat "$pidf")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid"
      echo "[$name] 已停止 (pid $pid)"
    else
      echo "[$name] 进程已不在"
    fi
    rm -f "$pidf"
    return 0
  fi

  # 没有 pid 记录：按端口兜底（重拷代码 / 重启机器后 pid 文件会丢）
  if [ -n "$port" ] && port_busy "$port"; then
    echo "[$name] 无 pid 记录，按端口 $port 停止"
    kill_port "$port"
    sleep 1
    if port_busy "$port"; then echo "[$name] 警告：端口 $port 仍在监听"; fi
    return 0
  fi

  echo "[$name] 未运行"
}

status_service() {
  local name="$1"; shift
  local port=""
  if [ "${1:-}" = "--port" ]; then port="$2"; shift 2; fi
  local pidf="$RUN_DIR/$name.pid"
  if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then
    echo "[$name] 运行中 (pid $(cat "$pidf"))"
  elif [ -n "$port" ] && port_busy "$port"; then
    echo "[$name] 端口 $port 在监听，但无 pid 记录（外部起的；stop 会按端口收拾）"
  else
    echo "[$name] 未运行"
  fi
}

# ---------------------------------------------------------------------------
#  服务组
# ---------------------------------------------------------------------------
start_all() {
  if [ ! -x "$PYTHON" ]; then
    echo "python 不可用: $PYTHON（用 PYTHON=... 指定）"
    exit 1
  fi

  # 9010 与 9012 必须同根：数据集管理服务靠 GRIDSTAR_DATASETS_ROOT 认根
  export GRIDSTAR_DATASETS_ROOT="$DATASET_ROOT"

  start_service dataset --port "$DATASET_PORT" "$PYTHON" \
    "$SRV_DIR/dataset/dataset_manager_server.py" --root "$DATASET_ROOT" --port "$DATASET_PORT"

  start_service dataset_admin --port "$DATASET_ADMIN_PORT" "$PYTHON" \
    "$SRV_DIR/dataset_admin/app.py" --host 0.0.0.0 --port "$DATASET_ADMIN_PORT"

  if [ -n "$TRAIN_ROOT" ]; then
    # 推理实例的 Pointcept 根：显式给了 INFER_POINTCEPT 就用它（与手工推理路径同源），
    # 否则训练服务回退到 --train-root。
    TRAIN_ARGS=(--workspace "$TRAIN_WORKSPACE" --train-root "$TRAIN_ROOT"
                --datasets-root "$DATASET_ROOT"
                --http-port "$TRAIN_HTTP_PORT"
                --config-template "$TRAIN_CONFIG"
                --init-weight "$TRAIN_INIT_WEIGHT")
    if [ -n "$INFER_POINTCEPT" ]; then
      TRAIN_ARGS+=(--inference-pointcept-root "$INFER_POINTCEPT")
    fi
    if [ -n "$INFER_HOST" ]; then
      TRAIN_ARGS+=(--inference-host "$INFER_HOST")
    fi
    if [ -n "$TRAIN_CMD" ]; then
      TRAIN_ARGS+=(--train-cmd "$TRAIN_CMD")
    fi
    start_service training --port "$TRAIN_PORT" "$PYTHON" \
      "$SRV_DIR/training/training_service.py" "${TRAIN_ARGS[@]}" --port "$TRAIN_PORT"
  else
    echo "[training] 跳过（未设 TRAIN_ROOT）"
  fi

  if [ -n "$INFER_MODEL" ] && [ -n "$INFER_POINTCEPT" ]; then
    start_service inference --port "$INFER_PORT" "$PYTHON" \
      "$SRV_DIR/inference/pointcloud_inference_server_7class.py" \
      --model "$INFER_MODEL" --pointcept-root "$INFER_POINTCEPT" --port "$INFER_PORT"
  else
    echo "[inference] 跳过（未设 INFER_MODEL / INFER_POINTCEPT）"
  fi
}

stop_all() {
  stop_service dataset_admin --port "$DATASET_ADMIN_PORT"
  stop_service dataset --port "$DATASET_PORT"
  stop_service training --port "$TRAIN_PORT"
  stop_service inference --port "$INFER_PORT"
}

status_all() {
  status_service dataset --port "$DATASET_PORT"
  status_service dataset_admin --port "$DATASET_ADMIN_PORT"
  status_service training --port "$TRAIN_PORT"
  status_service inference --port "$INFER_PORT"
}

if [ $# -eq 0 ]; then
  echo "用法: $0 {start|stop|restart|status}"
  echo "（不带参数默认只查看状态，不会启动服务）"
  echo
  status_all
  exit 0
fi

case "$1" in
  start)   start_all ;;
  stop)    stop_all ;;
  restart) stop_all; sleep 1; start_all ;;
  status)  status_all ;;
  *) echo "用法: $0 {start|stop|restart|status}"; exit 2 ;;
esac
