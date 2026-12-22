# 导弹各向异性网格参考

## 适用位置

| 位置 | 说明 |
|------|------|
| 翼前缘 | 前缘弧形面加密 |
| 翼后缘 | 后缘面加密（🔴 一律做各向异性 `generateType=2`，三角翼/梯形翼同款、无分支） |
| 翼梢部 | 梢部端面加密（仅梯形翼有 `wingTipN` 面） |
| 翼侧面 | 上下表面加密 |
| 翼结合处 | 翼与弹体连接处加密 |
| 🔴 **弹身 · 弹尾∩弹身结合处** | `bodyTailJunction`（**2026-10-26 新增**，弹身工具） |
| 🔴 **弹身 · 弹头∩弹身结合处** | `bodyNoseJunction`（**2026-10-26 新增**，弹身工具） |
| ~~弹尾~~ | 🔴 **2026-10-22 起不在弹翼各向异性范围内** —— 弹尾（`tail`）面**已含在弹身工具 `bodyTailJunction` 组的面集内**（面集 = 与弹尾相交的弹身面 + 弹尾面），🔴 **没有、也不需要独立的"弹尾加密"步骤，不存在所谓的后续独立工具**；本参考不再给出弹尾参数 |

> 🔴 **弹身两处由 `MissileBodyAnisoProcessBodyAnisotropy()` 处理**（见下「弹身工具」节），
> 与弹翼工具**相互独立、都要调用**，且 🔴 **顺序固定：先弹身、后弹翼**。

## 🔴 各位置参数（需求基准；分步回退路径一律以此表为准）

> 🔴 **2026-10-22 口径变更**：尺寸基准改为**翼厚度**（`wings[N−1].thickness`，翼后缘处厚度）——
> 首尾端间距与各向异性首层高度 = **`0.1 × 该对厚度`**；长边分布中间值 = **`0.02 × 该对根弦长`**。

🔴 **"该对" = 该组名末位数字 N 对应的那一对**（`wingSideSurface2` → 第 2 对，取 `wings[1]`），
🔴 **按对取值，不得互代**（事实中心 G6）。尺寸按对读后端 `SPIDER::Data` 的数组
（`m_wingRootChords[N−1]` / `m_wingThicknesses[N−1]`），由 `GetMissileDimensions` 接口写回。

| 位置 | 首层高度 | 增长率 | 层数 | 中间值 |
|---|---|---|---|---|
| 翼前缘面（`wingLeadingEdgeN`） | `0.1 × 厚度` | **1** | 50 | `0.02 × 根弦长` |
| 翼后缘面（`wingTrailingEdgeN`） | `0.1 × 厚度` | **1** | 50 | `0.02 × 根弦长` |
| 翼梢面（`wingTipN`，**仅梯形翼有，按 M2 探测**） | `0.1 × 厚度` | **1** | 50 | `0.02 × 根弦长` |
| **翼侧面（`wingSideSurfaceN`）· 全部** | `0.1 × 厚度` | **1.2** | 50 | `0.02 × 根弦长` |
| **翼身结合处（绕翼一圈）** | `0.1 × 厚度` | **1.2** | 50 | `0.02 × 根弦长` |

> 🔴 **翼身结合处与翼侧面参数完全一致**（首层高度、增长率、层数、中间值四项全同）——结合处是"翼根那一圈的侧面"，不是另一套参数。
> 🔴 **前缘 / 翼梢 / 后缘三个窄面统一增长率 = 1、层数 = 50**；只有**侧面 / 结合处**用增长率 1.2。
> 🔴 **同一根网格线在窄面上与在宽面上参数不同**：Range 是（网格线, 网格面）二元组，故一条窄面交接线**各写两份**——写在窄面自己上的那份 `growthRate=1`，写在翼侧面上的那份 `growthRate=1.2`，**两份的 `firstHigh` 完全相同**（都取 `0.1×厚度`）。这样交接处两侧同高（需求 4），而翼侧面侧能循增长率放大。
> ⚠️ **历史错法（已废）**：曾把窄面组的可写面集直接给成"翼全部子面（含翼侧面）"，于是翼侧面那份也拿走了 `growthRate=1` —— 增长率 1 即"不放大"，首层之后 50 层恒定，翼侧面靠交接那一半全铺成恒定密网格。**宽面组"排除窄面交接线"指的是通用宽面组不得写它，而不是翼侧面侧不该有 Range**。
> 🔴 **多对翼（N=1/2/3）逐对处理**，每对按各自的厚度与根弦长算参数（事实中心 G6）。
> 🔴 **翼前缘厚度方向网格点数 ≥ 7**：由"首层 = 0.1×厚度 + 增长率 1 + 层数 50"共同保证，作为完成判据核验，不单独传参。

