# 空天飞机外场、边界条件、质量检查与输出

空天飞机专用外场生成、边界条件设置、质量检查与保存导出规格（文档模块六 + 模块七）。

## §1 场景分类（文档 6.1）

4 种场景（全模/半模 × 外场存在/不存在）：

| 场景 | 条件 | 处理 |
|:--:|------|------|
| 1 | **存在外场面 + 全模** | 外场网格面 → 外场属性；物面 → 物面属性 |
| 2 | **存在外场面 + 半模** | 外场网格面 → 外场属性；物面 → 物面属性；半模面 → 对称属性 |
| 3 | **不存在外场 + 全模** | 先通过**体创建**生成外场 |
| 4 | **不存在外场 + 半模** | **① 设置半模边界线（`FinalizeHalfModel()`）→ ② 体创建生成外场（`UGBlockCreate`）→ ③ 空间网格** |

### §1.1 半模边界线设置（场景 4 必经步骤）

🔴 **半模场景进入体创建前必须调用 `FinalizeHalfModel()`**，否则 `UGBlockCreate` 找不到半模边界线而失败。

**工具（✅ 已实现，无入参）**：

```
FinalizeHalfModel()
```

**调用时机**：各向异性处理（`AerospacePlaneAnisoProcessAnisotropy()`）完成之后、体创建（`UGBlockCreate`）之前。

## §2 外场生成规则（文档 6.2）

- **外场大小**：由**马赫数**确定：
  - **0 – 1 马赫**：**20 × 模型特征长度**，外场形状一般**球形**
  - **大于 1 马赫**：**10 × 特征长度**，外场形状一般**球形**
- 文档原文注记：**外场大小 60**（⚠️ 待确认：为示例值还是固定上限，实现时经用户确认）
- **特征长度**：**后端内置固定值**（基准 MAC = 20 m，与表面网格口径一致），**无需 Agent 侧获取或测量**。详见 `aerospace-plane-mesh-parameters.md` §1。

### 执行步骤

1. **查默认参数**：调用 `GetCreateBlockDefaultParam()`（`query` 组），记返回的默认 `geoParam`（4 浮点：长度/半径/短轴/长轴）、`chooseParam`（默认 `"0,0,0"`），`centerCoor`，`meshSize`。
2. **按 §2 规则定实际 geoParam**：外场大小按马赫数取 **20× 或 10× 特征长度**；球形外场 `chooseParam` 第 3 位 = `0`（球形）；`chooseParam` 前两位保持默认 `0,0`（头部方向 +X、外场类型）。
3. **等比缩放 `meshSizeOrDimension`**：缩放系数 = 实际外场尺寸 / 默认 `geoParam` 第一位的值；`meshSizeOrDimension` = 默认 `meshSize` × 缩放系数。`meshType` = `0`（给定尺寸）。
4. **调 `UGBlockCreate`**：`UGBlockCreate(geoParam, chooseParam, centerCoor, meshType=0, meshSizeOrDimension)`（`generation` 组，默认启用）。

### 工具

| 工具 | 用途 | 类型 |
|------|------|------|
| ⚠️ `CreateAerospacePlaneFarFieldBlock()` | 空天飞机一键体块 + 外场 | [占位 — 后续实现] |
| `GetCreateBlockDefaultParam()` | 取体创建默认 geoParam / meshSize | [复用] |
| `UGBlockCreate(geoParam, chooseParam, centerCoor, meshType, meshSizeOrDimension)` | 通用体创建 | [复用] |
| `GetAllObjectByType(23)` | 体创建后查所有体块 | [复用] |

**`UGBlockCreate` 参数说明**：
| 参数 | 说明 |
|------|------|
| `geoParam` | 4 个浮点字符串：长度、半径、短轴、长轴，如 `"121.1,5.1,6.5,5.4"`。第一位按 §2 规则缩放 |
| `chooseParam` | 3 个整型字符串：头部方向(0=+X,1=-X,2=+Y,3=-Y,4=+Z,5=-Z)、体类型(0=外场,1=加密区域)、外场形状(0=球形,1=立方体,2=圆柱,3=弓形)。球形外场 → `"0,0,0"` |
| `centerCoor` | 中心点坐标，如 `"5,6,7"`。取 `GetCreateBlockDefaultParam` 返回值 |
| `meshType` | `0`=给定尺寸，`meshSizeOrDimension` 为网格尺寸；`1`=期望点数 |
| `meshSizeOrDimension` | 网格尺寸（meshType=0）或期望点数（meshType=1）。按缩放系数等比调整 |

> 体创建失败 → 排查手册（后续补充）。

## §3 边界条件设置（文档 7.4）

🔴 **分组纪律**：
1. **分部件的每个部件创建一个分组**（11 组部件逐组设 BC）
2. **外场一个分组**
3. **如果有对称面，对称面一个分组**

🔴 **铺底纪律（同飞机/导弹规范）**：首次铺底必须统一置 `-10`（无 BC），严禁在铺底阶段写入实际属性值；实际属性只能在铺底完成后、按用户明确要求逐组设置。

| 部位 | 属性 |
|------|------|
| 物面（11 组部件） | 粘性固壁（无滑移绝热壁面） |
| 外场 | 远场 |
| 对称面（如有） | 对称 |

### 工具

