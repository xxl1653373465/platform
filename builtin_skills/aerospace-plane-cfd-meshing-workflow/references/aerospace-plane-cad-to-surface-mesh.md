# 空天飞机 CAD 导入 → 表面网格生成

空天飞机专用 CAD 导入到表面网格生成全流程参数及执行步骤。

## §1. 导入 CAD

1. 获取 CAD 文件路径。
2. 从实时工具列表定位 CAD 导入工具，通常为 `ImportCADFile`。
3. 根据 Schema 获取角度、目标尺寸、最小尺寸、单位和追加方式等参数。
4. 🔴 **单位设置（文档 1.1）**：**单位选择通常选 `m`（米）**；其余参数保持默认。与导弹流程（unit=1 表示 mm）不同，不得沿用 mm 口径。
5. 手动模式使用基础 `tool_params` 协议确认参数；自动模式使用已知值或默认值直接执行。
6. 等待工具返回；只有明确成功后才进入下一阶段。
7. 导入成功后，标记 `import` 阶段为 `done`、下一阶段为 `in_progress`，并提供当前可用路径：水密性处理、部件分割。🔴 **水密性处理是默认必经路径**（仅当用户明确指定了起点时才可跳过，见 §2 首注与 SKILL.md 硬闸门 §2）。
8. 手动模式使用 `options` 等待用户选择路径；用户尚未选择时，不得直接调用 `UGSur` 或其他表面网格生成工具。🔴 **不得把"用户没有特别要求"理解为"可以跳过水密性"**——不特别要求即按完整链路走到水密性。
9. 自动模式根据用户原始目标选择最完整的匹配路径；目标不明确时仍使用 `options` 询问，不得擅自扩大处理范围。
10. 只有路径已经明确且完成相应前置处理后，才能进入表面网格生成阶段。

### 空天飞机模型特征检查

导入后应确认以下空天飞机典型几何特征（对应 11 组部件体系，见 `aerospace-plane-segmentation.md`）：
- 机头分**上机头 / 下机头**两组（升降体一体化布局的头部）
- 机翼分**上机翼 / 下机翼**两组，另有**机翼翼稍**
- 含**进气道**组件：进气道里、进气道外、**进气道唇口**、**进气道出口倒圆**（唇口与出口倒圆为细长矩形形状，表面网格生成时由一站式工具的碎线合并统一处理）
- **立尾**：立尾翼面、立尾翼稍


## §2 水密性处理（当前公差用0.005）

### 2.1 工具

- **`GetDealWatertightTolenrance()`** `[复用]` — 获取当前模型的默认水密性公差
- **`DealWatertight(tolenrance)`** `[复用]` — 执行水密性处理，公差用0.005

### 2.2 Agent 侧逻辑（公差默认值0.005+ ×5 递增，最多 15 次重试）

1. 取公差：**用户明确指定公差时，直接以其为准**（不再查询默认值）；未指定时调用 `GetDealWatertightTolenrance()` 获取默认公差值。当前指定公差用0.005。参数优先级为 **用户明确值 → 默认0.005**。
2. 用固定的公差0.005调用 `DealWatertight`
3. 检查返回值**内层 `result`** 判自由边（🔴 **两个字段同时返回、语义等价，取任一即可**）：
   - `free_edge_count`（数量）→ **`0` 通过**
   - `has_free_edges`（布尔）→ **`false` 通过**
   - `free_edge_pairs_in_tol` = 公差内可配对的自由边对数（参考值）
   >
   > 🔴 **陷阱：外层 `status` 恒为 `"success"`，不代表水密已通过** —— 实测仍有 2 条自由边时外层照样 `"success"`。
   > **判据只看 `result` 里的这两个字段**；🔴 **严禁用 `status` 放行**（内层 `result.status` 也恒为字符串 `"true"`，同样不能作判据）。
   >
   > 实测返回：`{"status":"success","result":{"free_edge_count":0,"free_edge_pairs_in_tol":0,"has_free_edges":false,"status":"true"}}`
