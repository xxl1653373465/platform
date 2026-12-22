# 飞机点云六类语义分割模型完整训练说明

## 1. 训练目标

本发布包用于从头复现最终飞机六类点云语义分割模型，完整训练顺序固定为：

1. 使用 603 个原生 2048 点模型和 149 个 BRep 8192 点模型进行 Sonata 自监督预训练。
2. 获取 Sonata 预训练输出 `epoch_100.pth`。
3. 使用该权重初始化 PTV3 编码器。
4. 使用 752 个已人工修正的 2048 点六类标注模型进行监督训练。
5. 根据固定测试集评估并生成最终 `model_best.pth`。

### 1.1 数据集形成过程

本模型不是直接使用未经检查的自动标注数据训练，而是在上一代PTV3初步实现六类分割后，进一步完成数据扩充、伪标签生成和人工质量控制。

原生点云部分最终保留603个2048点模型。其中包含主要常规构型样本，以及为提高泛化能力保留的27个可用非常规构型样本。全部模型的逐点六类标签均经过人工检查和修正；一个形状异常样本在最终汇总前被排除，因此原生监督样本数由604变为603。

BRep扩充部分经过多轮几何完整性和构型适用性筛选，最终保留149个模型，并形成两种用途不同的数据：

- Sonata使用的BRep数据：从原始BRep表面采样16384点，完成方向语义统一和归一化后，通过最远点采样FPS降至8192点，以提高覆盖均匀性。
- PTV3使用的BRep数据：从较密的8192点云通过FPS得到2048点云，先由上一代PTV3生成六类伪标签，再由人工逐点修正，最终成为可靠监督标签。

因此，Sonata阶段的752个样本不要求语义标签，而PTV3阶段的752个样本全部具有经过检查的六类逐点标签。两阶段样本数量相同，但BRep侧使用的点密度和监督信息不同。

### 1.2 Sonata与PTV3的分工

Sonata负责自监督几何表征预训练。它只读取点坐标和法向量，不读取六类语义标签，通过全局视图、局部视图和掩码学习建立对飞机整体结构及局部部件几何的表征能力。该阶段输出的`epoch_100.pth`不是最终六类分割模型，而是PTV3编码器的初始化权重。

PTV3负责六类监督语义分割。训练时将Sonata学生模型的骨干网络参数映射到PTV3编码器，再使用752个2048点标注模型联合训练编码器和六类分割头。编码器没有被冻结，因此PTV3阶段会在保留Sonata几何先验的同时，继续针对机头、机身、垂尾、平尾、主翼和发动机六类语义进行优化。

### 1.3 训练产物

本发布包的最终训练产物为六类点云语义分割权重`model_best.pth`，供后续推理程序加载使用。本文只讨论该模型的数据构建、训练和评估过程；第9节的mIoU、mAcc和allAcc均为固定点云测试集上的模型指标。


## 2. 六类标签

标签编号同时记录在根目录的 `label_id_map.txt`：

| 标签 ID | 英文名称 | 中文含义 |
| --- | --- | --- |
| 0 | nose | 机头 |
| 1 | fuselage | 机身 |
| 2 | vertical_tail | 垂直尾翼 |
| 3 | horizontal_tail | 水平尾翼 |
| 4 | main_wing | 主机翼 |
| 5 | engine | 发动机 |

## 3. 发布包结构

```text
airplane_sixclass_training_release/
  Pointcept/                         修改后的 Pointcept 与 Sonata 训练源码
    configs/_base_/                 公共运行配置
    configs/sonata/                 Sonata_8192 配置
    configs/airplane/               合并后的 PTV3-752 配置
    libs/pointops/                   PointOps CUDA 扩展源码
    pointcept/                       模型、数据集、训练器和变换代码
    tools/train.py                   统一训练入口
  data/
    sonata_8192/models/
      native_2048/                   603 个原生 2048 点 NPZ
      brep_8192/                     149 个 BRep 8192 点 NPZ
    ptv3_752/
      train/                         602 个训练模型
      test/                          150 个验证和精确测试模型
    splits/                          固定划分及随机种子记录
  environment/requirements.txt      Python 依赖
  scripts/setup_environment.sh      创建训练环境
  scripts/check_dependencies.py     环境检查
  scripts/verify_release.py         训练前文件与数据完整性检查
  scripts/compile_pointops_linux.sh  Linux/CUDA 下编译 PointOps
  scripts/train_sonata8192_8gpu.sh   Sonata 八卡正式训练
  scripts/train_ptv3_752_8gpu.sh     PTV3 八卡正式训练
  scripts/prepare_ptv3_dataset.py    从修正后的 NPZ 重新整理监督数据
  label_id_map.txt                   标签编号说明
  README.md                          本文档
```

