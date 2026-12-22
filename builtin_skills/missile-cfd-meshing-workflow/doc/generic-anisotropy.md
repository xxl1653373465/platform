---
name: generic-anisotropy
description: 机型无关的各向异性网格分步执行手册。当用户指定「哪些位置需要做各向异性」并已提供分组名与尺寸时使用，通过通用原语一步步完成各向异性，不调用任何一站式各向异性工具。适用于导弹、飞机、滑翔体等任意已完成部件分割与表面网格的模型。
aliases: [通用各向异性, 各向异性分步, 各向异性通用流程, generic anisotropy, 各向异性手动设置, 分步各向异性]
tags: [CFD, 网格, 各向异性, 通用, 机型无关]
category: generic
version: 1.0.0
author: GridStarAgent
allowed-tools: []
---

# 通用各向异性分步执行手册

> 🔴 **本 Skill 的目标**：无论换什么模型，只要上游（识别/分类）已产出正确的分组名、
> 且用户告知「哪些位置需要做各向异性」，本 Skill 就能一步步走完各向异性。
> **不需要为每个机型改一次工具**。

> 🔴 **硬性纪律：不调用任何一站式各向异性工具**。
> 禁调：`WingAnisoProcessWingAnisotropy` / `NacelleAnisoProcessNacelleAnisotropy` /
> `TailAnisoProcessTailAnisotropy` / `RemainingAnisoProcessRemainingAnisotropy` /
> `MissileWingAnisoProcessWingAnisotropy` / `MissileBodyAnisoProcessBodyAnisotropy`。
> 只使用本文列出的**通用原语**（查询 + 分布 + 建线组 + 生成）。

---

## 0. 原理：为什么一套流程能通吃

各向异性在底层只有 **3 个原语**，**全部是纯 ID 运算**：

| 原语 | 作用 | 关键性质 |
|---|---|---|
| **P1** `ReDimension` | 摆分布（端间距/增长率/层数/中间值） | 按网格线 ID 操作 |
| **P2** `UGNewANisoDomain` | `type=1` 建线组；`type=0` 生成 | 按网格面 ID 操作 |
| **P3** 数据查询 | 组→面、面→线、线的端点/端间距 | SGGridFrame 内存直读 |

🔴 **两条通用性基石**（不看坐标、不看朝向、不认部件名）：

1. **两个面共用同一条 Connector ID ⟺ 拓扑相邻**
   → 所以「A 面组与 B 面组的交线」= `线集(A) ∩ 线集(B)`，**纯 ID 集合运算**。
2. **共点 ⟺ 线端点 pointID 相同**
   → **整数比较，不用坐标**。

**五步骨架**：

```
① 尺寸  →  ② 线分类  →  ③ 摆分布  →  ④ 建各向异性线组  →  ⑤ 生成各向异性
  数值       线集/面集       P1            P2 type=1            P2 type=0
```

> 🔴 **顺序不可交换**（③必须早于④）：步骤④的 `firstHigh` 常常是**从步骤③刚设好的
> 伙伴线端间距里读出来的**。**分布被覆盖后原值就再也读不到了。**

---

## 1. 运行前：需要拿到的 3 组输入

**本 Skill 不做识别、不做分类、不猜几何。** 缺任何一组就停下来问用户，**不得反推**。

| # | 输入 | 说明 | 谁提供 |
|---|---|---|---|
| **I1** | **分组名清单** | 分组名 → 语义角色。例：`fuselage`=弹身、`wingLeadingEdgeN`=第 N 对翼前缘面 | 上游分割阶段产出 |
| **I2** | **尺寸** | 一组标量/按序数组，供③④算参数 | 尺寸接口或用户 |
| **I3** | **位置清单** | **「哪些位置要做各向异性」**+ 每处的（首层高度, 增长率, 层数, 中间值） | 🔴 **用户明确告知** |

🔴 **I3 是本 Skill 的输入原点**。用户说「这里要做各向异性」，本 Skill 负责把它翻译成
「线分类规则 → 分布参数 → 线组 → 生成」。

**I3 的推荐提问格式**（若用户未给全，按此追问）：

```
1. 做各向异性的位置有哪些？（例：翼前缘面、翼后缘面、翼侧面、翼身结合处…）
2. 每个位置用哪些【分组名】定位？（例：wingLeadingEdge1、wingSideSurface1…）
3. 每个位置的参数：首层高度 = ？×【哪个尺寸】；增长率 = 1.0 还是 1.2；层数 = ？；中间值 = ？×【哪个尺寸】
```

### 分组名映射的通用构造法