## 工具

各向异性的实现对象分**弹身**与**弹翼**两块，🔴 **两个一站式工具相互独立，都要调用，且顺序固定：先弹身、后弹翼**：

| 顺序 | 对象 | 一站式工具 | 处理分组 |
|---|---|---|---|
| **①** | 🔴 **弹身** | `MissileBodyAnisoProcessBodyAnisotropy()`（后端 `MissileBodyAnisotropicProcessor`） | `fuselage`（结合 `tail` / `nose`） |
| **②** | 弹翼 | `MissileWingAnisoProcessWingAnisotropy()`（后端 `MissileWingAnisotropicProcessor`） | `wing*N` 各组 |

> 🔴 **漏调任一工具 = 该部分没有各向异性**。弹翼不覆盖弹身，弹身不覆盖弹翼。
> 🔴 **顺序不可颠倒**：一律**先弹身、后弹翼**。不得交换，也不得只调其中一个。

### 弹翼工具 `MissileWingAnisoProcessWingAnisotropy()`

该工具无参数，内部自动依次执行：

1. **尺寸与对数获取** — 按对读后端 `SPIDER::Data` 的 `m_wingRootChords[N−1]` / `m_wingThicknesses[N−1]`（mm）。
   🔴 **弹翼尺寸经 `SPIDER::Data` 中转**（由 `GetMissileDimensions` 接口写回）——
   **未调该接口 → 数组为空 → 本步失败 → 工具整体 `failed`**。
2. **短边/长边分类** — 每对 4 类短边（前缘∩弹身、前缘∩翼梢、翼梢∩后缘、后缘∩弹身）+ 7 类长边
3. **分布设置** — 短边：首尾端间距 = `0.1×厚度`，双曲正切；长边：首尾端间距 = `0.1×厚度`，
   增长分布（首/尾增长率 1.2、层数 10），中间值 = `0.02×根弦长`。🔴 宽面组**排除窄面交接线**
4. **创建各向异性线组** — UGNewANisoDomain type=1，每对**两组**：
   - 组A `wingNarrowN`：短边 + 只属于前缘/翼梢/后缘的长边 → 面 = 前缘面 + 翼梢面 + 后缘面，
     首层 = `0.1×厚度`，增长率 **1**，层数 50
   - 组B `wingBroadN`：前缘/翼梢/后缘∩侧表面 的线 + 侧表面∩弹身 的线 →
     面 = 侧表面 + 与弹身相交处属于弹身的面，首层 = `0.1×厚度`，增长率 **1.2**，层数 50
5. **各向异性域生成** — UGNewANisoDomain type=0, generateType=2（**含翼后缘面**，三角翼/梯形翼一视同仁）：
   组A 的面增长率 **1**、组B 的面增长率 **1.2**

> 🔴 **翼后缘面不单独处理、不按翼型分支**：后缘面（`wingTrailingEdgeN`）已包含在步骤 5 的
> 组A 面集内，增长率按窄面取 **1**。三角翼与梯形翼同款 —— **只要是翼后缘就做各向异性**。
> ⚠️ **不存在独立的"后缘处理"阶段**：流程表中后缘面不单独占位，也不做碎边合并/删面/装配。

> ⚠️ **不含独立的弹尾加密步骤（2026-10-22 变更）**：旧一站式（`MissileAnisotropicProcessor`）的第 7 步
> 弹尾加密已随该工具弃用。🔴 **弹尾（`tail`）面由弹身工具的 `bodyTailJunction` 组覆盖**（面集含弹尾面），
> **并不等于弹尾没做**——返回里**没有 `step6_tail`** 属正常现象，不是失败，也不要另行补做。

