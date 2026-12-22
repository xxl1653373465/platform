# 各向异性通用分步手册（机型无关）

> 🔴 **本文件属于 `doc/`（开发期资料）** —— 是「如何造一个通用各向异性 Skill」的设计文档，不是运行依据。
> 🔴 **顺序不可交换**（步骤③必须在④之前）：
> 因为步骤④的 `firstHigh` 常常是**从步骤③刚设好的伙伴线端间距里读出来的**
> （`MissileBodyAnisotropicProcessor.cpp:565` `PartnerEndSpacingAtSharedPoint(c, teCnAll, nullptr)`）。
> **分布被覆盖后原值就再也读不到了。**

> 🔴 **每一步都是自给自足的**：6 个 Processor 里 `CollectWingPairs()` / `CollectBodyLineData()`
> 被步骤②③④⑤**各自重跑一次**，**无内存中间态依赖**
> （`MissileWingAnisotropicProcessor.cpp:452, 502, 633, 719`）。
> 这就是它能拆成独立 MCP、也能从任意一步回退的原因。

---

## 1. 设计目标

无论换什么模型，**在识别/分类解决了之后，各向异性这一步只用一个通用 Skill 就能走完**，
**不用「换个模型就改一次」**，且**不调用任何一站式各向异性工具**（`*AnisoProcess*`）。

把现有 6 个 Processor（飞机主翼/尾翼/吊舱/导弹弹翼/导弹弹身/剩余面）全部拆开对比后可以确认：
**它们跑的是同一套五步骨架，差异只在「分组名 → 面集/线集/参数」的映射上**。
本文把这套骨架抽出来，写成机型无关的分步做法。

---

## 2. 五步骨架总览

```
① 尺寸        →  ② 线分类  →  ③ 摆分布  →  ④ 建各向异性线组  →  ⑤ 生成各向异性
   数值            线集/面集      P1 分布        P2 type=1            P2 type=0
```

底层其实只有 **3 个原语**（全部在 `GridStar/code/UGctrl/`）：

| 原语 | 文件 | 作用 |
|---|---|---|
| **P1** `ReDimension` 脚本 | `UGReDimensionCtrl.cpp` | 摆分布（端间距 / 增长率 / 层数 / 中间值） |
| **P2** `UGNewANisoDomain` 脚本 | `UGNewANisoDomainCtrl.cpp` | `type=1` = 建线组；`type=0` = 生成 |
| **P3** 数据查询 | SGGridFrame 内存直读 | 组→面、面→线、线的端点/端间距 |

> 🔴 **P3 是纯 ID 运算**：共点判定是 **pointID 整数比较，不用坐标**；
> 拓扑相邻判定是 **Connector ID 集合运算，不看朝向、不用坐标**。
> **这就是整套流程能跨机型的根本原因。**

五步的执行纪律：

| # | 步骤 | 关键约束 |
|---|---|---|
| ① | 尺寸 | 只读，不改模型 |
| ② | 线分类 | **唯一需要「懂模型」的地方**（机型适配层在这里） |
| ③ | 摆分布 | 🔴 **必须早于④**（§头注）；🔴 **先读原值再写** |
| ④ | 建线组 | 🔴 **一次凑齐所有组**；🔴 **JSON 必须展平**（§4④） |
| ⑤ | 生成 | 🔴 **按增长率分批**；🔴 **空面集判失败** |

---

## 3. 输入端：通用流程只需要这 3 样东西

换机型时，**只有这里的「值」变，流程不变**：

| # | 输入 | 形式 | 例子（导弹） |
|---|---|---|---|
| **I1** | **分组名清单** | 组名 → 该组的语义角色 | `fuselage`=弹身, `wingLeadingEdgeN`=前缘面, `wingSideSurfaceN`=侧面, `wingTipN`=翼梢面, `tail`=弹尾, `nose`=弹头 |
| **I2** | **尺寸 Provider** | 一组标量/按序数组 | `m_bodyDiameterTail`（弹尾口径）; `wings[N−1].thickness` / `.root_chord` |
| **I3** | **位置声明** | 「哪个位置要做各向异性」+ 每处的（首层高度, 增长率, 层数, 中间值） | 翼前缘/后缘/翼梢/翼侧面/翼身结合处；弹身两处结合处 |

