# GridStar 服务器侧代码

本目录收拢**跑在服务器上**的各服务与工具。客户端（GridStar 主程序 C++、WebUI 前端）
不在这里；WebUI 页面由客户端的 GridStarAgent 提供，但**数据集页的后端在本目录**
（`dataset_admin/`，见下）。

## 目录

| 目录 | 业务线 | 内容 |
|---|---|---|
| `dataset/` | 数据集 | 数据集仓库服务（TCP）+ `.pgd` → 训练样本转换器 + 组名映射表 |
| `dataset_admin/` | 数据集 | 数据集管理服务（HTTP，给 WebUI 用）+ 领域/分类/数据集的增删查 |
| `training/` | 训练 | 训练编排服务（TCP）+ 参数预设表 + 数据集物化器 |
| `inference/` | 推理 | 点云部件分割推理服务（PTv3，TCP，6 类 / 7 类） |
| `common/` | 公共 | 预留：跨服务的路径解析、协议、日志等 |

## 各服务一览

### `dataset/dataset_manager_server.py` — 数据集仓库服务（TCP，默认 9010）

管一个数据集根目录。**分类是三层相对路径**：`<业务方向>/<领域>/<分类>`，
与 WebUI（`dataset_admin`）同一套约定——WebUI 建好分类，GridStar 就能在
下拉框里选到，并把几何文件传进同一个目录。命令：`ping` / `list` / `upload` / `convert`。

```
python dataset_manager_server.py --root /data/gridstar_datasets --port 9010
```

- `list`：列出**所有分类的完整相对路径**（如 `part-recognition/aircraft/机翼`）
- `upload`：`category` 传相对路径，接收文件写入该分类目录
  （文件名清洗、防路径穿越、**层数校验**、同名自动改名）
- `convert`：把某分类目录下的 `.pgd` 批量转成训练样本（调 `pgd_to_training_sample.py`）

### `dataset/pgd_to_training_sample.py` — `.pgd` → 训练样本

读 `.pgd` 的装配分组段 / 逐面类别，输出**每个样本一个 `.npz`**。

**标签来源**（按优先级）：

1. **`.pgd` 自带的逐面类别**（`faceLabels`，version 3 起）—— GridStar 导出时已跑过部件识别，
   转换时直接采用，**无需外部映射表**；返回的 `label_source` 为 `embedded`。
2. **回退：装配分组段 + `label_map.json`** —— version 2 的老文件没有 `faceLabels`，
   按「组名 → 规则」还原，`label_source` 为 `label_map`。

> **`.pgd` 版本**：v2 = 装配分组段；v3 = 再含逐面类别 `faceLabels`（GridStar 导出时跑一次
> 部件识别写入，**识别失败则取消导出**）。读端兼容 v2，所以服务器上已有的老文件照样能转。

```
coord (N,3) float32 | normal (N,3) float32 | segment (N,) int64 | instance (N,) int64
```

```
python pgd_to_training_sample.py --pgd <分类目录> --out <数据集版本>/samples
```

`label_map.json`：组名 → 类别 id 的映射（**顺序敏感**，先命中先用）。匹配是组名转小写后的
**子串包含**，所以中文组名直接写中文关键词即可。**只在处理 v2 老文件时才会用到**。
转换前先体检：

```
python pgd_to_training_sample.py --pgd <分类目录> --dump-groups   # 只列组名，不转换
```

自测：`python test_pgd_converter.py`（合成 `.pgd`，覆盖 v3 自带标签 / v2 回退映射表 / 低版本拒收）。

### `dataset_admin/app.py` — 数据集管理服务（HTTP，默认 9012）

给 WebUI 数据集页用的 HTTP 后端（**纯标准库 `http.server`**）：领域 / 分类 / 数据集的增删查，
**与 `dataset_manager_server.py` 同根**——WebUI 看到的与 GridStar 上传的是同一批文件。

```
GRIDSTAR_DATASETS_ROOT=/mnt/51T/tangwenzong/datasets \
python app.py --host 0.0.0.0 --port 9012
```

