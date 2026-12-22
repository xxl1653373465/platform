# GridStar 服务器侧服务 · 部署说明

这份目录是**跑在服务器上**的后端服务集合。客户端的 GridStar 主程序、以及提供 WebUI 页面的
GridStarAgent（`agent/agent/app.py`，默认 `127.0.0.1:1231/ui/`）**不在本目录**。

## 目录结构

```
server/
├── start_services.sh      一键起停：start / stop / restart / status
├── requirements.txt       依赖说明（实践中推荐直接复用 infer 环境，见下）
├── README.md              服务总览与接口细节
├── DEPLOY.md              本文：拷过去之后怎么起、怎么验
├── common/                预留：跨服务的路径解析 / 协议 / 日志（暂空）
├── dataset/               数据集仓库服务（TCP 9010）+ .pgd→训练样本转换器 + 组名映射
│   ├── dataset_manager_server.py      仓库服务：list / upload / convert
│   ├── pgd_to_training_sample.py      .pgd(v2/v3) → samples/*.npz
│   ├── label_map.json                 组名 → 类别 id（仅 v2 老文件回退时用）
│   └── test_*.py                      回归测试
├── dataset_admin/         数据集管理 HTTP（9012，WebUI 数据集页的后端）
│   ├── app.py / dataset_store.py / domain_store.py / paths.py / utility.py
│   └── test_dataset_admin.py
├── training/              训练编排（TCP 9011 + HTTP 9013）+ 数据集物化器 + 参数预设
│   ├── training_service.py            编排：submit / status / jobs / models / cancel / resolve_dataset
│   ├── materialize_dataset.py         samples/*.npz → train|test 目录（Pointcept 能读的形态）
│   ├── training_presets.json          参数预设（plane_6class / plane_7class）
│   └── test_materialize_dataset.py
└── inference/             点云部件识别推理（TCP 9008 六类 / 9009 七类）+ 端口/实例管理
    ├── pointcloud_inference_server.py
    ├── pointcloud_inference_server_7class.py
    └── port_manager.py              端口探测 / 归属判定 / 接管或改端口（CLI: status|stop|free）
```

## 服务器上要另备的三样（不在本目录）

| 要备的东西 | 变量 | 要求 |
|---|---|---|
| 数据集根 | `DATASET_ROOT` | 与 GridStar 上传侧**同根**，目录约定 `<业务>/<领域>/<分类>/<数据集>/<版本>/samples` |
| 训练包（Pointcept 层） | `TRAIN_ROOT` | 含 `tools/train.py`、`configs/`、`pointcept/`、`libs/pointops/`、`exp/` |
| Python 环境 | `PYTHON` | 复用推理的 `infer` 环境即可（python3.10 + numpy + torch） |

**PointOps 必须在目标机现编**（不能拷别机的二进制）：

```bash
cd $TRAIN_ROOT/libs/pointops
TORCH_CUDA_ARCH_LIST=8.0 $PYTHON setup.py install   # A100=8.0，V100=7.0
```

## 启动

```bash
cd <server>/                     # 本目录（start_services.sh 按自身位置找服务，cd 过来最省心）

PYTHON=/mnt/51T/anaconda3/envs/infer/bin/python \
DATASET_ROOT=/mnt/51T/tangwenzong/datasets \
TRAIN_ROOT=/mnt/51T/<训练包路径>/4PT_train_7class/Pointcept \
TRAIN_HTTP_PORT=9013 \
./start_services.sh start
```

- `TRAIN_ROOT` 留空则**不起训练服务**（只起数据集两个）。
- `TRAIN_CONFIG` / `TRAIN_INIT_WEIGHT` 会自动从 `TRAIN_ROOT` 派生（前者指训练包 config，后者指
  `exp/airplane/model_best_7class_init.pth`），一般不用手动给。
- 停：`./start_services.sh stop`；重启：`restart`；看状态：`status`。

起服务前先自查一遍口径：

```bash
ls $TRAIN_ROOT/tools/train.py
ls $TRAIN_ROOT/configs/airplane/
ls $TRAIN_ROOT/libs/pointops/setup.py
python -c "import numpy, torch; print(numpy.__version__, torch.__version__)"
```

## 验证

```bash
./start_services.sh status               # dataset / dataset_admin / training 三个都「运行中」
tail -n 30 logs/training.log             # 该有 [train] listening on 0.0.0.0:9011 和 [train] http on 0.0.0.0:9013
curl -s http://127.0.0.1:9013/health     # {"ok":true,...}
curl -s http://127.0.0.1:9012/health     # {"ok":true,"root":...}（回出数据集根，核对是否同根）
```

干跑一次数据集解析（只物化、不起训练）：

```bash
curl -s -X POST http://127.0.0.1:9013/training/resolve_dataset \
  -H 'Content-Type: application/json' \
  -d '{"dataset":{"business":"part-recognition","domain":"aircraft","classification":"<分类>","dataset":"<数据集>"}}'
```

## WebUI 怎么连上

WebUI 由 **GridStarAgent** 提供（`agent/agent/app.py`，页面在 `/ui/`）。它靠
`res/inference_server.ini` 里的地址把前端导到本目录的服务：

```ini
DatasetAdminUrl=http://<服务器IP>:9012     ; 数据集页
TrainingUrl=http://<服务器IP>:9013          ; 小模型管理页的训练提交
DatasetHost=<服务器IP>
DatasetPort=9010
TrainingHost=<服务器IP>
TrainingPort=9011
InferenceHost=<服务器IP>
InferencePort=9008
```