多数机型的部件分组名形如 `基名 + 序号`。**序号 = 第几套同类部件**（第 N 对翼等）。
按序探测：从 N=1 递增，**取到空为止**。

```
例（导弹）：wingLeadingEdge1 / wingTrailingEdge1 / wingSideSurface1 / wingTip1
          → 若 wingSideSurface2 存在则还有第 2 对，依此类推
```

🔴 **`GetSpliteAssemlyDomainsBatch` 走的是精确字符串等值比较，无模糊匹配**。
分组名差一个字符就命中不到 → 返回空 → 触发 §6 地雷 1（静默假成功）。
**每次取组后必须校验非空。**

---

## 2. 工具可用性

平台已实时提供全部工具（查询 / 分布 / 建线组 / 生成），无需分组开关，直接按实时 Schema 调用即可。

---

## 3. 五步执行

### 步骤①：尺寸

**做法**：取 I2 的数值，供③④使用。**不修改模型。**

- 尺寸来源由机型决定（例：导弹用 `GetMissileDimensions()`，需另启 `missile` 分组）。
- 🔴 **单位以接口返回为准，禁止自行换算**（导弹接口返值已是 mm）。
- 🔴 **按序数组要「按对应件取值」**：第 N 对翼一律取 `数组[N−1]`，**不得各对共用**。

**自检**：所有要用到的尺寸都 `> 0`。有 0 或负值 → 停止，报告缺哪个尺寸。

---

### 步骤②：线分类 —— **本流程唯一需要「懂模型」的地方**

**做法**：全部是**纯 ID 集合运算**。

#### 2.1 三个查询原语

| 目的 | 调用 | 返回 |
|---|---|---|
| 组名 → 面集 | `GetSpliteAssemlyDomainsBatch(group_names)` | `{"groups":[{"groupName":..,"domain_ids":[..]}]}` |
| 面集 → 线集 | `GetConnectorsByDomains(domain_ids)` | `{"domains":[{"domain_id":..,"connector_ids":[..]}]}` |
| 线集 → 端点 ID | `GetStartAndEndPointByConnectors(connector_ids)` | `{"connectors":[{"id":..,"start_point":{"pointID":"12",..},"end_point":{..}}]}` |
| 线集 → 端间距 | `GetConnectorsStartAndEndUnitLenth(connector_ids)` | `{"connectors":[{"id":..,"start":12.2,"end":55.4}]}` |

> 🔴 **`GetConnectorsByDomains` 一次传全部面 ID**，用返回结果做并集，**禁止逐条循环调用**。

#### 2.2 集合运算法则

```
线集(组G)   = ⋃ GetConnectorsByDomains(面集(G)).connector_ids
交线 A∩B    = 线集(A) ∩ 线集(B)            ← 拓扑相邻
「只属于A」  = 线集(A) − ⋃(其它所有组的线集)  ← 差集
合并 A∪B    = 线集(A) ∪ 线集(B)
共点(X,Y)   = X 的端点 pointID ∈ Y 的全部端点 pointID 集合（整数比较）
```

🔴 **「只属于」= 差集**（用该组线减去**所有其它相关组**的线，含基准组）。
🔴 **「共点」与「交线」不能互换**：共点看端点 ID，交线看同一条线 ID。

#### 2.3 产出

每个位置一份：`该位置的线集`、`该位置的面集`（③④要用）。

**面集怎么定**——由 I3 决定。通用规则：

```
位置在【面 P】上做各向异性 → 面集 = 组(P)
位置在【A 与 B 的结合处】  → 面集 = 组(A) ∪ 与这些线相邻的组(B) 的面
```

> **「与这些线相邻的面」取法**：候选面里，凡**拥有至少一条给定线**的即入选。
> 即 `{ d ∈ 候选面 | 线集(d) ∩ 给定线集 ≠ ∅ }`。

---

### 步骤③：摆分布（P1）

**做法**：对第②步分出的每一类线，调一次分布工具。

| 需求 | 工具 |
|---|---|
| 双曲正切（只给首尾端间距） | `UGReDimensionSHyperbolicTangent(ids, headspace, tailspace)` |
| 增长分布 + 给定中间值 | `UGReDimensionSmoothDistribution(ids, headspace, tailspace, params, mindValue)` |
| 自定义分布 | `UGReDimensionConfigDistribution(ids, headspace, tailspace, params, mindValue)` |
| 沿用目标线分布 | `UGReDimensionMatch(ids, targetId)` |
| 平均分布 | `UGReDimensionAverageDistribution(ids)` |