### 🔴 弹身工具 `MissileBodyAnisoProcessBodyAnisotropy()`（2026-10-26 新增）

该工具无参数，内部自动依次执行：

1. **尺寸** — 读 `SPIDER::Data::m_bodyDiameterTail`（弹尾口径 mm）。🔴 **为 0 → 本步 `failed`**
   （= `GetMissileDimensions` 未调用）。
2. **弹身线分类（A~E 五类）** — 详见事实中心 §2.3。
3. **分布设置** — A/B 类：首尾端间距取自共点弹翼前/后缘线；E 类：共点端取 D 的首尾端间距平均值、
   **另一端不变**。中间值：A/B 与 E **同为 `0.05×尾口径`**；增长分布 1.2/1.2。
4. **创建各向异性线组** — type=1，**两组**：
   - `bodyTailJunction`（C：弹尾∩弹身）：线 = A∪B∪C，面 = 与弹尾相交的弹身面 + 弹尾面，
     首层 = A 类线端间距，增长率 **1.2**，层数 50
   - `bodyNoseJunction`（D：弹头∩弹身）：线 = D，面 = 弹头面 + 其余未处理的弹身面，
     首层 = D 类线首尾端间距平均值，增长率 **1.2**，层数 50
5. **各向异性域生成** — type=0, generateType=2，对上述两组面分别下发，增长率 **1.2**

> 🔴 **弹身不做「弹尾加密」**：它做的是【弹尾∩弹身】与【弹头∩弹身】两处**结合处**各向异性，
> 与旧一站式 step6 的"弹尾加密"不是同一件事。返回里没有 `step6_tail` 属正常。
> 🔴 首层高度取不到正值 → **兜底退 `0.05×尾口径`**，不报错、不失败。

> 🔴 **不做返回后核验**：一站式返回 `status="success"` 即为本阶段结束，**直接进入下一阶段**——
> 不读 `steps` 内的尺寸/分布/线组字段，不查正值、不比对自洽性、不比对各对 `root_chord`/`thickness`、
> 不比对增长率。上表仅供 `status="failed"` 后的分步回退取值使用。

## 判定与路由

| 条件 | 动作 |
|------|------|
| 🔴 **起手项（本行先于一切条件）** | 🔴 **两个一站式工具都要调、顺序固定「先弹身、后弹翼」**：① `MissileBodyAnisoProcessBodyAnisotropy`（**弹身，不受本表任何条件约束，一律先调**）→ ② `MissileWingAnisoProcessWingAnisotropy`（弹翼）。🔴 **漏一个 = 该部分没有各向异性** |
| 子面分组存在（`wingSideSurfaceN` 等） | 弹翼部分：调用 `MissileWingAnisoProcessWingAnisotropy`（仍按「先弹身、后弹翼」，🔴 **不得只跑弹翼**） |
| 子面分组缺失 | 弹翼部分 `skipped` + `note`；🔴 **弹身工具照常调用**（其定位键是 `fuselage`/`tail`/`nose`，不依赖弹翼子组） |
| 一站式返回 `status="failed"` | **自动回退分步**（见下「分步回退」，无需询问用户）；🔴 **只回退失败的那个**，另一个已成功的**不重做、不受影响** |
| 工具返回接口不可用（恒定 true/false/空） | **该工具对应的那一部分** `skipped` + `note`，**禁止回退**，且**不连带跳过另一个工具**；🔴 只有**两个工具都不可用**时本阶段才整段 `skipped` |

> 🔴 定位源闸门（事实中心 G1）：弹翼**带序号子面分组**（`wingSideSurfaceN` / `wingLeadingEdgeN` / `wingTrailingEdgeN`）即定位键——后端只产出子组名，不存在 `wing` 主组。子组名缺失 → 弹翼部分 `skipped` + `note`，禁止几何反推。
> 🔴 **弹身工具与弹翼闸门无关**：`fuselage` / `tail` / `nose` 是分割的**基本部件组**，恒存在；
> 弹身工具另需弹翼**前缘/后缘**线（A/B 类判定用）——弹翼子组缺失时 A/B 类线会判空，
> E/C/D 类仍可做，工具可能返 `failed`（步骤 3 有 skip）→ 按分步回退处理。