4. 🔴 **仍有自由边 → 公差 ×5 重试**，回到第 2 步用新公差再调一次
5. 🔴 **终止条件（满足其一即停，禁止无限重试）**：
   - ✅ **自由边为 `0`** → 成功 → 进入下一流程
   - ✅ **自由边全部位于半模线** → 成功（半模属正常，不再重试）
   - ⛔ **重试达到 15 次**（`DealWatertight` 累计调用 ≤ **16 次** = 首次 1 次 + **最多 15 次重试**）且仍有非半模线自由边 → 停止递增
6. 🔴 **模式差异（决定"谁来兜底"）**：
   - **auto 模式 → 自动重试**：第 4 条的重试循环**全自动跑完、不打断用户**；×5 一路重试到自由边为 `0`、或达 15 次上限为止。达上限仍不过 → 向用户报告当前自由边数与所用公差
   - **manual 模式 → 停下来让用户修**：出现**非半模线自由边**且重试未能消除时，**停止本阶段，请用户手动修复模型**（缝隙 / 穿插 / 孔洞）；`options` 给出"继续 / 终止"，**用户处理完并确认"继续执行"后**才进入下一流程


## §3 分部件与碎线合并

### §3.1 分部件（⚠️ [占位 — 后续实现]）

> 空天飞机分部件工具 `ClassifyAerospacePlane` **已实现**（🔴 后端当前返回写死的手工分组表，无入参依赖）。当前阶段：
> - 分组已存在（`GetAllSpitAssemblyGroupProperty` 可查到 12 组）→ 直接进入表面网格生成；
> - 分组缺失 → 调用 `ClassifyAerospacePlane`；仍失败则由用户按 `分部件.spd` 手动划分（通用建组工具 `UGSpitAssemblyCreateNewGroup` / `UGSpitAssemblyMoveNodesToNewGroup`），或标记 `skipped` + `note`。
>
> 12 组部件体系与名称匹配优先级详见 `references/aerospace-plane-segmentation.md`。

### §3.2 碎线合并（✅ 内置在一站式工具中，**不再是必经阶段**，文档 1.4）

🔴 **本流程不设独立的碎面合并阶段**：空天飞机表面网格一站式工具 `AerospacePlaneSurfMeshGenerate()` **已实现**，其内部在表面网格生成后即调用网格线合并（`DomainAPI::DomainUtil::MergeEdges(allDoms, ...)`，作用于**本次生成的全部网格面**），进气道唇口与进气道出口倒圆的碎线合并**在生成表面网格时自动一并完成**。

**因此**：

- **正常路径**：调用 `AerospacePlaneSurfMeshGenerate()` 即完成生成 + 合并，**无需任何额外操作，也无需用户提前手动合并**。
- **按需触发**：仅当出现下列情况时才手动介入（**不是每个模型都做**）：
  - 表面网格出现**不封闭**、**网格异常偏密**，或唇口 / 出口倒圆区域网格**扭曲**；
  - 走了 §4.4 通用回退路径（回退路径不含内置合并）。

> ⚠️ 与飞机/导弹/滑翔体不同：本流程**既不要求用户事先手动合并，也不要求 Agent 主动调用合并工具**——合并已产品化进一站式工具。

- **工具**：`UGSurfaceProcessing(edgeIDs, type, tolerance, minLenth)` `[复用]` — 作用于**超边**。参数语义：`edgeIDs` = 超边 ID 串；`type` = **-1 合并 / 2 打散 / 3 删除**；`tolerance` = **面积比**；`minLenth` = **最小边长**。

**按需处理步骤**：

1. **取超边 ID**：`GetAllSpitAssemblyGroupProperty` → 找到 `inletLip`（进气道唇口）/ `inletHole`（进气道出口倒圆）分组 → 取其 `line[].ids`（**超边 ID 列表**，非空）。将 IDs 逗号拼接为 `"5,6,7"` 格式。
2. **先处理进气道唇口**：`UGSurfaceProcessing(edgeIDs=<inletLip line[].ids>, type=-1, tolerance=*, minLenth=*)`
3. **再处理进气道出口倒圆**：`UGSurfaceProcessing(edgeIDs=<inletHole line[].ids>, type=-1, tolerance=*, minLenth=*)`

