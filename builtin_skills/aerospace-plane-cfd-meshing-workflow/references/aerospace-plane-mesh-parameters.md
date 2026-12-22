# 空天飞机网格参数设置

空天飞机专用网格参数体系（文档模块二 + 模块三）。

> 🔴 **尺寸全部为后端内置固定值**：空天飞机专用表面网格一站式工具 `AerospacePlaneSurfMeshGenerate()` **已实现**，全部部件尺寸口径内置在后端，**无任何入参、无任何前置尺寸接口**。Agent 侧**不查询尺寸、不计算尺寸、不测量尺寸**。

## §1 几何参数（后端内置，Agent 侧不获取）

### 1.1 基准尺寸口径

- **基准**：平均气动弦长（MAC）= **20 m**（后端内置固定值，单位 **m**）
- 🔴 **不设"几何参数获取"阶段**：不存在"用户输入 > AI 测量 > 文档默认"的取值链——尺寸一律由后端内置，Agent 侧不参与取值。
- ⚠️ `GetAerospacePlaneDimensions` 接口**虽在工具列表中注册，但本流程不调用**（见 §1.3）。工具列表里见到它时忽略即可。

### 1.2 各档尺寸（后端内置换算结果，仅供人工核对）

| 档 | 部件 | 目标尺寸 | 最小尺寸 | 曲率自适应角 |
|:--:|------|---------|---------|---------|
| a | 机头 | 1% × MAC = **0.2 m** | 目标 × 1/10 = 0.02 | 10° |
| b | 机翼 | 0.5% × MAC = **0.1 m** | 目标 × 1/10 = 0.01 | 10° |
| c | 进气道 | 0.25% × MAC = **0.05 m** | 目标 × 1/10 = 0.005 | 10° |
| d | 立尾 | 0.5% × MAC = **0.1 m** | 目标 × 1/10 = 0.01 | 10° |

> 🔴 **上表是后端内置值的说明性对照**，供人工核对工具行为，**不是让 Agent 侧据此传参**——`AerospacePlaneSurfMeshGenerate()` 无入参，换算在后端完成。
>
> 🔴 **单位口径**：一律 **m**，不得混用 mm 口径（与导弹流程不同）。

### 1.3 尺寸查询接口（⛔ 本流程不再使用）

> ⛔ **`GetAerospacePlaneDimensions()` — 本流程已取消该步骤。**
>
> 原因：表面网格与各向异性的全部尺寸口径**已内置在后端固定值**中（表面网格见 §1.1；各向异性内置参数见 `aerospace-plane-anisotropic-mesh.md`），**不读 `SPIDER::Data`、无前置尺寸依赖**。因此本流程**不调用**该接口，也不存在"必须先跑尺寸接口才有值"的前置关系。
>
> ⚠️ 该接口在 MCP 工具列表中仍为**占位注册**（后端尚未实现，调用返回 error）。无论后端是否实现，本流程都**不调用、不等待、不重试**。

## §2 表面网格参数体系（文档模块三）

### 2.1 全局设置（文档 3.1）

- **表面网格生成**：所有数模生成表面网格（**含**半模 `symme` 临时面，见 §2.2 尾注）
- **全局尺寸**：后端内置固定值，**Agent 侧不传参**

### 2.2 部件名称匹配与尺寸档（🔴 后端内置，Agent 侧无需执行）

`AerospacePlaneSurfMeshGenerate()` 在后端按 **分组名关键词**匹配取档：

| 部件档 | 适用分组（名称匹配） | 目标尺寸 | 最小尺寸 | 曲率自适应角 |
|:--:|------|---------|---------|---------|
| **a** | 所有带"**机头**" / `forebody` 的名称（上机头 `forebodyUpper`、下机头 `forebodyLower`） | 1% × MAC（0.2 m） | 目标尺寸 × 1/10 | 10° |
| **b** | 所有带"**机翼**" / `wing` 的名称（上机翼 `wingUpper`、下机翼 `wingLower`、机翼翼稍 `wingTip`） | 0.5% × MAC（0.1 m） | 目标尺寸 × 1/10 | 10° |
| **c** | 所有带"**进气道**" / `inlet` 的名称（进气道里 `inletInner`、进气道外 `inletOutter`、进气道唇口 `inletLip`、进气道出口倒圆 `inletHole`） | 0.25% × MAC（0.05 m） | 目标尺寸 × 1/10 | 10° |
| **d** | 所有带"**立尾**" / `tailfin` 的名称（立尾翼面 `tailfinSide`、立尾翼稍 `tailfinTip`） | 0.5% × MAC（0.1 m） | 目标尺寸 × 1/10 | 10° |

> 🔴 **名称匹配优先级**：一个分组名同时命中多个关键词时按 **机头(forebody) → 进气道(inlet) → 立尾(tailfin) → 机翼(wing)** 先命中先得（如 `立尾翼面` 同时含"立尾"与"翼"，取 **d 档**；英文实际分组名关键词唯一，无歧义）。详见 `aerospace-plane-segmentation.md`。
>
> 🔴 **全局兜底尺寸**：未落入任何部件档的面按**机头档（0.2 m，本机型最粗档）**生成。
>
> 🔴 **半模 `symme` 组【参与】表面网格生成**：取机头档尺寸作**临时面**，供各向异性处理识别"与对称面相连"的线族（机头其他线 / 机翼对称面线 / 机翼后缘相邻线…）；其网格由各向异性处理的 step7（`DeleteSymmetryMesh`）在使用后删除。**表面网格阶段不得手动排除或删除 `symme`**。