接口：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/health` | 回出数据集根（一眼看出跟 TCP 服务是不是同根） |
| GET/POST/PATCH/DELETE | `/domains`、`/domains/{id}` | 领域注册表（`<root>/domains.json`，首发播种 4 个内置领域） |
| GET/POST | `/classifications`；DELETE `/classifications/{b}/{d}/{name}` | 分类（领域下的一格文件夹） |
| GET/POST/DELETE | `/datasets`、`/datasets/{b}/{d}/{c}/{name}` | 数据集（分类下的一组样本，删除含所有版本） |
| GET | `/datasets/tree` | 业务 > 领域 > 分类（含数据集数量） |

- 只认**文件系统**，不建索引库；样本文件不读进内存。
- 删除保护：领域下有分类/数据集不能删；分类下有数据集不能删。
- 只有 `active` 业务方向能建分类 / 数据集。
- 放开 CORS（前端可能在别的源）。
- 自测：`python test_dataset_admin.py`（起真实端口、临时根，**只用标准库**）。

### `training/training_service.py` — 训练编排服务（TCP，默认 9011）

收「数据集类型 + 训练参数 JSON」→ 选配置 → 起训练 → 查进度 → 训完登记模型。
**不实现训练本身**，实际训练由 `--train-cmd` 命令模板执行（默认 Pointcept `tools/train.py`，
可换成 `sbatch` 脚本）。

```
python training_service.py \
    --workspace /data/gridstar_training \
    --train-root /data/train/4PT_train_7class \
    --config-template <base config> \
    --port 9011