## 分步回退（一站式 `status="failed"` 时自动进入）

🔴 **两个一站式工具同为首选**（顺序「先弹身、后弹翼」）。本节是它们的失败兜底，**全部内容就在本文件**，
无独立子 Skill——一站式成功时**本节整段不读**。
仅在返回 `status="failed"`（工具可调通、但内部某步失败）时，**自动**按本节重做失败的那一个，
**不等用户确认**；🔴 **已成功的那个不重做**。若返回的是恒定值/空（接口根本不可用）→ **不回退**，
直接 `skipped` + `note`（换了分步也一样调不通）。

**纪律**：每一步都用实时 Schema 核对参数；参数已由一站式返回的 `message` / `steps` 指出失败点时优先复用其上下文；分步同样失败 → 该阶段 `skipped` + `note` 记录卡在哪一步，**不重试、不换参重试**。

| 一站式内部步骤 | 分步回退实现 | 读取 |
|---|---|---|
| 1. 尺寸与对数 | 🔴 **先调 `GetMissileDimensions`**（MCP，平台已实时提供全部工具，无需分组开关）取弹体 D / D_tail / D_surface / R；🔴 **弹翼按对取 `wings[N−1]`** 的 `root_chord` / **`thickness`**。分割前置 **G7**、按对取值 **G6**、单位 **G4** | 事实中心 §2 |
| 2. 短边/长边分类 | 查 `wingSideSurface1` ~ `wingSideSurface3` 判定弹翼对数；厚度/根弦长由接口值算出 | 本文「各位置参数」 |
| 3. 分布设置 | `UGReDimensionConfigDistribution` / `UGReDimensionSmoothDistribution`（参数格式 `"headRate,headLayer,tailRate,tailLayer"`）；匹配对边用 `UGReDimensionMatch` | 见下「四个位置」 |
| 4. 创建各向异性线组（type=1） | `GenerateANisoDomainGrid(anisoGroupsJson)` — 一次传全部组 | 见下 JSON 构造 |
| 5. 各向异性域生成（type=0, generateType=2，**含翼后缘面**） | 同上，`GenerateANisoDomainGrid` 一次下发（后缘面一并纳入，增长率取窄面 1） | 见下 JSON 构造 |
| ~~弹尾加密~~ | 🔴 **不在回退范围**（新工具不含独立的弹尾步骤）——弹尾面已含在 `bodyTailJunction` 面集内，**不存在对应的后续工具，不得另行补做** | — |

> ✅ **无「狭长面」步骤**：后缘面只在步骤 5 做各向异性（`generateType=2`），**不调用 `GenerateLongAndNarrowFaceGrid`**，也**不存在独立的「后缘处理」阶段**。

### 步骤 3「分布设置」的四个位置

🔴 **逐对处理**：对 N=1/2/3 **各跑一遍**，每对按**该对**的 `thickness` 与 `root_chord` 算值（事实中心 G6）。

**通用约定（四个位置共用，下文不再重复）**：

- 🔴 **真实形参只有 5 个**：`UGReDimensionConfigDistribution(ids, headspace, tailspace, params, mindValue)`。增长率与层数打包进 `params` 字符串（严格格式 `"headRate,headLayer,tailRate,tailLayer"`）；**没有** `disFunc` / `headRate` / `headLayer` 等独立形参，分布类型由所选工具（Config / Smooth / Average）决定。
- 🔴 **先读原值再设分布**：`GetConnectorsStartAndEndUnitLenth` 必须在 `UGReDimensionConfigDistribution` **之前**调用，否则原值被覆盖再也取不到。
- **取值**：`edgeSpacing = 0.1 × wings[N−1].thickness`；`mindValue = 0.02 × wings[N−1].root_chord`（🔴 均按对，事实中心 §2）。
- **定位**：按子组名取 `domain[].ids`，`GetConnectorsByDomains` **一次传全部面 ID** 取并集/交集，**禁止逐条循环**（主 Skill 纪律 3）。⚠️ 不存在 `GetGroupDomainIds` 这类 helper。
- 收尾按需：`UGReDimensionMatch`（对边匹配）、`UGReDimensionSmoothDistribution`（平滑过渡，参数同 Config）。

