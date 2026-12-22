---
name: aerospace-plane-cfd-meshing-workflow
description: 空天飞机 CFD 非结构网格生成全流程路由 — CAD 导入（单位 m）、水密性消除、空天飞机分部件（11 组）、碎面合并（skipped：进气道唇口/出口倒圆）、空天飞机几何参数（skipped,MAC）、表面网格（机头/机翼/进气道/立尾参数表）、各向异性（一键式，接口预留）、外场（球形）、空间网格、边界条件、质量检查（面网格最小角 + 体网格最大角）、保存与导出（CGNS）。当用户提到空天飞机、Aerospace Plane、空天飞机网格、进气道唇口、升降体一体化布局网格时必须使用。
aliases: [空天飞机网格, 空天飞机, Aerospace Plane, 网格生成, 空天飞机部件分割, 碎面合并, 表面网格, 空间网格, 边界条件, 质量检查, 各向异性, 一键式各向异性, 进气道, 进气道唇口, 出口倒圆, 外场, 水密性, 继续生成网格]
tags: [空天飞机, CFD, 网格, 工业软件, 各向异性, 外场, 进气道]
category: Aerospace
version: 1.0.0
author: GridStarAgent
allowed-tools: []
---

# 空天飞机 CFD 非结构网格生成工作流

> 🔴 **零记忆可独立运行（硬性原则）**：本 Skill（含全部 references）是**唯一运行依据**，**不依赖、不读取、不写入任何记忆层**。缺失知识以**实时 Schema / 现场计算 / 实时探测 / 用户输入**为准，**不得从记忆中补**。

本 Skill 只路由、决策、核查，不承载详细参数。工具清单、参数语义、ID 换算规则等见各阶段 reference 对应 §。**未显式列在本 Skill 表格中的工具**调用前先以实时 Schema 为准。

## 认定流程

**满足空天飞机部件体系即走空天飞机流程**：11 组 —— `上机头` / `下机头` / `上机翼` / `下机翼` / `进气道里` / `进气道外` / `进气道唇口` / `进气道出口倒圆` / `立尾翼面` / `立尾翼稍` / `机翼翼稍`（🔴 实际分组名为英文：`forebodyUpper` / `forebodyLower` / `wingUpper` / `wingLower` / `inletInner` / `inletOutter` / `inletLip` / `inletHole` / `tailfinSide` / `tailfinTip` / `wingTip`，传参一律用英文名；详细分组见 `分部件.spd`）。🔴 **空天飞机特征**：机头分上/下、机翼分上/下（升降体一体化布局）、含进气道组件（里/外/唇口/出口倒圆）、立尾 + 翼梢。**不满足**或是纯飞机/导弹/滑翔体/航天飞机模型 → **停止，提示用户先用对应流程。**

🔴 **参数取值优先级（全链统一）**：**用户输入 > AI 测量 > 文档默认值**（如 MAC ≈ 20m）。取值来源写入阶段 `note`。

## 开始任务前

1. 从实时 MCP 工具列表识别可用工具和 Schema，每个工具用实时 Schema 构造参数。
2. **只读取当前阶段需要的 reference**（见下表），不要预读后续阶段。
3. 🔴 **开工先做「模型是否已就绪」三层查询**（防止"已导入的模型被当成没导入"），按顺序执行，**任何一层命中都不得重复导入**：
   - **第 1 层：查数模是否已在工程** —— `GetAllObjectByType(2)`（数模面）或 `(4)`（超面；都查更稳妥，实时 Schema 为准）：非空 → 跳过 `ImportCADFile`；空 → 才引导导入（`aerospace-plane-cad-to-surface-mesh.md` §1）。
   - **第 2 层：查工程是否已打开/已有超面** —— `GetAllObjectByType(4)` 或 `GetCurrentSelectedIDs` 复核；非空且第 1 层空 → 数模面已提取为超面，不重复导入。
   - **第 3 层：查分组是否已就绪** —— `GetAllSpitAssemblyGroupProperty`：11 组分组已存在 → 跳过分割；缺失（且数模已在）→ ⚠️ **[占位 — 后续实现]** `ClassifyAerospacePlane` 待后端实现，当前阶段由用户按 `分部件.spd` 手动划分（通用建组工具）或 `skipped` + `note`。
   - 🔴 **判定原则**："工程里有没有模型"与"有没有分组"是两回事。模型已在（数模面/超面非空）≠ 需要重新导入；分组缺失只代表"没分割/手动分组"，不代表"没导入"。**严禁仅凭"分组不存在"就退回导入数模**。