- 🔴 **`params` 严格格式 `"首率,首层,尾率,尾层"`**，例 `"1,50,1,50"` / `"1.2,1.2,50,50"`。
- 🔴 **`ids` 用逗号拼接，一次传全部**，禁止逐条循环。
- 🔴 **先读原值再设分布**：`GetConnectorsStartAndEndUnitLenth` 必须在分布调用**之前**，
  否则原值被覆盖、再也取不回来。

#### 「只改一端、另一端保持原值」的做法

分布工具的参数恒为 `[<数值>]` 格式，**无法表达「该端不动」**。操作做法：

```
1. 先调 GetConnectorsStartAndEndUnitLenth(ids) 读回原值 {start, end}
2. 需要改的一端 → 传新值
3. 需要不动的一端 → 把【刚读到的原值】原样传回
```

🔴 **必须先读后写**，顺序颠倒就读不到了。

**自检**：每条线都要有一次成功的分布调用；有失败 → 记录在线 ID，停止后续步骤。

---

### 步骤④：建各向异性线组（P2 type=1）—— **本流程的核心**

**做法**：把「线 × 面」展开成**等长的逐对数组**，**一次下发全部组**。

#### 4.1 关键概念：Range 是 (Connector, UGDomain) 二元组

🔴 **同一条线在不同面上可以有不同的参数**。

这正是「一条窄面交接线各写两份」的原理：写在窄面自己上的那份用 `growthRate=1`，
写在宽面（侧面）上的那份用 `growthRate=1.2`，**两份的首层高度完全相同**。
这样交接处两侧同高，而宽面侧能按增长率放大。

#### 4.2 调用

`GenerateANisoDomainGrid(anisoGroupsJson)`（`generation` 分组）

🔴 **JSON 必须展平成「一个 object = 一个 domainID + 恰好一条 connectorID」**：

```json
[
  {"objects":[
      {"domainID":101,"connectorIDs":[201]},
      {"domainID":102,"connectorIDs":[201]},
      {"domainID":103,"connectorIDs":[202]}
   ],
   "firstHigh":0.35,"growthRate":1.2,"controlLayer":50}
]
```

**展开规则**：对每条线，在每个「拥有它的目标面」上各生成一个 object。
等价于：`{(d, c) | d ∈ 面集, c ∈ 线集, c ∈ 线集(d)}`。

🔴 **为什么必须展平**：后端把每个 object 的 domainID 收进一个列表、connectorIDs 收进另一个列表，
拼成两个**平行数组**并按 `connectorIDs.size()` 同步索引 `domainIDs[i]`。
**object 里带 ≥2 条线就会造出不等长数组 → 越界读**。

#### 4.3 字段

| 字段 | 含义 | 取值 |
|---|---|---|
| `firstHigh` | 首层高度 | 由 I3 给出（例：`0.1 × 该件厚度`） |
| `growthRate` | 增长率 | **必须 ∈ [1.0, 2.0]**；`1.0` 合法（窄面就用它） |
| `controlLayer` | 控制层数 | 由 I3 给出（例：50） |

🔴 **一条窄面交接线各写两份**：窄面侧 `growthRate` 取窄面值，宽面侧取宽面值，**两份 `firstHigh` 相同**。

#### 4.4 🔴 一次凑齐所有组

`GenerateANisoDomainGrid` 内部的组列表是 **swap 不是 append** ——
**分多次调用时，后一次会整体顶掉前一次**。

→ **多部件必须一次凑齐所有组再发**。**一次调用，一个 JSON 数组装下所有组。**

**自检**：返回 `true`。返回 `false` → 停止，按 §6 排查参数（组名/增长率越界/数组长度）。

---

### 步骤⑤：生成各向异性（P2 type=0）

**做法**：对第④步各组的面集下发生成。**不吃线，只吃面集 + 一个增长率。**

脚本形态：`[0][domainIDs][2][1][1][growthRatio]`

🔴 **调用 `GenerateAnisoDomainGridType2(domain_ids, growth_ratio)`**
（本步骤依赖该 MCP，见 §5）。

**分批规则**：一次只能给**一个** `growthRatio` → **按增长率分批调用**。

```
增长率 1.0 的那些组的面集 → 一次调用
增长率 1.2 的那些组的面集 → 另一次调用
```

🔴 **空面集不得算成功**：面集为空 → 说明分组名没命中 → **判为失败**，不得当作成功放行
（否则会出现「返回 success 但网格根本没生成」）。

**自检**：每个批次的面集非空，且返回 `true`。

---

## 4. 完整实例（导弹，可直接照做）

**输入**（用户告知）：