> 🔴 **`line[].ids` 即超边 ID**：`GetAllSpitAssemblyGroupProperty` 返回的 `line[]` 数组承载分组边界超边 ID（与 `domain[]` 超面 ID 配套），直接拼成串传入 `edgeIDs`，不得遍历各组单独处理。`line[].ids` 为空 → 该分组无边 → `skipped` + `note`。

**修复工具清单（按决策流顺序）**：

| 顺序 | 工具 | 用途 | 关键参数 |
|---|---|---|---|
| 1 | `UGSurfaceProcessing(edgeIDs, type, tolerance, minLenth)` | **碎线合并（首选主入口）** | `type` = **-1 合并 / 2 打散 / 3 删除**；`tolerance` = 面积比；`minLenth` = 最小边长；`edgeIDs` = **超边 ID** |
| 2 | `UGDelRedundantDom(selectedID, domType, precisio, overlapRatio)` | **删重面** / topo 错误面 / 内部面 | `domType` = 1 重面 / 2 topo 错误面 / 3 内部面；`selectedID` = **超面 ID** |
| 3 | `UGDamageRepari(edgeIDs, repairPattern, fillStyle)` | **碎面修复** | `repairPattern` = **-1 合并 / 2 打散 / 3 删除**；`fillStyle` = 填充方式；`edgeIDs` = **超边 ID** |
| 4 | `AutoExtractConnector(ids)` / `ManualExtractConnector(ids, precision)` | **提取边界线** | `ids` = **超边 ID**；`precision` = 合并精度 |
| 5 | `UGRepairRedundantDom(selectedID, domType, precisio, overlapRatio)` | **修复**重面 / topo 错误面 | `domType` = 1 重面 / 2 topo 错误面 / 3 内部面 |
| 6 | `CreateCoons(ids)` | 用 **4 条边界重建一张曲面** | `ids` = **超边 ID** |
| 7 | `DeleteFC(ids, flag)` / `DeleteNbsFace(ids, flag)` | 删除数模线 / 数模面 | ⚠️ **破坏性，必须先确认工程已备份** |

> 🔴 **顺序原则**：先"**合并 / 修复**"（1–3），再考虑"**删除**"（5）；删除类操作前**必须确认已备份**。

> ⚠️ `UGSurfaceProcessing` 作用于**超边 ID**，需有效超边集合；调用失败时跳过。**跳过时必须在 `note` 中显式记录"当前模型的碎线未合并"**。

> 🔴 **合并会改动超面集合**：定位一律走 `GetAllSpitAssemblyGroupProperty` 按**组名**取 `domain[].ids`，**合并后必须重查分组**；历史面 ID 全部作废。

按部件规则（文档 1.4 + 4.4"调整前需合并碎线"）：

| 部件 | 规则 |
|------|---------|
| 进气道唇口 / 进气道出口倒圆 | 🔴 **必做碎线合并** → **已由 `AerospacePlaneSurfMeshGenerate` 内置自动完成**，正常路径无需任何手动操作 |
| 上机头 / 下机头 | 保持分组边界；组内碎面按无明显二面角时合并（同样由一站式工具处理） |
| 上机翼 / 下机翼 / 机翼翼稍 | 保持分组边界；组内碎面按无明显二面角时合并 |
| 进气道里 / 进气道外 | 保持分组边界；与唇口/出口倒圆交接线不合并 |
| 立尾翼面 / 立尾翼稍 | 保持分组边界；组内碎面按无明显二面角时合并 |

辅助工具：
- `UGDelRedundantDom(selectedID, domType, precisio, overlapRatio)` `[复用]` — 删重复面
- `UGSpitAssemblyCreateNewGroup` `[复用]` — 创建部件组
- `UGSpitAssemblyMoveNodesToNewGroup` `[复用]` — 移动元素到组

详见 `references/aerospace-plane-segmentation.md` 获取部件分割详细规则。


## §4 表面网格生成

### §4.1 生成策略

🔴 **专属一站式工具为默认路径**（✅ 已实现）：