## 🔴 上下文治理纪律（全链强制）工具

1. **阶段事实卡**：每阶段结束写一段 ≤8 行的"事实卡"（本阶段全部已确认参数：尺寸/分组名/返回值）；下一阶段只读事实卡，不回头翻旧对话/旧 JSON。🔴 **面 ID 不入事实卡**——碎面合并会改超面集合，面 ID 每次进入碎面合并后阶段前按组名重查。
2. **不重复输出**：工具返回的长 JSON/清单只改必要字段再回传；不重述已办/待办清单；每步思考流只写"结论 + 决策理由 + 下一步"，不推演备选方案、不自我复述约束。
3. **查询减量与批量**：只读查询能合并就合并、能抽样就抽样；**一次批量拿全，绝不逐条轮询**。
4. **规划/建组工具一次传全参数**：`update_plan` / `plan` / 建组类工具发起前先核对实时 Schema，**一次传全必填字段**，不靠反复重试。
5. 🔴 **省时纪律**：**工具返回成功即进入下一阶段，不做"返回后核验"**。🔴 **唯一例外是失败路径**：返回 `"false"` / `status="failed"` 时才按各阶段失败处理排查。
6. 🔴 **ID 类型不混用**：分组返回的是**超面 ID**；端点/网格线查询吃的是**网格面/网格线 ID**。凡"取分组几何"一律先 `GetAllSpitAssemblyGroupProperty` 取 `domain[].ids`（网格面 ID）再查。

## 流程 A：从 CAD 到网格导出（完整链）

阶段链： CAD 导入与单位设置 → 水密性处理与自由边检查 → 空天飞机分部件 (ClassifyAerospacePlane ) → 碎面合并（skipped：进气道唇口 + 进气道出口倒圆） → 空天飞机几何参数(skipped) → 表面网格生成 → 各向异性（一键式 ） → 体网格块创建、外场生成 → 空间网格 → 边界条件设置 → 质量检查（面网格最小角 + 体网格最大角） → 保存与导出（CGNS）。

| #  | 阶段 / 触发意图 | 读取 |
|---|---|---|
| 1 | CAD 导入、单位设置（🔴 单位默认 **m**；先查三层，非空则跳过导入） | `aerospace-plane-cad-to-surface-mesh.md` §1 |
| 2 | 水密性处理、缝隙、自由边检查（🔴 公差 默认值0.005；） | `aerospace-plane-cad-to-surface-mesh.md` §2 |
| 3 |  空天飞机分部件、AI 分割（`ClassifyAerospacePlane` 待后端实现）——**分组已就绪（`GetAllSpitAssemblyGroupProperty` 查得 11 组）→ 跳过本阶段**；分组缺失 → 用户按 `分部件.spd` 手动划分或 `skipped` + `note` | `aerospace-plane-segmentation.md` |
| 4 | 碎面合并（【skipped】）（🔴 **当前跳过**：进气道唇口 + 进气道出口倒圆；⚠️ 会改超面集合 → **合并后按组名重查分组**） | `aerospace-plane-cad-to-surface-mesh.md` §3 |
| 5 | ⚠️ **[占位 — 后续实现]** 几何参数确认（当前跳过）（`GetAerospacePlaneDimensions` 待后端实现）——尺寸按 **用户输入 > AI 测量 > 文档默认**（MAC ≈ 20m） | `aerospace-plane-mesh-parameters.md` §1 |
| 6 | 表面网格生成（🔴 按部件组设置参数：机头 a / 机翼 b / 进气道 c / 立尾 d，名称匹配优先级见参数表） | `aerospace-plane-mesh-parameters.md` §2、`aerospace-plane-cad-to-surface-mesh.md` §4 |
| 7 | 各向异性（🔴 **一键式**统一入口，不分部件多次调用） | ⚠️ **[占位 — 接口已预留]** `aerospace-plane-anisotropic-mesh.md` |
| 8 | 体网格块创建、外场生成（球形外场：Ma 0–1 → 20× 特征长度；Ma > 1 → 10× 特征长度；🔴 半模先调 `UGHalfModelLine`） | `aerospace-plane-farfield-and-volume.md` §1–§2 |
| 9 | 空间网格 / 体网格 / 附面层（首层 1.0e-05、增长率 1.2、60 层、扩散因子 0.5、四面体；🔴 `UGUGSp` ids 先剔幽灵块） | `aerospace-plane-volume-mesh.md` |
| 10 | 边界条件、BC、物面、远场、对称（每部件一组 + 外场一组 + 对称面一组如有；首次铺底 -10） | `aerospace-plane-farfield-and-volume.md` §3 |
| 11 | 网格质量检查：面网格最小角 > 10°（除去各向异性单元处）**+ 体网格最大角 ≤ 178°**（🔴 面/体都查） | `aerospace-plane-farfield-and-volume.md` §4 |
| 12 | 保存工程、导出网格（🔴 CGNS_3.21 格式，cmgs 不在 Schema 枚举中；名字/路径默认为模型名字/模型路径） | `aerospace-plane-farfield-and-volume.md` §5 |