- **I1 分组名**：`fuselage`=弹身、`tail`=弹尾、`nose`=弹头、
  `wingLeadingEdgeN`=第 N 对翼前缘面、`wingTrailingEdgeN`=后缘面、
  `wingSideSurfaceN`=侧面、`wingTipN`=翼梢面（仅梯形翼有）
- **I2 尺寸**：`GetMissileDimensions()` → `body_diameter_tail`、`wings[N−1].thickness` / `.root_chord`
- **I3 位置**：翼前缘面、翼后缘面、翼梢面、翼侧面、翼身结合处；弹身两处结合处

### 4.1 步骤①②：分类

**翼身两侧**

```
bodyDoms  = 面集(fuselage) ∪ 面集(tail)          # 基准组
leCn/teCn/sideCn/tipCn = 线集(前缘/后缘/侧面/翼梢)
bodyCn    = 线集(bodyDoms)

短边5类：leBody = leCn∩bodyCn;  leTip = leCn∩tipCn;  tipTe = tipCn∩teCn
         teBody = teCn∩bodyCn;  leTe  = leCn∩teCn
长边7类：onlyLe  = leCn − (teCn∪sideCn∪tipCn∪bodyCn)     # 差集
         onlyTip = tipCn − (leCn∪teCn∪sideCn∪bodyCn)
         onlyTe  = teCn − (leCn∪sideCn∪tipCn∪bodyCn)
         leSide = leCn∩sideCn;  tipSide = tipCn∩sideCn;  teSide = teCn∩sideCn
         sideBody = sideCn∩bodyCn
```

**弹身**（注意 A/B/E 用共点、C/D 用交线）

```
A = 属于 fuselage，且与【tail】和【翼后缘】同时共点
B = 属于 fuselage，且与【翼前缘】和【翼后缘】同时共点
C = 线集(tail) ∩ 线集(fuselage)
D = 线集(nose) ∩ 线集(fuselage)
E = 属于 fuselage，且与【nose】共点
```

### 4.2 步骤③：分布

```
翼（每对，按该对 thickness / root_chord）
  edgeSpacing = 0.1 × thickness
  midValue    = 0.02 × root_chord
  短边 → UGReDimensionSHyperbolicTangent(短边, edgeSpacing, edgeSpacing)
  长边 → UGReDimensionSmoothDistribution(长边, edgeSpacing, edgeSpacing, "1.2,1,1.2,1", midValue)

弹身
  midValueBody = 0.05 × body_diameter_tail
  A/B → UGReDimensionSmoothDistribution(A/B, 端间距, 端间距, "1.2,50,1.2,50", midValueBody)
  E   → 共点端取 D 的首尾端间距平均值，【另一端传回原值】
```

### 4.3 步骤④：建线组（每对翼 2 组 + 弹身 2 组，**一次全发**）

| 组 | 线 | 面 | firstHigh | growthRate | layer |
|---|---|---|---|---|---|
| `wingNarrowN` | 短边 + onlyLe + onlyTip + onlyTe + leSide + tipSide + teSide | 前缘面 ∪ 翼梢面 ∪ 后缘面 | `0.1×thickness` | **1.0** | 50 |
| `wingBroadN` | leSide + tipSide + teSide + sideBody | 翼侧面 ∪ 与这些线相邻的弹身面 | **同上** | **1.2** | 50 |
| `bodyTailJunction` | A ∪ B ∪ C | 与弹尾相交的弹身面 ∪ 弹尾面 | A 类线端间距 | 1.2 | 50 |
| `bodyNoseJunction` | D | 弹头面 ∪ 其余未处理的弹身面 | D 类线首尾端间距平均值 | 1.2 | 50 |

> 🔴 `bodyNoseJunction` 的「其余未处理的弹身面」= `弹身面 − 与弹尾相交的那批`。
> 🔴 **首层高度取不到正值时**退 `0.05 × 弹尾口径` 兜底，**不报错、不失败**（避免 0 首层）。

> 🔴 `wingBroadN` 的线集**不含** `onlyLe`/`onlyTip`/`onlyTe`
> —— 通用宽面组不得写窄面专属线，**但侧面侧那份 Range 必须存在**（见 4.1 的 N 概念）。
> 🔴 弹翼**逐对**处理，每对按**该对**的 thickness 算参数。

### 4.4 步骤⑤：生成

```
GenerateAnisoDomainGridType2(wingNarrow* 的面集 ∪ bodyTailJunction ∪ bodyNoseJunction 的面集, 1.0 或 1.2)
```

按增长率分批：窄面组 1.0 一批；宽面组 + 弹身两组 1.2 一批。

---

## 5. 🔴 依赖的 MCP：现有的 / 待注册的