| 优先级 | 工具 | 说明 |
|:--:|------|------|
| **P1（默认，✅ 已实现）** | `AerospacePlaneSurfMeshGenerate()` | **一站式无参调用**，后端内置 a/b/c/d 四档全部口径（MAC = 20 m 固定值）+ 网格线合并（`DomainAPI::DomainUtil::MergeEdges`，作用于全部生成面）。**Agent 侧零传参、零尺寸计算**。 |
| **P2（回退）** | `UGSur` + `GenerateSurMeshBySpitAssemblyGroupProperty` | **仅当 P1 工具不存在或调用返回 error 时**才走此路径。Agent 侧按 §4.3 表（MAC = 20 m）算各档尺寸，逐组调用；碎线合并需另调 `UGSurfaceProcessing`。 |

> 🔴 **判别逻辑**：每次进入表面网格阶段时，**实时查询 MCP 工具列表**——有 `AerospacePlaneSurfMeshGenerate` → 用 P1；调用报 error → 自动进入 P2 回退，**禁止等待/卡住**（回退原因须写入 `note`）。

### §4.2 执行步骤（P1 — 默认路径）

1. **确认分组就绪**：`GetAllSpitAssemblyGroupProperty()` 能查到 11 组（半模含 `symme` 共 12 组）。
2. **调用**：`AerospacePlaneSurfMeshGenerate()`（**无参**）。
3. **判定**：返回 `"true"` → 成功，阶段结束，进入阶段 5（各向异性）；返回 `error` → 走 §4.4 回退。

> 🔴 **不做的三件事**：① 不调用 `GetAerospacePlaneDimensions`；② 不在 Agent 侧计算 `0.01 × MAC` 等式；③ 不逐组调 `GenerateSurMeshBySpitAssemblyGroupProperty`。这些全部是**后端内置逻辑**。
>
> 🔴 **碎线合并已包含在第 2 步内**，无独立的碎面合并阶段。

### §4.3 尺寸档对照表（后端内置，仅供人工核对）

| 分组名（含关键词 / 英文实际分组名） | 匹配档 | targetSize | minSize | angle |
|------|:--:|---------|---------|-------|
| 含"机头" / `forebody`（`forebodyUpper` / `forebodyLower`） | **a** | 0.2 m | 0.02 m | 10° |
| 含"进气道" / `inlet`（`inletInner` / `inletOutter` / `inletLip` / `inletHole`） | **c** | 0.05 m | 0.005 m | 10° |
| 含"立尾" / `tailfin`（`tailfinSide` / `tailfinTip`） | **d** | 0.1 m | 0.01 m | 10° |
| 含"机翼" / `wing`（`wingUpper` / `wingLower` / `wingTip`） | **b** | 0.1 m | 0.01 m | 10° |

> 🔴 匹配优先级 **机头 → 进气道 → 立尾 → 机翼**（先命中先得）。如 `立尾翼面` 同时命中"立尾"和"翼" → 取 **d 档**。
> 🔴 半模 `symme` 组**参与**表面网格生成（取机头档尺寸作临时面），不参与上述 a/b/c/d 部件档匹配。
> 🔴 未落入任何档位的面按**全局兜底尺寸 = 机头档（0.2 m，最粗档）**生成。
> 🔴 本表是后端内置值的说明性对照，供人工核对工具行为使用。

### §4.4 回退路径（P2 — ⚠️ 仅当专属工具不可用时）

**第 1 步：查询分组与默认参数**

1. `GetAllSpitAssemblyGroupProperty()` → 各分组 `domain[].ids` 与当前 `groupProperty`
2. `GetGenerateSurMeshDefaultParam()` → 默认 `targetSize` / `minSize` / `adaptAngle`

**第 2 步：按 §4.3 表逐组生成**（MAC = 20 m 固定值）

```
// 以"上机头"为例
GenerateSurMeshBySpitAssemblyGroupProperty(
    ids         = <从 GetAllSpitAssemblyGroupProperty 取该分组 domain[].ids>,
    targetSize  = 0.2,      // a 档
    minSize     = 0.02,     // 目标 / 10
    adaptAngle  = 10,       // 10°
    way         = <实时 Schema 默认值>,
    groupProperty = <按 groupProperty 修改纪律写入，见导弹 surface-mesh.md>
)
```