> 各阶段 reference（`aerospace-plane-*.md`）均位于 `references/` 目录下，表格中省略路径前缀。
> ⚠️ 标记 **[占位 — 后续实现]** 的阶段已预留完整文档框架与接口定义，当前阶段跳过并标记 `skipped` + `note`，待后端接口就绪后启用。

## 流程 B：表面网格已完成，继续后续

用户明确表示表面网格已生成时入此流程，跳过 1–6，自动推进 7–12（见流程 A 表，顺序不动）。

## 硬闸门（任何流程都不得违反）

1. **顺序闸门**：表面网格后固定顺序 `各向异性 → 体网格块创建、外场生成 → 空间网格 → 边界条件 → 质量检查 → 保存导出`，严禁跳级；各向异性当前为占位，跳过时须在 note 说明。
2. **水密闸门**：表面网格生成前必须**实际调用 `DealWatertight` 并验证 `result.free_edge_count` 为 0 （`result.has_free_edges` 为 `false` 同义，两字段同时返回）。🔴 **外层 `status="success"` 不代表水密通过**——判据**只**看 `result` 内 `free_edge_count` 或 `has_free_edges` 字段。🔴 公差用默认值0.005，🔴 ；仍有非半模线自由边 → 停止递增，输出自由边位置与数量，提示用户手动修复（缝隙/穿透/孔洞），用户点击继续执行后才进入下一流程。详见 `aerospace-plane-cad-to-surface-mesh.md` §2。
3. **边界闸门**：首次铺底**必须统一置 `-10`（无 BC）**，严禁在铺底阶段写入实际属性值。实际属性（物面→粘性固壁、外场→远场、对称→对称）**只能在铺底完成后、按用户明确要求**逐组设置。分组纪律：**分部件的每个部件一组、外场一组、有对称面时对称面一组**（文档 7.4）。
4. **质量闸门**：🔴 **面网格 + 体网格都查**——面网格最小角 > 10°（各向异性单元处不计；小于 10° 时查看出现位置，模型特征导致的可不处理）；体网格最大角 ≤ 178° 算质量好，存在 > 178° 单元时**输出数量**，🔴 **严格禁止存在 179.9° 单元**。
5. **前置条件闸门**：⚠️ **[占位]** `ClassifyAerospacePlane` 待后端实现。先 `GetAllSpitAssemblyGroupProperty` 查分组：**11 组已就绪 → 跳过本阶段**；分组缺失且用户未手动划分 → `skipped` + `note`，不得调用各向异性工具。
6. 🔴 **各向异性判定闸门**：**一键式各向异性**统一入口 `AerospacePlaneAnisoProcessAnisotropy` **[占位 — 接口已预留，当前阶段不实现具体逻辑]**。两情形直接 `skipped` + `note` 后进入阶段 8：
   - **后端未实现**：实时工具列表无此工具，或调用返回 error（接口为占位注册）→ note "一键式各向异性接口已预留，当前阶段未实现"，不要重试
   - **用户跳过**：用户明确表示不需要各向异性 → note "用户跳过各向异性"
   
   两种情形均**禁止**改用飞机四类子阶段或导弹双工具替代，**禁止**逐部件拆分调用。
7. **碎面合并闸门（🔴 必经，非条件触发）**：与飞机/导弹/滑翔体不同，空天飞机**必须**在分部件之后、表面网格之前对**进气道唇口**与**进气道出口倒圆**执行碎面合并（文档 1.4）；合并后按组名重查分组。

**除此七条外，别无他门。**

## 工具与替代路径

> 📌 五个专属工具已在 MCP `aerospace` 分组**占位注册**（工具列表里可见），但 GridStar 后端接口尚未实现：**调用会返回 error**。收到 error 即视为占位，按下述回退路径处理，**不要重试**；后端实现后无需改动即直接可用。