> 🔴 **用户说的「我告诉你什么地方需要做各向异性」= I3**。
> I1 由识别/分类阶段产出，I2 由尺寸阶段产出 —— **都在本流程之外，且用户保证不会错**。

---

## 4. 逐步做法（含精确调用）

### 第①步：尺寸

**输入**：I2。**输出**：后续各步要用的数值。

- 导弹现有接口：`GetMissileDimensions()`（平台已实时提供全部工具，无需分组开关），
  返回 `body_diameter_tail`、`wings[]`（按对：`root_chord` / `tip_chord` / `thickness`）。
- 🔴 **单位就是 mm，直接用，禁止再 ×1000**。
- **通用要求**：换机型时把这一层换掉即可，**②~⑤ 不受影响**。

---

### 第②步：线分类 —— **本流程唯一需要「懂模型」的地方**

**做法**：全部是 **P3 纯 ID 集合运算**，**现有 MCP 已能完整表达**。

**取数**：

| 目的 | 工具 | 返回 |
|---|---|---|
| 组名 → 面集 | `GetSpliteAssemlyDomainsBatch(group_names)` | `{"groups":[{"groupName":..,"domain_ids":[..]}]}` |
| 面集 → 线集 | `GetConnectorsByDomains(domain_ids)` | `{"domains":[{"domain_id":..,"connector_ids":[..]}]}` |
| 线集 → 端点 ID | `GetStartAndEndPointByConnectors(connector_ids)` | `{"connectors":[{"id":..,"start_point":{"pointID":"12",..},"end_point":{..}}]}` |
| 线集 → 端间距 | `GetConnectorsStartAndEndUnitLenth(connector_ids)` | `{"connectors":[{"id":..,"start":12.2,"end":55.4}]}` |

**核心运算法则**（Agent 侧自行做集合运算，等价于 C++ 侧实现）：

```
线集(组G)           = GetConnectorsByDomains(面集(G)) 的并集
A∩B                 = 交线（两组共用 → 拓扑相邻）
「只属于A」          = 线集(A) − ⋃(其它所有组的线集)
A∪B                 = 合并
共点(X, Y)          = X 的端点 pointID ∈ Y 的全部端点 pointID 集合
```

**导弹弹翼实例**（`MissileWingAnisotropicProcessor.cpp:304-372`）：

```
短边 5 类：leBody = 前缘∩弹身, leTip = 前缘∩翼梢, tipTe = 翼梢∩后缘,
           teBody = 后缘∩弹身, leTe = 前缘∩后缘
长边 7 类：onlyLe/onlyTip/onlyTe（差集）、leSide/tipSide/teSide（∩侧面）、sideBody（侧面∩弹身）
```

**导弹弹身实例**（`MissileBodyAnisotropicProcessor.cpp:404-429`）：

```
A = 属于弹身，且与【弹尾】和【弹翼后缘】同时共点
B = 属于弹身，且与【弹翼前缘】和【弹翼后缘】同时共点
C = 弹尾 ∩ 弹身                    （交线）
D = 弹头 ∩ 弹身                    （交线）
E = 属于弹身，且与【弹头】共点
```

> 🔴 **弹身 A/B/E 用「共点」、C/D 用「交线」** —— 两者不能互换。
> 共点看的是「线端点落在伙伴线的端点上」，交线看的是「同一条 Connector ID」。

**产出**：每处位置的 `线集` + `面集`（后面③④要）。

---

### 第③步：摆分布（P1）

**做法**：对第②步分出的每一类线，调一次分布工具。

| 需求 | 现有 MCP | 底层脚本 |
|---|---|---|
| 双曲正切（只给首尾端间距） | `UGReDimensionSHyperbolicTangent(ids, headspace, tailspace)` | `[6][ids][hs][ts][0][0][0]` |
| 增长分布 + 给定中间值 | `UGReDimensionSmoothDistribution(ids, headspace, tailspace, params, mindValue)` | `[6][ids][hs][ts][1][pm][1][mv][0][0]` |
| 自定义分布 | `UGReDimensionConfigDistribution(...同上...)` | `[1][ids][hs][ts][1][pm][1][mv][0][0]` |
| 沿用目标线分布 | `UGReDimensionMatch(ids, targetId)` | `[3][ids][target][0][0]` |
| 平均分布 | `UGReDimensionAverageDistribution(ids)` | `[4][ids][0][0]` |