> 🔴 **groupProperty 修改纪律**：与导弹流程一致（见 `missile-surface-mesh.md`）。修改前必须先 `GetAllSpitAssemblyGroupProperty` 取当前值，仅改 `targetSize`/`minSize`/`angle` 三个字段，不改 `groupName`/`ids`/其他字段。调用完成后重新查询验证写入生效。

**第 3 步：补碎线合并**（回退路径不含内置合并）

对 `inletLip` / `inletHole` 调 `UGSurfaceProcessing(edgeIDs=<该组 line[].ids>, type=-1, tolerance=*, minLenth=*)`，详见 §3.2。

**第 4 步：表面网格后检查**

- 各组 domain 数量与分组一致，无丢失
- 无肉眼可见的异常偏密或偏疏
- 进气道唇口 / 出口倒圆区域网格无扭曲
- 存在问题 → 触发 §3.2 的按需处理决策流

### §4.5 全局参数（文档 3.1）

- **表面网格生成**：所有数模生成表面网格（含半模 `symme` 临时面，由各向异性处理 step7 使用后删除）
- **全局尺寸**：后端内置固定值
- **曲率自适应角**：统一 **10°**

### §4.6 专属接口规格（✅ 已实现）

> `AerospacePlaneSurfMeshGenerate()` 已实现，§4.2 全部步骤由后端内置，Agent 侧简化为一次无参调用。工具内置：
> - a/b/c/d 四档参数（**固定 MAC = 20 m，单位 m**）
> - 名称匹配优先级（机头 → 进气道 → 立尾 → 机翼）
> - 碎线合并（`SGOP::DomainAPI::DomainUtil::MergeEdges`）
> - groupProperty 自动写入
>
> 对标 `MissileSurfMeshGenerate()` 设计。参数口径详见 `aerospace-plane-mesh-parameters.md`。

## 工具汇总

| 工具 | 用途 | 类型 |
|------|------|------|
| `ImportCADFile` | 导入 CAD 文件 | [复用] |
| `GetDealWatertightTolenrance` | 获取默认水密公差 | [复用] |
| `DealWatertight` | 执行水密性处理 | [复用] |
| `GetAllSpitAssemblyGroupProperty` | 查询所有部件分组及面 ID | [复用] |
| ✅ `AerospacePlaneSurfMeshGenerate` | **表面网格一站式（尺寸内置 + 碎线合并）** | 空天飞机专用 |
| `UGSurfaceProcessing` | 碎线合并 / 打散 / 删除（超边，按需 / 回退） | [复用] |
| `UGDelRedundantDom` | 删重面 / topo 错误面 / 内部面（按需 / 回退） | [复用] |
| `UGDamageRepari` | 碎面修复（按需 / 回退） | [复用] |
| `UGSur` | 全局表面网格生成（回退） | [复用] |
| `GetGenerateSurMeshDefaultParam` | 获取默认表面网格参数（回退） | [复用] |
| `GenerateSurMeshBySpitAssemblyGroupProperty` | 按部件组生成表面网格（回退） | [复用] |
| `UGSpitAssemblyCreateNewGroup` | 手动建组 | [复用] |
| `UGSpitAssemblyMoveNodesToNewGroup` | 手动移面到组 | [复用] |
| ✅ `ClassifyAerospacePlane` | **空天飞机分部件（专属，已实现；后端返回写死的手工分组表）** | 空天飞机专用 |
| ⚠️ `GetAerospacePlaneDimensions` | 尺寸查询（**占位；且本流程不调用**） | 空天飞机专用 |

## 前置条件（进入本阶段前）

1. CAD 已导入并设置单位（🔴 本流程默认 **m**）
2. 11 组部件分组已确认（`GetAllSpitAssemblyGroupProperty` 可查到；占位期可手动划分）
3. 水密性处理已完成（自由边检查通过，或自由边全部位于半模线）
4. ~~MAC 等关键几何参数已获取~~ → 🔴 **已取消**：尺寸为后端内置固定值（MAC = 20 m）
5. ~~碎面合并已完成~~ → 🔴 **已取消**：碎线合并由 `AerospacePlaneSurfMeshGenerate` 内部完成

# END