**① 窄面弦向**（前缘 `wingLeadingEdgeN` / 后缘 `wingTrailingEdgeN` / 翼梢 `wingTipN`）

| 形参 | 值 |
|---|---|
| `ids` | 该窄面组的弦向网格线 |
| `headspace` / `tailspace` | **均为 `edgeSpacing`**（两端都写 `0.1×该对厚度`） |
| `params` | `"1,50,1,50"` |
| `mindValue` | `0.02 × 该对根弦长` |

> 🔴 侧面（`wingSideSurfaceN`）不在此位置——侧面增长率 **1.2**，见 ④。
> 完成判据：前缘与梢部厚度方向点数均 **≥ 7**。
> 仅有 `mindValue` 需沿展向分段：三角翼（无 `wingTipN`）不分段，一律 `0.02×C_root(N)`；梯形翼按 C_tip(N) 分段。

**② 前缘线展向**（`wingLeadingEdgeN ∩ wingSideSurfaceN` 的公共边，通常多根）

**只处理最两端的两根**，中间段一律保持原分布不动：

| 类型 | 判定依据 | 写端 | 另一端 |
|---|---|---|---|
| 类型一 | 与 `fuselage` 网格面**共点**的那根 | 根部端 = `edgeSpacing` | 原值 |
| 类型二 | 与 `wingTipN` 网格面**共点**的那根；三角翼无 `wingTipN` 时取与侧面自由梢边相邻的**最外侧端点**所在那根 | 梢部端 = `edgeSpacing` | 原值 |

- 🔴 **先判端再传参**：共点端落在 start → `headspace=edgeSpacing`、`tailspace=原值`；落在 end → 反之。**切勿两端都写 `edgeSpacing`**。
- `params` = `"1,50,1,50"`（前缘属窄面，增长率 1）；`mindValue` = `0.02 × 该对根弦长`。
- 🔴 **共点判定只比对网点 ID（`pointID`）**，不得用坐标近似比较。

**③ 翼身结合处**（绕翼一圈 = `(wingSideSurfaceN ∪ wingLeadingEdgeN ∪ wingTrailingEdgeN) ∩ fuselage`）

| 形参 | 值 |
|---|---|
| `ids` | 结合边（逗号分隔） |
| `headspace` / `tailspace` | **原值，不修改**（本位置的核心约束） |
| `params` | `"1.2,50,1.2,50"` |
| `mindValue` | `0.02 × 该对根弦长` |

🔴 **聚合近似规则**：结合边常达几十条，逐条传原值调用量不可行，但**禁止全量取平均**（短过渡边会被放大几十倍、制造畸形单元）。读一次全量后按值域分 3 组，**每组一次调用**：

| 组 | 原值域 | 代表值 |
|---|---|---|
| 短过渡边 | < 1 | **0.3** |
| 中段边 | 1 ~ 10 | **5** |
| 长分布边 | > 10 | **15** |

≤8 条时直接逐条传原值（更准，不启用聚合）。`note` 记录分组与代表值，如 `junction:[0.3×12, 5×9, 15×17]`。

**④ 翼侧面**（`wingSideSurfaceN`）：按上方「各位置参数」表翼侧面行处理（首层 `0.1×厚度`、增长率 **1.2**、层数 50、中间值 `0.02×根弦长`），或在步骤 5 用 `generateType=2` 覆盖。

**`GenerateANisoDomainGrid` 的 `anisoGroupsJson` 构造**（每个各向异性组一个元素，一次传全）：

```json
[{"objects":[{"domainID":<面ID>,"connectorIDs":[<线ID>,...]}],
  "firstHigh":<首层高度>,"growthRate":<增长率>,"controlLayer":50}]
```