- 🔴 **`params` 严格格式 `"首率,首层,尾率,尾层"`**，例：`"1.2,1,1.2,1"`、`"1,50,1,50"`。
- 🔴 **先读原值再设分布**：`GetConnectorsStartAndEndUnitLenth` 必须在分布调用**之前**，
  否则原值被覆盖、再也取不回来。
- 🔴 **一次传全部 ID**（用逗号拼接），**禁止逐条循环调用**。

**「只改一端、另一端不动」—— 现有 MCP 有一个硬缺口**：

后端侧的 `DoubleVariantToString` 恒产出 `[<number>]`（`JsonReceiver.cpp:2112-2124`），
**无法产出空括号 `[]`**。所以 `UGReDimensionSmoothDistribution` 等**表达不了「该端保持原值」**。

两条出路：

| 方案 | 做法 | 评价 |
|---|---|---|
| **(a) 现有工具可跑** | 先用 `GetConnectorsStartAndEndUnitLenth` 读原值，再把该端**按原值显式传回** | 今天就能用；⚠️ 端间距精确，但增长率/层数不保证与「完全不动」逐位一致 |
| **(b) 补 MCP** | 给分布类工具加 `headspace` / `tailspace` 支持**空串 → 空括号** | **推荐**，语义精确，见 §5.2 |

> 导弹弹身 E 类（「另一端不变」）与弹翼前缘展向（「只处理最两端的两根」）都依赖这个能力。

---

### 第④步：建各向异性线组（P2 type=1）—— **本流程的核心**

**做法**：把「线 × 面」展开成等长的逐对数组，一次下发全部组。

**Range 是 (Connector, UGDomain) 二元组** —— 🔴 **同一条线在不同面上可以有不同的参数**。
这正是「一条窄面交接线各写两份」的原理：写在窄面自己上的那份 `growthRate=1`，
写在翼侧面上的那份 `growthRate=1.2`，**两份 `firstHigh` 完全相同**
（`MissileWingAnisotropicProcessor.cpp:569-628`）。

**现有 MCP**：`GenerateANisoDomainGrid(anisoGroupsJson)`
（`generation` 分组；后端 `JsonReceiver.cpp:1515-1581`）。

🔴 **必须用「一个 object = 一个 domainID + 但只能带一条 connectorID」的展平格式**：

```json
[
  {"objects":[{"domainID":101,"connectorIDs":[201]},
             {"domainID":102,"connectorIDs":[201]},
             {"domainID":103,"connectorIDs":[202]}],
   "firstHigh":0.35,"growthRate":1.2,"controlLayer":50}
]
```

**为什么必须这样展平**：后端把每个 object 的 domainID 收进一个列表、connectorIDs 收进另一个列表，
最终拼成 `[domainIDs][connectorIDs]` 两个**平行数组**，而
`UGNewANisoDomainCtrl.cpp:281-296` 是按 `connectorIDs.size()` 同步索引 `domainIDs[i]` 的。

> 🔴 **两个数组长度不等 → 越界读 `domainIDs`**。
> 所以 **object 里带 ≥2 条 connectorIDs 就会造出不等长的平行数组**，
> 而源码里的 `BuildDomainConnectorPairs()`（`MissileWingAnisotropicProcessor.cpp:206-228`）
> **正是为了把「线 × 面」提前展开成等长的逐对数组而存在的**。
> **在 Agent 侧做同样的展开，就能安全使用现有 MCP。**

🔴 **type=1 的组列表是 Swap 不是 Append**：
`GroupDataList::UpdateList()` 实现为 `m_groupDatas.swap(_list)`
（`GridStar/code/gui/FunctionWidget/SettingWidget/Data/GroupDataList.cpp:47`，调用点 `UGNewANisoDomainCtrl.cpp:310`）。
**拆成「每个部件各建一次线组」会被后一次整体顶掉。多部件必须一次凑齐所有组再发。**