```

命令：`ping` / `submit` / `status` / `jobs` / `log` / `models` / `cancel` / `resolve_dataset`。
`submit` 支持 `"preset":"plane_7class"` 引用 `training_presets.json`。

**选中数据集直接训练**：`submit` 可带 `dataset`（结构化
`{business,domain,classification,dataset[,version]}` 或路径），服务会调
`materialize_dataset.py` 把该数据集版本的 `samples/*.npz` 物化成 `train/`、`test/`，
并把 `data_root` / `data.train.data_root` / `data.val.data_root` / `data.test.data_root`
注入训练参数（走 `--options`，不改 config 模板、不碰模型结构与超参）。可选 `split`
控制划分（`{"ratio":[0.8,0.2],"seed":42}`）。`resolve_dataset` 是干跑版，只回样本数不起训练。

结构化定位需要数据集根：`--datasets-root` 或环境变量 `GRIDSTAR_DATASETS_ROOT`
（**须与 `dataset_manager_server.py`、`dataset_admin/app.py` 同根**）。

**HTTP 入口（给 WebUI 直连）**：加 `--http-port`（如 9013）会在同进程再开一个 HTTP 监听，
命令与 TCP 一致：`GET /health`、`POST /training/submit`、`POST /training/resolve_dataset`、
`GET /training/status?job_id=`、`GET /training/jobs`、`GET /training/models`、
`GET /training/log?job_id=&tail=`、`POST /training/cancel`。**TCP 9011 协议保持不动**。
WebUI 通过 agent 的 `GET /training-service` 拿这个地址（读 `res/inference_server.ini` 的 `TrainingUrl`）。

工作区结构：

```
<workspace>/
  configs/<job_id>.json     作业配置记录
  jobs/<job_id>.json        台账（状态/pid/时间/指标）
  logs/<job_id>.log         训练日志
  models/<类型>/<名字>/      model_best.pth + meta.json   ← 模型仓库
```

### `training/materialize_dataset.py` — 数据集物化器

把数据集版本里的 `samples/*.npz`（每样本一个打包文件）铺成 Pointcept
`DefaultDataset` 能读的「每样本一目录 + 逐个 `.npy`」：

```
<数据集>/<业务>/<领域>/<分类>/<数据集>/<版本>/samples/<name>.npz
        ↓
<data_root>/train|<test>/<name>/{coord,normal,segment,segment_new,instance}.npy
<data_root>/split.json        划分清单（固定种子）与跳过项
```

`segment.npy` 与 `segment_new.npy` 都写：6 类 config 读前者、7 类读后者，避免配置与数据对不上。
坏样本（缺字段、长度不一致）记为 `skipped`，不拖垮整批。可独立跑，也可被训练服务 import：

```
python materialize_dataset.py --selftest
python materialize_dataset.py --datasets-root <根> \
    --dataset '{"business":"part-recognition","domain":"aircraft","classification":"机身","dataset":"机身样本集"}' \
    --out /tmp/job_data
```

自测：`python test_materialize_dataset.py`（合成 .npz，不碰外部数据）。

### `inference/pointcloud_inference_server.py` — 推理服务（TCP，默认 9008）

接收归一化点云（`points2048 + normals2048`），跑 PTv3，返回逐点概率。
协议 `PCL1`。`_7class.py` 为 7 类版（多一个 `tail`），除类别表与权重外与 6 类版一致。

```
python pointcloud_inference_server.py \
    --model /path/to/model_best.pth \
    --pointcept-root /path/to/Pointcept \
    --port 9008
```

## 与 WebUI 后端（agent）的关系

WebUI 数据集页的后端**已经切到本目录的 `dataset_admin/`**（合账：一个根、一处真相）。

链路：

```
浏览器 → GridStarAgent 提供的 /ui/ 页面
        → GET /dataset-service 问「数据集后端在哪」（读 res/inference_server.ini 的 DatasetAdminUrl）
        → 直连 http://<服务器>:9012/…（本目录的 dataset_admin）
```

小模型管理页同理（训练提交走 HTTP 入口）：

```
浏览器 → GET /training-service 问「训练后端在哪」（读 res/inference_server.ini 的 TrainingUrl）
        → 直连 http://<服务器>:9013/…（本目录 training_service 的 --http-port）
```

- 地址只留一个出处：`res/inference_server.ini` 的 `DatasetAdminUrl`，**与 C++ 侧共用同一份配置**。
- agent 侧仍保留一份 `/datasets`、`/domains` 路由（管客户端本地盘），
  **`DatasetAdminUrl` 留空时前端回退到它**（本机开发用）。
- 目录约定两边一致：

```
<数据集根>/<业务>/<领域>/<分类>/<数据集>/<版本>/{manifest.json, samples/*.npz, raw/*}
```

- 服务器侧根由 `dataset_admin/paths.py` 的 `GRIDSTAR_DATASETS_ROOT` 决定
  （默认 `/mnt/51T/tangwenzong/datasets`），**必须与 `dataset_manager_server.py` 的 `--root` 同一个目录**。
- 样本文件形状统一为 `samples/*.npz`，即 `pgd_to_training_sample.py` 的产出。

> 领域注册表 `domains.json` 就放在数据集根下，**跟着数据集目录一起搬**即可保留
> 「领域 → 数据」的对应关系。

## 部署

本目录代码拷到服务器后，按各服务的启动参数运行即可：

```
/mnt/51T/tangwenzong/code/GridStarAgent/server/…
```

各服务只依赖 Python 标准库（推理服务另需 torch / pointcept，转换器需 numpy）。

## 运行环境

| 服务 | 第三方依赖 | 建议环境 |
|---|---|---|
| `dataset/dataset_manager_server.py` | 无（纯标准库） | 任意 Python 3.9+ |
| `dataset/pgd_to_training_sample.py` | numpy | 任意（含 numpy） |
| `dataset_admin/app.py` | 无（纯标准库） | 任意 Python 3.9+ |
| `training/training_service.py` | 无（纯标准库） | 任意 Python 3.9+ |
| `inference/pointcloud_inference_server*.py` | torch + pointcept | 训练/推理 conda 环境（如 `infer`） |

**推荐直接复用服务器上现有的训练环境**（如 `/mnt/51T/anaconda3/envs/infer`），
不必新建虚拟环境：推理服务本来就要它，其余服务依赖更轻，用它绰绰有余。

```bash
INFER=/mnt/51T/anaconda3/envs/infer/bin/python
SRV=/mnt/51T/tangwenzong/code/GridStarAgent/server

# 验证环境就绪
$INFER -c "import numpy, torch; print(numpy.__version__, torch.__version__)"

# 数据集仓库服务
$INFER $SRV/dataset/dataset_manager_server.py --root /mnt/51T/tangwenzong/datasets --port 9010

# 数据集管理服务（WebUI 用；纯标准库，--root 必须与上面同一目录）
GRIDSTAR_DATASETS_ROOT=/mnt/51T/tangwenzong/datasets \
$INFER $SRV/dataset_admin/app.py --host 0.0.0.0 --port 9012

# 训练编排服务（--http-port 给 WebUI 直连；TCP 9011 与 HTTP 9013 并存）
$INFER $SRV/training/training_service.py \
    --workspace /mnt/51T/tangwenzong/gridstar_training \
    --train-root /mnt/51T/wangshajie/PointTransformer/4PT_train_7class \
    --datasets-root /mnt/51T/tangwenzong/datasets \
    --port 9011 --http-port 9013

# 推理服务（PointOps 需在本机编过）
$INFER $SRV/inference/pointcloud_inference_server_7class.py \
    --model /path/to/model_best.pth --pointcept-root /path/to/Pointcept --port 9009
```

若确需隔离，可用轻量 venv（推理服务仍需 `infer`）：

```bash
python3.10 -m venv /mnt/51T/tangwenzong/venvs/gridstar-server
/mnt/51T/tangwenzong/venvs/gridstar-server/bin/pip install -r $SRV/requirements.txt
```