防火墙放行：**9010 / 9012 / 9011 / 9013**（本目录服务）；agent 若要远程访问再放 **1231**。
推理实例的端口也要对客户端可达：**9008 / 9009**（为主）+ **9108 / 9109**（备用，被占时自动顺延）。

## 启用模型（推理实例）

WebUI「小模型管理」点「启用此模型」会让训练服务按需拉起一个推理实例，并把地址写进
`<工作区>/models/<领域>/active.json`（前端与 MCP 工具都读它）：

启用是**异步**的：接口立即返回 `state:"starting"`，实例在后台起（首次加载模型十几秒）；
进度靠轮询 `/training/models` 里的 `state` 看（`idle`/`starting`/`ready`/`error`）。

```bash
# 看某个领域现在启用了哪个模型（每模型带 state 与 active / inference{host,port,pid}）
curl -s http://127.0.0.1:9013/training/models

# 启用（立即返回 state=starting，后台起实例）
curl -s -X POST http://127.0.0.1:9013/training/model/activate \
  -H 'Content-Type: application/json' -d '{"dataset_type":"aircraft","name":"<模型名>"}'
# 再查直到 state=ready：
curl -s http://127.0.0.1:9013/training/models | python -c "import sys,json;d=json.load(sys.stdin);print([(m['name'],m['state'],m.get('inference')) for m in d['models']])"

# 停用（启动中则请求取消，回 state=stopping；否则同步停，回 state=idle）
curl -s -X POST http://127.0.0.1:9013/training/model/deactivate \
  -H 'Content-Type: application/json' -d '{"dataset_type":"aircraft"}'
```

- 领域→端口候选默认 `aircraft=9008|9108`、`missile=9009|9109`（`--inference-ports` 可改）。
  首选被别的进程占时自动顺延到备用端口；被本领域旧推理实例占时先接管。
- 端口/实例现状与手工清理（`$PYTHON` 用部署时的解释器）：

```bash
$PYTHON inference/port_manager.py status 9008 9009 9108 9109
$PYTHON inference/port_manager.py stop 9008        # 只停推理服务，不碰别的进程
```

- 起实例要加载模型才监听端口，冷缓存可能几十秒（上限 `--inference-start-timeout`，默认 120s）。
  日志在 `<工作区>/logs/inference_<领域>.log`，含 `start:` / `waiting:` / `listening:` 行。
- **`--inference-host` 必须填服务器可达 IP**（默认 127.0.0.1）。它写进 `active.json`；如果留成本机地址，
  客户端侧的 MCP 工具会把 `127.0.0.1` 当成服务器地址去连而失败（客户端侧会把 127.0.0.1 回退成 ini 的 `InferenceHost`，但仍建议显式配对）。
- 推理实例用的 Pointcept 根默认复用 `--train-root`；若与 `INFER_POINTCEPT` 不同，用 `--inference-pointcept-root` 指定
（`start_services.sh` 在设了 `INFER_POINTCEPT` 时会自动接上）。

## 服务一览

| 服务 | 端口 | 依赖 | 启动参数关键项 |
|---|---|---|---|
| `dataset/dataset_manager_server.py` | 9010（TCP） | 标准库 | `--root <数据集根>` |
| `dataset_admin/app.py` | 9012（HTTP） | 标准库 | 环境变量 `GRIDSTAR_DATASETS_ROOT`（须与 9010 同根） |
| `training/training_service.py` | 9011（TCP）+ 9013（HTTP） | 标准库（物化器需 numpy） | `--train-root` `--datasets-root` `--http-port` `--config-template` `--init-weight` |
| `inference/pointcloud_inference_server*.py` | 9008 / 9009（TCP） | torch + pointcept | `--model` `--pointcept-root` |

日志在 `logs/`，pid 在 `run/`（由 `start_services.sh` 管理）。

## 排错速查

| 现象 | 多半是 |
|---|---|
| 前端提示「训练服务的 HTTP 通道还没接上」 | ini 的 `TrainingUrl` 空/写错，或 9013 没起、没放行 |
| 训练一提交就报 `no base_config and no --config-template set` | `--config-template` 没给（用 start_services.sh 起会自动带上） |
| 训练日志里 `import pointops` 失败 | `libs/pointops` 没在本机编译 |
| 训练日志里 `import pointcept` 失败 | `TRAIN_ROOT` 指错了层（应指 Pointcept 层） |
| 点启用报「候选端口都不可用」 | 9008/9108 都被别的进程占；`port_manager.py status 9008 9108` 看清是谁，或用 `--inference-ports` 加候选 |
| 点启用报「旧推理实例停不掉」 | 旧实例是别的用户（如 root）起的；手动 `port_manager.py stop 9008` 或以同用户重启 |
| 点启用报「模型加载完但未监听 / 超时」 | 冷缓存加载慢；调大 `--inference-start-timeout`，看 `logs/inference_<领域>.log` |
| 点启用报「port_manager 模块缺失」 | 没拷 `inference/port_manager.py`（训练服务本身不会挂，只是激活不可用） |
| 点启用成功但 MCP 调用连不上 | `--inference-host` 写成了 127.0.0.1，或防火墙未放行实际端口 |
| 数据集页看不到内容 | 9010 与 9012 不同根，或 `DATASET_ROOT` 指错 |