> 附带：`GenerateANisoDomainGrid` 写出的组名是 `未分组%1`（`JsonReceiver.cpp:1568`），
> **组名无实际意义**，不用纠结命名。

---

### 第⑤步：生成各向异性（P2 type=0, generateType=2）

**做法**：对第④步各组的面集下发一次生成。**不吃线，只吃面集 + 一个增长率。**

```
[0][domainIDs][2][1][1][growthRatio]
```

🔴 **`type=0` 在 MCP 层目前没有端点** —— 这是**整条通用路径上唯一真正缺失的接口**（见 §5.2 G1）。

**分批规则**：`type=0` 一次只能给**一个** `growthRatio`
（`MissileWingAnisotropicProcessor.cpp:703-714` `ApplyAnisoOnDomains` 每次只接一个值）
→ **按增长率分批调用**（导弹弹翼分 2 批：窄面 1.0 / 宽面 1.2；弹身 2 批，都是 1.2）。

🔴 **空面集不得算成功**：`ApplyAnisoOnDomains` 开头 `if (domains.empty()) return true;`
（`MissileWingAnisotropicProcessor.cpp:705`）—— 分组名不匹配 → 空面集 → 返回 true → 顶层 `success`，
**但网格根本没生成**。通用流程必须自己把「空面集」判为失败。

---

## 5. MCP 工具清单：现有的 / 缺的

### 5.1 现有的（够用的）

| 分组 | 工具 | 对应步骤 |
|---|---|---|
| `query` | `GetSpliteAssemlyDomainsBatch` | ② |
| `query` | `GetConnectorsByDomains` | ② |
| `query` | `GetStartAndEndPointByConnectors` | ②③ |
| `query` | `GetConnectorsStartAndEndUnitLenth` | ②③ |
| `query` | `GetDomainsByType` | ②（按物面/外场面筛） |
| `mesh` | `UGReDimensionSHyperbolicTangent` | ③ |
| `mesh` | `UGReDimensionSmoothDistribution` | ③ |
| `mesh` | `UGReDimensionConfigDistribution` | ③ |
| `mesh` | `UGReDimensionMatch` | ③ |
| `mesh` | `UGReDimensionAverageDistribution` | ③ |
| `generation` | `GenerateANisoDomainGrid`（type=1） | ④ |
| `missile` | `GetMissileDimensions` | ① |

> ✅ **第②③④步今天就能纯 MCP 跑通**（④ 需按 §4 展平 JSON）。
> 另有 `GenerateLongAndNarrowFaceGrid`，但它是 `type=0 + generateType=1`（**狭长面**，`JsonReceiver.cpp:1508-1514`），**不是各向异性**，别混用。

### 5.2 🔴 缺失的（需要新注册为通用 MCP）

| # | 缺失 | 为什么必需 | 建议签名 | 后端实现 |
|---|---|---|---|---|
| **G1** | **type=0 / generateType=2 生成端点** | 第⑤步无端点 → **通用路径走不到底** | `GenerateAnisoDomainGridType2(domain_ids: list[int], growth_ratio: float)` | 照抄 `MissileWingAnisotropicProcessor.cpp:703-714` 的 `ApplyAnisoOnDomains`，在 `JsonReceiver.cpp` 加分支 |
| **G2** | 分布类工具支持「该端保持原值」 | `[]` 空括号表达不了 → 只改一端做不到（§4 ③） | 给分布工具加 `headspace`/`tailspace` 传 `""` → 产出 `[]` | `JsonReceiver.cpp:2112` 的 `DoubleVariantToString` 加空串分支 |
| **G3** | 失败闸门 | 空面集算成功 → **静默假成功**（§4 ⑤） | 改在 `JsonReceiver.cpp` / `ModelConnection` 层 | `GetDomainsByGroup` 未命中要上报；`ApplyAnisoOnDomains` 空面集不得返回 true |

**G1 参考实现**（直接对应 `MissileWingAnisotropicProcessor.cpp:703-714`）：