- `firstHigh`：**一律取 `0.1 × 该对弹翼厚度`**（窄面、侧面、结合处全部相同）——**不得用 `0.005×当地弦长`**
- `growthRate`：**窄面（前缘/后缘/翼梢）＝ 1**；**侧面 / 结合处 ＝ 1.2**；`controlLayer`：50
- ⚠️ 参数名以**实时 Schema** 为准；若 `GenerateANisoDomainGrid` 不可用，退 `UGReDimensionConfigDistribution` 设分布兜底；仍失败则该阶段 `skipped` + `note`。
> ✅ **不做狭长面**：后缘面不调用 `GenerateLongAndNarrowFaceGrid`，只走 `generateType=2` 各向异性。

### 弹身侧分步回退（`MissileBodyAnisoProcessBodyAnisotropy` 返 `failed` 时）

两个线组一次下发，取值按事实中心 §2.3 的 A~E 分类：

| 一站式内部步骤 | 分步实现 |
|---|---|
| 1. 尺寸 | 🔴 **先调 `GetMissileDimensions`**，取 `body_diameter_tail`（mm） |
| 2. 分类 A~E | 按事实中心 §2.3 的定义逐条判定（分组 `fuselage` / `tail` / `nose` / `wing*N`） |
| 3. 分布设置 | `UGReDimensionSmoothDistribution`，`params="1.2,50,1.2,50"`；🔴 中间值 A / B / E **统一 `0.05 × 弹尾口径`** |
| 4–5. 线组 + 域生成 | `GenerateANisoDomainGrid(anisoGroupsJson)` 下发两组：`bodyTailJunction` 的 `firstHigh` = A 类线端间距；`bodyNoseJunction` 的 `firstHigh` = D 类线首尾端间距平均值。**均** `growthRate` 1.2、`controlLayer` 50 |

> 🔴 层数取 **50**（事实中心 §2.3）——`"1.2,10,1.2,10"` 的写法不采用。

## 前置条件

1. 表面网格已生成（推荐 `MissileSurfMeshGenerate`）
2. 弹翼**带序号子面分组**已存在（`wingSideSurfaceN`、`wingLeadingEdgeN`、`wingTrailingEdgeN` 等，N = 1/2/3）— 🔴 **本条仅约束弹翼工具**；弹身工具只需 `fuselage` / `tail` / `nose`，第 1 条（先弹身）不受本条影响
3. 🔴 **`GetMissileDimensions` 已调用**（尺寸写回 `SPIDER::Data`，含**按对**的
   `m_wingRootChords` / `m_wingThicknesses`）——一站式工具第 1 步守卫依赖它，未调用会直接 `failed`
4. 🔴 **一站式工具自身可用（判据唯一）**：只看 `MissileBodyAnisoProcessBodyAnisotropy` / `MissileWingAnisoProcessWingAnisotropy` **自己**的返回值 —— 返回 `status` 为 `"success"` / `"failed"` 即接口可用；返回恒定值/空（不可用）才整阶段 `skipped` + `note`、`不回退`（主 Skill「工具可用性判定」表）。
   ⚠️ 🔴 **不得因 `GetConnectorsByDomains` 返回兜底值整阶段 `skipped`**（2026-11-01 修正）：一站式工具**后端自行取线**，Agent 侧并不调用该查询；该判据**仅适用于下面的分步回退路径**（回退是手工查网格线，才必须依赖它）。拿它去否决一站式路径＝把本来能成功跑完的阶段误判成"没做"。

## 完成标准

- 🔴 **`MissileBodyAnisoProcessBodyAnisotropy`（弹身）已先调用且 `status` 为 `"success"`**
  —— 然后是 `MissileWingAnisoProcessWingAnisotropy`（弹翼）
- 🔴 **`MissileWingAnisoProcessWingAnisotropy` 返回 `status` 为 `"success"`**（🔴 **只看 `status`，不做任何返回后核验**）
  —— 两个工具都做完、且**按「先弹身、后弹翼」顺序**，本阶段才算完成；漏调弹身 = 弹身没有各向异性
- 弹翼网格面已生成各向异性网格
- 后缘面已做各向异性（`generateType=2`，增长率 1）—— 三角翼/梯形翼一视同仁
- 弹身两处结合处（`bodyTailJunction` / `bodyNoseJunction`）已生成各向异性网格
- ⚠️ **弹尾独立加密不属本阶段完成标准**——**无此步骤**：弹尾面已含在 `bodyTailJunction` 面集内一并处理，不存在后续独立工具