### 5.1 现有的（今天就能用）

| 分组 | 工具 | 步骤 |
|---|---|---|
| `query` | `GetSpliteAssemlyDomainsBatch` | ② |
| `query` | `GetConnectorsByDomains` | ② |
| `query` | `GetStartAndEndPointByConnectors` | ②③ |
| `query` | `GetConnectorsStartAndEndUnitLenth` | ②③ |
| `mesh` | `UGReDimensionSHyperbolicTangent` | ③ |
| `mesh` | `UGReDimensionSmoothDistribution` | ③ |
| `mesh` | `UGReDimensionConfigDistribution` | ③ |
| `mesh` | `UGReDimensionMatch` | ③ |
| `mesh` | `UGReDimensionAverageDistribution` | ③ |
| `generation` | `GenerateANisoDomainGrid`（type=1） | ④ |

> ✅ **步骤①②③④ 今天就能跑通**（④ 需按 §4.2 展平 JSON）。
> ⚠️ 另有 `GenerateLongAndNarrowFaceGrid`，它是 `generateType=1`（**狭长面**），
> **不是各向异性**，别混用。

### 5.2 待注册（缺失项）

| # | 缺失 | 影响 | 建议签名 |
|---|---|---|---|
| **G1** | **type=0 生成端点** | 🔴 **步骤⑤无端点，通用路径走不到底** | `GenerateAnisoDomainGridType2(domain_ids: list[int], growth_ratio: float)` |
| **G2** | 分布工具支持「该端保持原值」 | 只改一端需绕道（§3 步骤③），端间距精度略降 | 分布工具 `headspace`/`tailspace` 支持空串 → 产出 `[]` |

**G1 就绪后的调用约定**：

```
GenerateAnisoDomainGridType2(domain_ids=[...], growth_ratio=1.2)
→ 内部脚本：[0][domain_ids][2][1][1][growth_ratio]
→ 返回 "true" / "false"
```

**G1 未就绪时的临时替代**：该步骤 `skipped` + `note` 记录「步骤⑤待 G1 注册」，
**不得改用一站式工具兜底**（违反本 Skill 硬性纪律）。

---

## 6. 地雷清单与自检

| # | 地雷 | 后果 | 规避 |
|---|---|---|---|
| 1 | **空集合算成功** | 分组名不匹配 → 空面集 → 返回 success 但**网格没生成** | **每次取组后校验非空**；步骤⑤空面集判失败 |
| 2 | **分组名精确匹配，无模糊** | 差一个字符就命中不到 | 用 `GetSpliteAssemlyDomainsBatch` 先确认组存在 |
| 3 | **type=1 组列表是 swap 不是 append** | 分次下发 → 前面的组被顶掉 | **一次凑齐所有组再发** |
| 4 | **type=1 的 domainIDs/connectorIDs 是平行数组** | 长度不等 → **越界读** | **每个 object 只带一条 connectorID** |
| 5 | **分布顺序颠倒** | 先设分布再读原值 → 原值已丢 | **先读后写** |
| 6 | **`growthRate` 越界** | 不在 [1.0, 2.0] → 直接失败 | 参数落在区间内；1.0 合法 |
| 7 | **同一条线的两份 Range 参数写反** | 交接处网格错乱 | 两份 `firstHigh` 相同，仅 `growthRate` 不同 |
| 8 | **按序数组各对共用** | 第 2 对用了第 1 对的尺寸 | 严格 `数组[N−1]` |

**通用补充**：已记为各向异性（generateType=2）的面**不会被后续 type=0 降级** ——
所以「先做窄面、再补其它面」的顺序是安全的，不会把已做好的面冲掉。

### 执行前自检单

```
[ ] I1 分组名清单已确认，且每个组名都返回非空面集
[ ] I2 尺寸全部 > 0，按序数组按对应件取值
[ ] I3 位置清单与参数已由用户明确给出
[ ] 已确认不调用任何一站式各向异性工具
[ ] 步骤③ 在分布前读了原值
[ ] 步骤④ 一次下发全部组，JSON 已展平
[ ] 步骤⑤ 按增长率分批，且每批面集非空
```

---

## 7. 完成标准

- 步骤①②③④全部成功；
- 步骤⑤（或 G1 就绪后的 `GenerateAnisoDomainGridType2`）对每个增长率批次返回 `true`，
  且**每批面集非空**；
- 用户指定的**每个位置**都有对应的各向异性组，且都已进入步骤⑤的面集。

> 🔴 **失败即停**：任一步失败 → 停止后续步骤，`note` 记录卡在哪一步、哪个组、哪些 ID，**不重试、不换参重试**。