```cpp
// JsonReceiver.cpp，放在 "GenerateANisoDomainGrid" 分支附近
else if("GenerateAnisoDomainGridType2" == _functionName)
{
    QJsonArray idsArray = _paramObj.value("domain_ids").toArray();
    QString ids;
    for (const auto& v : idsArray) { if (!ids.isEmpty()) ids += ","; ids += QString::number(v.toInt()); }
    double growthRatio = _paramObj.value("growth_ratio").toDouble();
    // [0][domainIDs][2][1][1][growthRatio]
    auto paramStr = QString("[0][" + ids + "][2][1][1][" + QString::number(growthRatio) + "]")
                        .toLocal8Bit().data();
    auto str = GSSCRIPT::ScriptAPI::ParamSingleToScript("UGNewANisoDomain");
    return functionGetFlag(str, paramStr);
}
```

配套 Python wrapper（`tools/generation.py`）+ 注册进 `registry.py` 的 `generation` 分组。

> **建议**：这三个都做成**机型无关**的通用端点 —— `domain_ids` 只是整数列表，
> **不带任何部件名语义**，一次注册所有机型永久受益。

---

## 6. 🔴 地雷清单（换机型时最致命）

| # | 地雷 | 后果 | 规避 |
|---|---|---|---|
| 1 | **空集合算成功** | 分组名不匹配 → 空面集 → 返回 `success`，**网格没生成**，链路一路绿灯 | 通用流程**自己**把空面集判失败 |
| 2 | **`GetDomainsByGroup` 未命中静默返回空 vector** | 无断言、无日志、无上报 | 每次取组后**校验非空** |
| 3 | **type=1 组列表是 Swap 不是 Append** | 分多次下发 → 前面的组被顶掉 | **一次凑齐所有组再发** |
| 4 | **type=1 的 domainIDs/connectorIDs 是平行数组** | 长度不等 → **越界读** | JSON 里**每个 object 只带一条 connectorID**（§4 ④） |
| 5 | **`GenerateANisoDomainGrid` 同一越界隐患** | object 带 ≥2 条线即造出不等长数组 | 同上 |
| 6 | **分布顺序** | 先设分布再读原值 → 原值已丢 | **先读后写**（§4 ③） |
| 7 | **`growthRatio` 硬校验 [1.0, 2.0]** | 越界直接 `false`；1.0 合法 | 参数落在区间内 |
| 8 | **`cellType`/`anisoCellType` ∈ {0,1}** | 越界 `false` | 通用流程固定用 `1`/`1`（与现有一站式一致） |

> 补充（非地雷但要知道）：`UGNewANisoDomainCtrl::GenerateGrid` 的 `else if (domGenerateType != 2)` 守卫
> （`UGNewANisoDomainCtrl.cpp:602-611`）—— **已记为各向异性(2)的面不会被后续 type=0 降级**。
> 所以「先做窄面、再补剩余面」是安全的，**不会把已经做好的面冲掉**。

---

## 7. 机型适配层：换模型时到底要改什么

**结论：只需要写「一张声明表 + 一个线分类函数」，五步骨架一个字不改。**

```
通用原语层（P1/P2/P3 + 五步骨架）   ← 所有机型共用，永不改
        ↑
机型适配层（每机型一个薄配置）
        ├─ I1 分组名映射     ：组名 → 语义角色
        ├─ I2 尺寸 Provider  ：从哪取标量/数组
        └─ I3 位置声明       ：每处的（线分类规则 → 参数）
```

**各向异性组声明的通用结构**（导弹弹翼实例，`MissileWingAnisotropicProcessor.cpp:569-628`）：

| 字段 | 导弹弹翼组A（窄面） | 导弹弹翼组B（宽面） |
|---|---|---|
| `name` | `wingNarrowN` | `wingBroadN` |
| `lines` | 短边 + onlyLe + onlyTip + onlyTe + leSide + tipSide + teSide | leSide + tipSide + teSide + sideBody |
| `domains` | 前缘面 + 翼梢面 + 后缘面 | 翼侧面 + 与这些线相邻的弹身面 |
| `firstHigh` | `0.1 × 该对厚度` | **同上（两侧同高）** |
| `growthRate` | **1.0** | **1.2** |
| `controlLayer` | 50 | 50 |