| 工具 | 用途 | 类型 |
|------|------|------|
| `GetAllBorderConditionGroups()` | 查询当前所有 BC 分组信息 | [复用] |
| `BorderConditionAddGroup(name, groupID, colorNumber)` | 新建边界条件组 | [复用] |
| `BorderConditionSaveDataToDomain(domainIDs, name, groupID, property)` | 将 BC 组属性设置到网格面 | [复用] |
| `BorderConditioConfigProperty(name, property, groupID, number)` | 设置/修改 BC 组属性 | [复用] |
| `GetAllSpitAssemblyGroupProperty()` | 按组名取分部件网格面 ID（`domain[].ids`） | [复用] |

### 参数说明

| 参数 | 说明 |
|------|------|
| `name` | BC 组名，使用实际分组名（🔴 英文，如 `"forebodyUpper"`/`"wingUpper"`/`"外场"` 等；11 组映射见 `aerospace-plane-segmentation.md`） |
| `groupID` | 从 100 开始递增，每组 +1（100, 101, …） |
| `colorNumber` | 按分组顺序循环取 0–5 |
| `domainIDs` | 逗号分隔的网格面 ID 串，如 `"4,31,55"`。通过 `GetAllSpitAssemblyGroupProperty()` 按组名取 `domain[].ids` 拼接。🔴 **一次查询拿全全部分组 ID 并缓存到事实卡**，后续逐组设 BC 时直接取缓存 |
| `property` | 首次铺底 **必须为 `-10`**（无 BC）；实际属性：**4=粘性固壁、7=远场、8=对称**（按用户明确要求逐组设） |
| `number` | `BorderConditioConfigProperty` 修改第几个参数：1=name, 2=property, 3=groupID |

### 执行步骤

1. **铺底**（全部组写入 `-10`）：逐组 `BorderConditionAddGroup` + `BorderConditionSaveDataToDomain(domainIDs=..., name=..., groupID=100/101/..., property=-10)`
2. **属性设置闸门**：铺底完成后**即停**——实际属性（4/7/8）只能在铺底完成后、**按用户明确要求**通过 `BorderConditioConfigProperty(number=2)` 逐组编辑后才写入。用户未明确要求前不得自行写入任何实际属性值。
3. 属性映射参考（**仅参考，非自动执行指令**）：物面→粘性固壁(4)、外场→远场(7)、对称面→对称(8)。

## §4 质量检查（文档 7.1 / 7.2）

🔴 **空天飞机面网格 + 体网格都查**（区别于导弹/滑翔体的"只查面网格"）。

### 4.1 面网格质量检查（文档 7.1）

| 指标 | 工具参数 | 合格标准 | 处理规则 |
|---|---|---|---|
| 最小角 | `ExamineDomain(examType="MinmumAngle", ids=...)` | > 10° | 若 < 10°，查看出现位置。模型特征导致可不处理；各向异性单元处不纳入判断 |

- `ids` **必须传实际网格面 ID**（`GetAllObjectByType(6)` 的 `info` 拼接，如 `"1,2,3"`）；传空串返回 `"false"`。

### 4.2 体网格质量检查（文档 7.2）

| 指标 | 工具参数 | 合格标准 | 处理规则 |
|---|---|---|---|
| 最大角 | `ExamineBlock(examType="ExamineMaximumIncludeAngle", ids=...)` | ≤ 178° | 存在 > 178° 单元时输出数量；🔴 **严格禁止 179.9° 单元**。⚠️ **注意**：`ExamineBlock(MaximumIncludeAngle)` 对整套体网格执行时可能**后端无响应挂死**（导弹流程 4 次实跑均卡住），建议传具体块 ID 试单块而非全量，如挂死需用户手动停止 |

- `ids`：选择的网格块 ID（`GetAllObjectByType(23)` 的 `info`），可为空串查全量。

## §5 输出规范（文档 7.5）

| 项目 | 规范 |
|------|------|
| **保存工程** | `SaveSpdFile(filename)` — 名字默认模型名，路径默认模型路径 |
| **网格导出** | `ExportGrid(outType, objType, name, outIDs, dataType, precision, unit)` — 名字/路径默认为模型名字/模型路径 |

### 工具参数

| 参数 | 说明 |
|------|------|
| `outType` | 🔴 合法值：`"CGNS_3.21"` / `"CGNS_2.54"` / `"Gridgen"` / `"Plot3D"`。**文档指定 cmgs 格式不在 Schema 枚举中**，默认改用 `"CGNS_3.21"`；用户要求 cmgs 时提示格式不支持并等待确认 |
| `objType` | `"Connector"` 网格线 / `"Domain"` 网格面 / `"Block"` 网格块 |
| `name` | 导出文件名 |
| `outIDs` | 导出网格对象 ID 串，如 `"5,6,7"` |
| `dataType` | 0=二进制 1=十进制 2=无格式（CGNS 下取默认值） |
| `precision` | 0=单精度 1=双精度（CGNS 下取默认值） |
| `unit` | 0=不转换 1=米 2=毫米 3=英寸（CGNS 下取默认值） |

> ⚠️ 无体网格块（外场创建被阻塞）时不要尝试导出 `"Block"`，如实报告"无体网格可导出"。

## 前置条件

1. 空间网格已生成（`aerospace-plane-volume-mesh.md`）
2. 各向异性（阶段 5，一键式 `AerospacePlaneAnisoProcessAnisotropy()`）已完成或显式 `skipped`（须在 `note` 说明原因）
3. 边界条件设置前分组完整（每部件一组 + 外场一组 + 对称面一组如有）
4. 🔴 **无需**任何尺寸接口前置（特征长度等为后端内置固定值）