## 4. 已验证训练环境

最终训练曾在 Linux、Slurm 和 8 张 Tesla V100-SXM2-32GB 上完成，关键软件环境为：

- Python 3.10
- PyTorch 2.5.0+cu124
- CUDA 12.x 模块
- GCC 12.2.0
- NumPy 1.26.4
- 几何输入为 6 通道，即三维坐标加三维法向量
- PointOps 必须在目标 Linux 机器上重新编译

脚本中的集群默认模块为：

```bash
module load compilers/gcc/v12.2.0
module load gpu/cuda/v12
```

如果目标集群的模块名称、分区名称或 CUDA 路径不同，应只修改 `scripts/` 下对应参数，不应修改模型结构和训练超参数。

## 5. 创建环境

进入发布包根目录，在能够访问 Python 软件源和 PyTorch 软件源的 Linux 节点运行：

```bash
cd /path/to/airplane_sixclass_training_release
bash scripts/setup_environment.sh
```

默认虚拟环境建立在：

```text
airplane_sixclass_training_release/venv
```

如果已有符合要求的环境，可通过 `VENV` 指定：

```bash
VENV=/path/to/existing/venv bash scripts/setup_environment.sh
```

若系统的 Python 3.10 命令名不是 `python3.10`，可同时指定 `PYTHON_BIN`：

```bash
PYTHON_BIN=/path/to/python3.10 bash scripts/setup_environment.sh
```

安装完成后可再次检查依赖：

```bash
source venv/bin/activate
python scripts/check_dependencies.py
```

随后在正式训练前检查发布包和两阶段数据：

```bash
python scripts/verify_release.py
```

只有看到 `Release verification passed.` 后，才应继续编译PointOps并提交训练。

## 6. 编译 PointOps

PointOps 包含 CUDA 扩展，不能直接使用 Windows 生成的 `.pyd`，也不能跨 Linux 环境复制既有二进制文件。应在目标训练环境中重新编译：

```bash
cd /path/to/airplane_sixclass_training_release
bash scripts/compile_pointops_linux.sh
```

V100 的默认 CUDA 架构为 `7.0`。编译脚本会设置 `TORCH_CUDA_ARCH_LIST=7.0`，并在完成后执行 `import pointops` 检查。

## 7. 第一阶段：Sonata_8192 自监督预训练

### 7.1 数据组成

Sonata 使用两个子集组成一个无监督联合数据集：

- `native_2048`：603 个经过人工修正的原生飞机点云，每个模型 2048 点。
- `brep_8192`：149 个 BRep 模型，先采样 16384 点，再经过方向归一化和 FPS 得到 8192 点。

Sonata 阶段只读取 `points` 和 `normals`，不使用六类标签。自定义读取器位于：

```text
Pointcept/pointcept/datasets/sonata_airplane_npz.py
```

其输出为 6 通道几何输入，不加入全零颜色通道。

### 7.2 正式提交

在发布包根目录运行：

```bash
mkdir -p logs
sbatch scripts/train_sonata8192_8gpu.sh
```

正式参数包括：

- 8 张 GPU
- Pointcept 总 `batch_size=8`，即每卡 1 个样本
- `gradient_accumulation_steps=2`
- 有效批量约为 16
- `num_worker=16`
- 混合精度训练
- 6 通道坐标与法向量输入
- `enable_flash=False`
- AdamW 与 OneCycleLR 余弦退火

在本项目的 Pointcept 训练器中，配置的总数据循环与评估周期会折算为100个调度轮次。最终阶段权重应位于：

```text
Pointcept/exp/sonata/pretrain-sonata-airplane-sonata8192-v1m1-8gpu/model/epoch_100.pth
```

训练日志主要写入：

```text
logs/sonata8192.<JOBID>.err
```