### 2.3 符号说明

| 符号 | 含义 | 来源 |
|------|------|------|
| MAC | 平均气动弦长 | **后端内置固定值 20 m** |
| a / b / c / d | 机头 / 机翼 / 进气道 / 立尾 尺寸档 | 后端内置换算，见 §2.2 |

## 表面网格接口（✅ 已实现）

```
AerospacePlaneSurfMeshGenerate()
```

- **定位**：空天飞机构型面网格一站式入口，**无入参**。
- **内部两步**（对标 `MissileSurfMeshGenerate`）：
  1. `UGSur` 表面网格生成——按 `SPIDER::Data` 分组名匹配 a/b/c/d 档尺寸
  2. `DomainAPI::MergeEdges` **网格线合并（碎线合并）**
- 🔴 **碎线合并已内置在本工具中**（对标导弹一站式口径），因此**不再有独立的"碎面合并"必经阶段**。
- **返回契约**：成功返回 `"true"`；失败返回 `error`。返回 `"true"` 即视为该阶段结束，**不做返回后核验**。

### 执行步骤

1. 确认分组已就绪（`GetAllSpitAssemblyGroupProperty` 可查到 11 组；半模含 `symme` 共 12 组）。
2. 调用 `AerospacePlaneSurfMeshGenerate()`（无参）。
3. 返回 `"true"` → 进入阶段 5（各向异性）。

> 🔴 **不做**：不调用 `GetAerospacePlaneDimensions`，不在 Agent 侧计算 `0.01 × MAC` 等式，不逐组调 `GenerateSurMeshBySpitAssemblyGroupProperty`。这些都是**后端内置逻辑**。

### 回退路径（⚠️ 仅当专属工具缺失/报错时）

若实时工具列表中**没有** `AerospacePlaneSurfMeshGenerate`，或调用返回 `error`（后端未部署时才会发生）：

1. `GetGenerateSurMeshDefaultParam()` 取默认 `targetSize` / `minSize` / `adaptAngle`
2. `GetAllSpitAssemblyGroupProperty()` 取各分组 `domain[].ids` 与当前 `groupProperty`
3. 按 §2.2 表（MAC = 20 m）算出各档尺寸，逐组调 `GenerateSurMeshBySpitAssemblyGroupProperty(ids, targetSize, minSize, adaptAngle, way, groupProperty)`
4. **碎线合并需另行处理**：对 `inletLip` / `inletHole` 调 `UGSurfaceProcessing(edgeIDs, type=-1, tolerance, minLenth)`（`edgeIDs` 取该组 `line[].ids` 超边 ID）

> 🔴 **groupProperty 修改纪律**：与导弹流程一致（见 `missile-surface-mesh.md`）。修改前必须先 `GetAllSpitAssemblyGroupProperty` 取当前值，仅改 `targetSize`/`minSize`/`angle` 三个字段，不改 `groupName`/`ids`/其他字段。
>
> 🔴 回退路径**仅限专属工具不可用时**启用，且须在 `note` 中记录原因。

## 工具

| 工具 | 用途 | 类型 |
|------|------|------|
| ✅ `AerospacePlaneSurfMeshGenerate` | **空天飞机表面网格一站式** | 空天飞机专用 |
| `UGSur` | 全局表面网格（回退路径） | [复用] |
| `GetGenerateSurMeshDefaultParam` | 获取默认参数（回退路径） | [复用] |
| `GenerateSurMeshBySpitAssemblyGroupProperty` | 按部件组生成表面网格（回退路径） | [复用] |
| `UGSurfaceProcessing` | 碎线合并（回退路径 / 故障排查） | [复用] |
| ⚠️ `GetAerospacePlaneDimensions` | 尺寸查询（**占位；且本流程不调用**） | 空天飞机专用 |

## 前置条件

1. 🔴 **水密性处理已完成**（自由边检查通过，或自由边全部位于半模线）——**不可跳过，除非用户明确指定了起点**。Agent 自行探测到"模型已导入/已有分组"**不算**已做水密性，见 `aerospace-plane-cad-to-surface-mesh.md` §2 首注与 SKILL.md 硬闸门 §2。
2. 空天飞机部件分组已完成（`GetAllSpitAssemblyGroupProperty` 可验证；`ClassifyAerospacePlane` 已实现，后端返回写死的手工分组表）
3. ~~几何参数已由用户提供或从模型测量获取（MAC 等）~~ → 🔴 **已取消**：尺寸为后端内置固定值，无此前置
4. ~~碎面合并已完成~~ → 🔴 **已取消**：碎线合并由 `AerospacePlaneSurfMeshGenerate` 内部完成，无此前置
5. 上述任一条件不满足时停止
