# 空天飞机部件分割

空天飞机专用分部件流程（后端接口 `ClassifyAerospacePlane`）。

## 🔴 当前实现状态：返回写死的手工分组表

后端 `ClassifyAerospacePlane` **已实现**，但**不做 AI 识别**（2026-11-18 改造）：
远程推理、点云采样、几何后处理、子部件细分全部移除，直接返回**用户手工划分好的
超面分组表**，并据此染色 + 建组 + 刷新模型树。

对 Agent 侧的影响：

- **无入参依赖**：`serverHost` / `serverPort` / `outputDir` 保留仅为签名兼容，
  后端已忽略其值，传默认值即可（无需询问用户服务器 IP / 端口）。
- **不产出尺寸**：不再实算 MAC / 弦长，也不写 dimensions.json。
  （尺寸本流程由后端内置固定值决定，见 `aerospace-plane-mesh-parameters.md` §2。）
- 🔴 **表内 ID 是「水密性处理后的超面 ID」**，换模型后必须由后端整表重填，
  **Agent 侧不得自行拼改 ID**。

## 分割类别（12 组 = 11 个分部件 + 半模对称面）

| # | 分组名（实际口径） | 说明 | 尺寸档 |
|---|--------|------|:--:|
| 1 | `forebodyUpper` | 上机头（升降体头部） | a |
| 2 | `forebodyLower` | 下机头 | a |
| 3 | `wingUpper` | 上机翼 | b |
| 4 | `wingLower` | 下机翼 | b |
| 5 | `wingTip` | 机翼翼梢 | b |
| 6 | `inletInner` | 进气道里 | c |
| 7 | `inletOutter` | 进气道外 | c |
| 8 | `inletLip` | 进气道唇口 | c |
| 9 | `inletHole` | 进气道出口倒圆 | c |
| 10 | `tailfinSide` | 立尾翼面 | d |
| 11 | `tailfinTip` | 立尾翼梢 | d |
| 12 | `symme` | 半模对称面（先出网格、各向异性后删除） | a |

> 🔴 **传参一律用表中英文实际分组名**（注意 `inletOutter` 为双 t 拼写）。
> 若 `GetAllSpitAssemblyGroupProperty` 查询结果与表不符，以查询结果为准并将差异写入阶段 `note`。

## 名称匹配优先级（🔴 参数取档规则）

文档口径：**所有带"机头"的名称走 a 档；带"机翼"的走 b 档；带"进气道"的走 c 档；带"立尾"的走 d 档**。英文实际分组名关键词对应：**`forebody` → a、`wing` → b、`inlet` → c、`tailfin` → d**。

🔴 **一个分组名同时命中多个关键词时，按以下优先级取档（先命中先得）**：

```
机头(forebody) → 进气道(inlet) → 立尾(tailfin) → 机翼(wing)
```

示例：
- `立尾翼面` / `立尾翼稍`（`tailfinSide` / `tailfinTip`）中文同时含"立尾"和"翼"→ 取 **d 档**（立尾优先）；英文名仅含 `tailfin`，无歧义
- `机翼翼稍`（`wingTip`）含"机翼"→ 取 **b 档**
- `进气道唇口` / `进气道出口倒圆`（`inletLip` / `inletHole`）含"进气道"→ 取 **c 档**

## 工具

- ✅ **`ClassifyAerospacePlane(serverHost, serverPort, outputDir)`** — 空天飞机分部件 **[已实现]**。🔴 后端当前返回**写死的手工分组表**（不调推理服务器、不做 AI 识别、不产出尺寸）；三个入参保留仅为签名兼容，传默认值即可。返回分组列表 JSON 并已自动染色 + 建组 + 刷新模型树。
- **`GetAllSpitAssemblyGroupProperty()`** `[复用]` — 查询所有部件分组及其面 ID / `targetSize` / `minSize` / `angle`
- **`UGSpitAssemblyCreateNewGroup(groupName, strDiagon, strDiagonMin, strAngle)`** `[复用]` — 手动建组（备用路径）；🔴 `groupName` 用表中英文实际分组名（如 `forebodyUpper`）；`strDiagon`=目标尺寸、`strDiagonMin`=最小尺寸、`strAngle`=曲率自适应角度
- **`UGSpitAssemblyMoveNodesToNewGroup(selectType, groupName, ids)`** `[复用]` — 手动移面到组（备用路径）；`selectType`=`"0"`=超边 / `"1"`=超面

> ⚠️ **兜底返回值陷阱**：`ClassifyAerospacePlane` 无分组时返回恒定 `"false"` —— **绝不能当作"分割成功"**。
>
> **判定"分组就绪"的唯一依据是分组查询**：`GetAllSpitAssemblyGroupProperty` 能读到上表 12 组（或其实际映射名）即视为分组就绪。
>
> - 🔴 **分组已存在 → 跳过 `ClassifyAerospacePlane`**，直接进入后续阶段。
> - **分组不存在** → 调用 `ClassifyAerospacePlane` 建立分组；若仍失败，用通用建组工具**手动划分**，或标记 `skipped` + `note`。

## 参数收集与确认

1. **三个入参必须传**（`serverHost` / `serverPort` / `outputDir`），严禁空参调用；🔴 但后端**已忽略其值**，直接传默认值即可，**无需询问用户服务器 IP / 端口**。
2. 默认值（对标导弹 `ClassifyMissile` 口径）：
   - 服务器 IP：`"127.0.0.1"`
   - 服务器端口：`9009`（整数）
   - 输出目录：`"D:/A_GridStarCode/output"`
3. 直接执行，不需要等待用户确认参数（参数已无实际作用）。
4. 调用失败或超时时停止，不继续后续步骤。

## 进气道特征处理（空天飞机特有）

- **进气道唇口 / 进气道出口倒圆**：属**细长矩形形状**，碎线合并**由表面网格一站式工具 `AerospacePlaneSurfMeshGenerate()` 内置自动完成**（见 `aerospace-plane-cad-to-surface-mesh.md` §3.2，不再是独立必经阶段）；各向异性阶段需将网格类型调整为**狭长面**，狭长面需保证**对边的点数及分布相同**（见 `aerospace-plane-anisotropic-mesh.md` §4.5）。
- **进气道里 / 进气道外**：内流道与外表面分组边界保持独立，不与唇口/出口倒圆合并。
- 进气道与机翼连接处（位置码 `l`）、进气道与唇口及出口倒圆（位置码 `m`）是各向异性尺寸表的关键位置。

## 头部区分处理

- **上机头 / 下机头**：空天飞机机头按上/下两组分割（不同于导弹单一 `nose` 组）；机头前缘网格线在各向异性阶段需放入线组（见 `aerospace-plane-anisotropic-mesh.md` 网格面调整）。

## 外场处理

若模型含外场，单独设为部件，不归入以上 11 组部件分类。

## 前置条件

1. CAD 已导入并设置单位（🔴 本流程单位通常选 **m**，见 `aerospace-plane-cad-to-surface-mesh.md` §1）
2. 水密性处理已完成（自由边检查通过，或自由边全部位于半模线）
3. 上述任一条件不满足时停止

> 🔴 **水密性是硬前置**：`ClassifyAerospacePlane` 的写死表用的是**水密性处理后的超面 ID**。
> 未做水密性就调用，ID 与表对不上，分组会整体错位。