> 🔴 「宽面组**排除**窄面交接线」指的是**通用宽面组不得写它**，
> **而不是翼侧面侧不该有 Range** —— 翼侧面侧那份必须存在（§4 ④）。

**现有 6 个 Processor 的硬编码分组名**（换机型就是换这张表）：

- `WingAnisotropicProcessor`（飞机主翼）：`wingUpper` / `wingLower` / `wingTip` / `wingTrailingEdge` / `fuselage` / `engine` / `wingEngine` / `wingFuselage` / `wingTipInter` / `leadingEdge` / `trailingEdge`
- `TailAnisotropicProcessor`：`verticalTailLeft|Right|Tip|TrailingEdge`、`horizontalTailUpper|Lower|Tip|TrailingEdge`、`fuselage`、`tail`
- `NacelleAnisotropicProcessor`：`engineInner|Outer`、`enginePylonInner|Outer|Default|TrailingEdge`、`engineTrailingEdge`、`fuselage`、`wingUpper|Lower|TrailingEdge`
- `MissileWingAnisotropicProcessor`：拼串 `wingLeadingEdge{LE}` + N
- `MissileBodyAnisotropicProcessor`：`fuselage` / `nose` / `tail` / `wingLeadingEdge*`
- `RemainingAnisotropicProcessor`：🔴 **只认飞机的 18 个分组名做「已处理」黑名单**（`kProcessedGroups[]`）

> ⚠️ `GetDomainsByGroup()` 走 `VGSuperFace::GetSplitAssemblyGroupName()` 的
> **精确字符串等值比较**，**无模糊匹配**。分组名差一个字符就命中不到（→ 地雷 1）。

---

## 8. 新机型接入路径（用户 2026-11-04 确认的路线）

| Phase | 内容 | 收益 |
|---|---|---|
| **Phase 0** | **识别侧**：新机型 label 表 + 接远程推理（`RunInference` 的 `numClasses` 是**服务端运行时返回**，非编译期常量） | **真正的先决条件** —— 分组名对不上，地雷 1 必触发 |
| **Phase 1** | **通用地基**：① 补 G1/G2/G3；② 把 6 个 Processor 里逐字重复的 Part1/2/3 抽成 `AnisoCommon` | **一次做完所有机型受益** |
| **Phase 2** | **机型映射层**：每机型一个薄 Processor = 一张声明表 + 一个线分类函数 + 一个尺寸 Provider | 换机型只写这一层 |
| **Phase 3** | **SKILL.md**：照 `missile-anisotropic-mesh.md` 的结构写 | 运行依据 |

**为什么值得做**：算法本身（五步）**已经是通用的**，
机型差异全在「分组名 → 面集/线集/参数」的映射上。
**一旦 AI 分割能产出正确的分组名，映射层就能对上，同一个通用 Skill 就能通吃。**

**未决（需用户定）**：
- 新机型的**分割分组名清单**
- 拓扑上**有没有「机身 / 翼」的独立分界** —— 翼身融合 / 乘波体可能没有，
  则 `wingLeadingEdge ∩ fuselage` 类交线不存在 → **可能只需 1 个工具**

---

## 9. 落地为独立 Skill

本文件是**设计文档**。落地时应产出一个**机型无关**的独立 Skill：

```
GridStar/bin/res/skills/generic-anisotropy/SKILL.md
    ├─ 前置：I1 分组名清单 / I2 尺寸 / I3 位置声明（由上游阶段或用户给）
    ├─ 五步骨架（本文 §2、§4）
    ├─ 地雷清单（本文 §6）
    └─ 机型适配表（本文 §7）
```

**Skill 纪律建议**：
- **不调用任何一站式 `*AnisoProcess*` 工具**（用户明确要求）
- 顺序**由拓扑决定并写死在 Skill**（MCP 无事务）
- 参数做成**可选覆盖**（`0` / 空 = 用后端默认）
- **多部件必须一次凑齐所有组发 type=1**（地雷 3）
- **空面集判失败**（地雷 1）
- 每个位置记 `note`（分组与代表值），便于失败时定位卡在哪一步