可使用以下命令查看：

```bash
tail -f logs/sonata8192.<JOBID>.err
```

只有确认 `epoch_100.pth` 已生成后，才能进入 PTV3 阶段。

## 8. 第二阶段：PTV3 六类监督训练

### 8.1 数据组成与固定划分

PTV3 使用752个统一为2048点且带六类人工修正标签的模型：

- 603 个原生点云模型。
- 149 个 BRep 派生点云模型。
- 602 个训练样本。
- 150 个验证和精确测试样本。

每个 Pointcept 样本目录包含：

```text
coord.npy       2048 x 3 坐标
normal.npy      2048 x 3 法向量
segment.npy     2048 个六类标签
instance.npy    2048 个实例或面索引
```

确切划分保存在 `data/splits/`，复现时不得重新随机划分。

### 8.2 合并后的配置

PTV3 最终配置为：

```text
Pointcept/configs/airplane/semseg-sonata-v1m1-airplane-sixclass-752-corrected.py
```

该文件已经把原603基础配置与752数据覆盖配置合并，直接包含：

- PTV3 模型结构
- 六类分割头
- CrossEntropy 与 Lovasz 联合损失
- AdamW 和 OneCycleLR
- 300轮训练与每10轮评估
- 数据增强和单位球归一化
- Sonata 学生编码器权重映射规则
- 验证、保存和精确评估钩子

它不再依赖任何文件名包含603的父配置。

### 8.3 正式提交

确认 Sonata 权重存在后，在发布包根目录运行：

```bash
mkdir -p logs
sbatch scripts/train_ptv3_752_8gpu.sh
```

脚本会自动读取上一阶段的：

```text
Pointcept/exp/sonata/pretrain-sonata-airplane-sonata8192-v1m1-8gpu/model/epoch_100.pth
```

并通过 `CheckpointLoader` 只把 Sonata 学生模型的骨干网络参数映射到 PTV3 编码器，然后开始六类监督训练。

主要训练参数为：

- 300轮训练
- 每10轮验证一次
- 8张GPU
- 总批量8，即每卡批量1
- 梯度累积2次
- AdamW，基础学习率0.002
- 编码器块学习率0.0002
- CrossEntropy和Lovasz联合损失
- 训练输入为坐标与法向量6通道

训练日志主要位于：

```text
logs/ptv3_sonata8192_752.<JOBID>.err
```

最终模型位于：

```text
Pointcept/exp/airplane/semseg-sonata8192-v1m1-sixclass-752-8gpu/model/model_best.pth
```

## 9. 预期评估结果

最终模型在固定150模型测试集上的精确评估结果为：

| 指标 | 数值 |
| --- | ---: |
| mIoU | 0.9667 |
| mAcc | 0.9837 |
| allAcc | 0.9861 |

各类 IoU：

| 类别 | IoU |
| --- | ---: |
| nose | 0.9779 |
| fuselage | 0.9772 |
| vertical_tail | 0.9423 |
| horizontal_tail | 0.9705 |
| main_wing | 0.9745 |
| engine | 0.9582 |

不同GPU驱动、随机性和底层算子可能造成轻微数值波动，但数据划分、训练参数和模型结构不变时，结果应处于相近范围。

## 10. 数据重新整理脚本

发布包已经包含可直接训练的 `data/ptv3_752`，正常复现无需重新生成。若需要从603个原生修正NPZ和149个BRep修正NPZ重新构建，可运行：

```bash
python scripts/prepare_ptv3_dataset.py \
  --native-root /path/to/native_603_npz \
  --brep-root /path/to/brep_149_npz
```

该脚本会重建 `data/merged_752_corrected`、`data/splits` 和 `data/ptv3_752`。运行前应备份已有目录，因为目标目录会被重新创建。

## 11. 路径和集群参数覆盖

所有正式脚本默认根据自身位置寻找发布包根目录，不含原开发机器的绝对路径。必要时可使用环境变量覆盖：

```bash
ROOT=/new/release/path \
VENV=/new/venv/path \
sbatch scripts/train_sonata8192_8gpu.sh
```

PTV3 脚本还支持覆盖 `DATA_ROOT`、`SONATA_WEIGHT` 和 `SAVE_PATH`，但完整标准复现应优先使用默认目录结构。