- ⚠️ **`ClassifyAerospacePlane` 占位（待后端实现）** → 当前阶段由用户按 `分部件.spd` 手动划分（`UGSpitAssemblyCreateNewGroup` / `UGSpitAssemblyMoveNodesToNewGroup`）或 `skipped` + `note`
- ⚠️ **`GetAerospacePlaneDimensions` 占位（待后端实现）** → 尺寸按 **用户输入 > AI 测量 > 文档默认值**（MAC ≈ 20m）取得
- ⚠️ **`AerospacePlaneSurfMeshGenerate` 占位（待后端实现）** → 回退 `UGSur` / `GenerateSurMeshBySpitAssemblyGroupProperty` 按部件组尺寸表生成
- 🔴 **各向异性（一键式）**：`AerospacePlaneAnisoProcessAnisotropy` 当前阶段为 **[占位 — 接口已预留]**，直接 `skipped` + `note`
- ⚠️ **`CreateAerospacePlaneFarFieldBlock` 占位（待后端实现）** → 回退通用 `UGBlockCreate(geoParam, chooseParam, centerCoor, meshType, meshSizeOrDimension)`；先调 `GetCreateBlockDefaultParam()` 取默认 geoParam/meshSize，再按文档规则缩放 geoParam 和 meshSizeOrDimension（球形外场：Ma 0–1 → 20× 特征长度；Ma > 1 → 10× 特征长度）；🔴 **半模场景（场景 2/4）体创建前必须先调 `UGHalfModelLine(cnIDs, symmetry)` 设置半模边界线**（`symmetry` = 0 ZY / 1 ZX / 2 XY），否则 `UGBlockCreate` 失败
- `UGSurfaceProcessing` 失败（每次≤1次换参重试）→ `UGDelRedundantDom`，再失败则 skip+note

## 工具可用性判定（收敛引用）

本链路的工具按返回值分三类处理，**各阶段不得自行定义一套**：

| 返回情况 | 判定 | 处理 |
|---------|------|------|
| 返回正常数据（非空/非恒 true/非恒 false） | 接口可用 | 正常使用 |
| 返回恒定值（恒 `"true"`/`"false"`/`[]` → 语义歧义） | 先抽样确认 → 不可用 | 该工具相关阶段 `skipped` + `note`，**禁止重试、禁止换参重试** |
| 返回空（`""`/`null`/超时） | 接口不可用 | 同上 |

## 当前实现状态

| 阶段 | 内容 | 状态 |
|------|------|------|
| 1–2 | CAD 导入（单位 m）、水密性（公差0.005） | ✅ 已实现（通用工具） |
| 3 | AI 分部件（`ClassifyAerospacePlane`，11 组） | 
| 4 | 碎面合并（进气道唇口 + 出口倒圆）⚠️ **skipped** | ✅ 已实现（通用工具） |
| 5 | 几何参数（`GetAerospacePlaneDimensions`） | ⚠️ **占位 — 后续实现**（当前用户提供/测量） |
| 6 | 表面网格生成（部件参数表 a/b/c/d） | ✅ 已实现（通用工具 + 文档参数表；专属 `AerospacePlaneSurfMeshGenerate` 占位） |
| 7 | 各向异性（**一键式** `AerospacePlaneAnisoProcessAnisotropy`） | 
| 8 | 体网格块创建、外场生成（球形外场） | ✅ 通用路径（`UGBlockCreate` + 文档 6.2 规则；专属 `CreateAerospacePlaneFarFieldBlock` 占位） |
| 9 | 空间网格生成（首层 1.0e-05 / 1.2 / 60 层 / 0.5 / 四面体） | ✅ 已实现（`UGUGSp` + 文档参数） |
| 10 | 边界条件（每部件一组 + 外场 + 对称面） | ✅ 已实现（通用工具 + 文档 7.4） |
| 11 | 质量检查（面网格最小角 + 体网格最大角） | ✅ 已实现（通用工具 + 文档 7.1/7.2） |
| 12 | 保存导出（工程 + CGNS 网格） | ✅ 已实现（`SaveSpdFile` + `ExportGrid`，cmgs 不在 Schema 枚举中） |

## 完成标准

完成当前用户明确要求的阶段后，简要报告实际工具结果。manual 模式提供下一步可执行的结构化选项；auto 模式根据用户原始目标自动推进。不得把尚未执行的阶段描述为已完成。
