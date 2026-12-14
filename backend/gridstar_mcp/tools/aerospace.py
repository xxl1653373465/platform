"""GridStar 空天飞机业务域工具。

空天飞机模块专用工具函数集合。
与飞机模块（advanced.py / query.py）、导弹模块（missile.py）完全分离，不修改其任何代码。
所有函数均为 thin wrapper，通过 send_post_request 调用 GridStar 服务端（127.0.0.1:1313）。

⚠️ 当前状态：`ClassifyAerospacePlane`、`AerospacePlaneSurfMeshGenerate`、
`AerospacePlaneAnisoProcessAnisotropy`、`FinalizeHalfModel` **已实现**；
其余接口仍为**占位注册**（见 res/skills/aerospace-plane-cfd-meshing-workflow/DEVELOPMENT.md §三），
调用会返回 status="error"。后端实现后无需改 Agent 侧代码即可直接使用。
实现前请按 SKILL.md「工具与替代路径」一节走通用工具回退。
"""

from client import send_post_request


# ===== 空天飞机 advanced 类工具 =====


def ClassifyAerospacePlane(serverHost: str, serverPort: int, outputDir: str):
    """空天飞机分部件（后端接口名 ClassifyAerospacePlane）。

    🔴 **后端已改为返回写死结果**（2026-11-18）：不再做 AI 识别 —— 远程推理、
    点云采样、几何后处理、子部件细分全部移除，后端直接返回**手工划分好的
    超面分组表**并据此染色 + 建组 + 刷新模型树。

    因此：
    - **不再需要推理服务器**：`serverHost` / `serverPort` / `outputDir` 三个参数
      保留仅为签名兼容，后端已忽略其值，传默认值即可。
    - **不再产出尺寸**：不再实算 MAC / 弦长等，也不写 dimensions.json。
      空天飞机链路的尺寸本就由后端内置固定值决定（MAC = 20，见 SKILL.md
      「尺寸口径」），无需任何尺寸获取步骤。
    - 🔴 **表内 ID 是「水密性处理后的超面 ID」，换模型必须由后端整表重填**，
      否则分组会整体错位。

    分割类别（12 组 = 11 个分部件 + 半模对称面 `symme`）：
    - 上机头 / 下机头（`forebodyUpper` / `forebodyLower`，尺寸档 a）
    - 上机翼 / 下机翼 / 机翼翼稍（`wingUpper` / `wingLower` / `wingTip`，尺寸档 b）
    - 进气道里 / 进气道外 / 进气道唇口 / 进气道出口倒圆
      （`inletInner` / `inletOutter` / `inletLip` / `inletHole`，尺寸档 c）
    - 立尾翼面 / 立尾翼稍（`tailfinSide` / `tailfinTip`，尺寸档 d）
    - 半模对称面（`symme`）

    使用场景：空天飞机数模已通过 ImportCADFile 导入到 GridStar 中（单位 m）。
    执行后返回 JSON 格式的部件分组结果。

    Args:
        serverHost: 已忽略（保留签名兼容，默认 "7.31.130.92"）。
        serverPort: 已忽略（保留签名兼容，默认 9009）。
        outputDir:  已忽略（保留签名兼容，默认 "D:/A_GridStarCode/output"）。

    Returns:
        成功时返回分组列表 JSON（12 组，形如
        [{"group_name": "...", "faces": [...]}]，faces 为整数超面 ID 列表，
        直接用于后续 UGSpitAssembly 分组操作）；无分组时返回 "false"。
    """
    return send_post_request("ClassifyAerospacePlane", {
        "serverHost": serverHost,
        "serverPort": serverPort,
        "outputDir": outputDir
    }, timeout=360)


def GetAerospacePlaneDimensions():
    """获取空天飞机全部关键几何尺寸参数（后端接口名 GetAerospacePlaneDimensions）。

    ⚠️ **占位注册：后端接口尚未实现，当前调用会返回 status="error"。**
    实现前按 SKILL.md 回退：尺寸按 **用户输入 > AI 测量 > 文档默认值**（MAC ≈ 20 m）取得。

    前置：ClassifyAerospacePlane 已经跑过（尺寸由分割步骤实算并缓存到 SPIDER::Data）。
    未跑分割 → 缓存为空 → 返回 {}。

    🔴 **单位口径：米（m）**，与导弹流程（mm）不同。

    🔴 **本接口有副作用**：返回值写回后端 SPIDER::Data，供
    AerospacePlaneSurfMeshGenerate（表面网格逐组尺寸）与
    AerospacePlaneAnisoProcessAnisotropy（一键式各向异性）读取。
    **两者之前都必须先调用本接口**，否则各组口径为 0。

    Returns:
        成功时返回 status="success"，result 为 JSON 字符串（预期结构，
        DEVELOPMENT.md §6.2）：
        {
          "MAC": 20.0,                  # 平均气动弦长 (m)，全部尺寸基准
          "C_root": 25.0,               # 翼根弦长
          "C_tip": 5.0,                 # 翼梢弦长
          "wing_span": 15.0,            # 翼展 b
          "fuselage_length": 60.0,      # 机身长度 L（机头到机尾）
          "characteristic_length": 20.0 # 特征长度（外场大小基准 20×/10×）
        }
        失败时返回 status="error"。
    """
    raw = send_post_request("GetAerospacePlaneDimensions", {})
    if isinstance(raw, dict) and raw.get("status") == "success":
        return raw.get("result", raw)
    return raw


def AerospacePlaneSurfMeshGenerate():
    """空天飞机表面网格生成 + 网格线合并（碎线合并），按部件档逐组自动设置尺寸（后端接口名 AerospacePlaneSurfMeshGenerate，无入参）。

    内部两步（对标 MissileSurfMeshGenerate）：
      1. [UGSur] 表面网格生成
      2. DomainAPI::MergeEdges 网格线合并（碎线合并）

    🔴 **尺寸口径全部内置在后端**（固定 MAC = 20 m，单位 m）——**Agent 侧不传任何尺寸，
    也无任何前置尺寸接口**（与导弹不同：导弹必须先跑 GetMissileDimensions）。
    按分组名称匹配优先级 **机头 → 进气道 → 立尾 → 机翼** 逐组设置
    （DEVELOPMENT.md §5.1，单位 m）：

    | 部件档 | 名称匹配 | targetSize | minSize | angle |
    |---|---|---|---|---|
    | a | 含 "机头" / `forebody` | 1% × MAC（= 0.2） | target × 1/10 | 10° |
    | b | 含 "机翼" / `wing` | 0.5% × MAC（= 0.1） | target × 1/10 | 10° |
    | c | 含 "进气道" / `inlet` | 0.25% × MAC（= 0.05） | target × 1/10 | 10° |
    | d | 含 "立尾" / `tailfin` | 0.5% × MAC（= 0.1） | target × 1/10 | 10° |

    > 🔴 **优先级先命中先得**：`tailfinSide`（立尾翼面）先命中立尾档 d，
    > 不会被机翼档捕获；同理 `立尾翼面` 中文名亦取 d 档。

    🔴 **半模场景**：多出的 `symme`（半模对称面）分组**不做表面网格** ——
    既不参与 UGSur 生成面集合，也不写入任何尺寸档。

    🔴 **前置条件**：
      1. 数模已导入（ImportCADFile，单位 m）
      2. 部件分组已建（`ClassifyAerospacePlane` 或用户按 `分部件.spd` 手动划分）
      3. 碎面合并已完成（进气道唇口 + 进气道出口倒圆，空天飞机为必经阶段）

    Returns:
        成功时返回 "true"。本工具不做返回后核验：返回 "true" 即视为该阶段结束。
        失败时返回 status="error"（`{"status":"error","message":"..."}`）。
    """
    return send_post_request("AerospacePlaneSurfMeshGenerate", {})


def AerospacePlaneAnisoProcessAnisotropy():
    """空天飞机各向异性处理 — 🔴 一键式统一入口，一次调用覆盖全部部件（后端接口名 AerospacePlaneAnisoProcessAnisotropy，无入参）。

    覆盖范围：机头 / 机翼 / 进气道 / 立尾 / 翼梢及各结合处。
    后端 `NewModelAnisotropicProcessor::ProcessNewModelAnisotropy()` 固定 6 步：
      1. 尺寸（MAC = 20 内置，不读 SPIDER::Data）与分布件识别
      2. 网格线族识别与分类（23 个线族，全部基于分组名 + 端点共点，不写死线 ID）
      3. 点数与分布设置（含唇口 21 点均布、双曲正切分布）
      4. 创建各向异性线组（type=1，首层高度按位置码 e~m 取值）
      5. 生成各向异性域（增长率 1.2、层数 50）
      7. 删除半模对称面网格（symme 用完即删）

    默认参数：增长率 1.2、层数 50；首层高度按位置取值
    （e 机头/机翼前缘、f 机翼后缘 = 0.1% × MAC = 0.02；
     g 机翼翼稍 = 0.05% × MAC = 0.01；
     h/i/j/k/l = 0.1% × MAC = 0.02；m 按唇口分布计算）。
    🔴 核心思想：各向异性网格只控制内部点的分布，不改变边界分布；调整前需合并碎线。

    🔴 **前置条件**：
      1. 分组已建（11 组 / 半模 12 组）
      2. 表面网格已生成（`AerospacePlaneSurfMeshGenerate`）
      3. 碎线已合并
      4. ⚠️ **半模场景：symme（对称面）必须有网格面。** 本处理器 step2 靠 symme 网格面
         识别"机翼靠近对称面的网格线"（`cnSymme`/`domSymme`），step7 用完才删。
         而 `AerospacePlaneSurfMeshGenerate` 按契约把 symme **排除**在生成集合外 ——
         半模下若直接跑到本步，该线族为空、相关分布规则会缺失。
         需先补一次 symme 面网格（或确认跳过机翼对称面线族）。

    不做的部分（主入口里已注释掉，勿当成功项）：
      · step0 表面网格生成 → 由 `AerospacePlaneSurfMeshGenerate` 单独负责
      · step0b 半模边界线（UGHalfModelLine）→ 当前主入口未调用
      · step6 唇口/出口倒圆狭长面 → 当前主入口未调用

    Returns:
        JSON 字符串，格式：
        {"status_NewModel":"success|failed","mac":20.0,"steps":{
            "step1_dimensions":..., "step2_identify":..., "step3_distribution":...,
            "step4_aniso_line_groups":..., "step5_aniso_domains":...,
            "step7_delete_symmetry_mesh":...}}
        🔴 **判定键是 `status_NewModel`，不是 `status`**（与飞机/导弹各向异性不同）。
        只看顶层 `status_NewModel` 判定成败；`steps.*` 是执行信息，
        其中出现 `failed` 不代表整体失败，不得据此判定失败或重复执行。
    """
    return send_post_request("AerospacePlaneAnisoProcessAnisotropy", {})


def FinalizeHalfModel():
    """空天飞机半模收尾 — 🔴 设置半模边界线 + 删除半模对称面网格（后端接口名 FinalizeHalfModel，无入参）。

    这是**半模场景设置半模边界线的唯一正确入口**，替代低层脚本
    `UGHalfModelLine(cnIDs, symmetry)` —— 后者要求外部传入网格线 ID，
    而这些 ID 是运行时分配的，碎线合并（`AerospacePlaneSurfMeshGenerate` 内置）
    会把旧线标记为已删除并生成新 ID，任何写死的 ID 快照跨会话/跨重跑都会失效，
    表现为调用"成功"但结果为 `false`。

    后端 `NewModelAnisotropicProcessor::FinalizeHalfModel()` 内部两步，顺序固定（先设后删）：
      1. `SetHalfModelBoundary` —— 设置半模边界线。边界线**只取对称面网格自身的线**
         （`id.cnSymme`，不是"端点落在对称面上"的几何判据——那样会误收躺在面内
         但不属于对称面的线）；对称方向由对称面网格面的包围盒自动反推
         （`DetectSymmetryPlane`：法向跨度 ≈ 0 的轴即法向），**不需要也不接受 cnIDs 入参**
      2. `DeleteSymmetryMesh` —— 删除临时对称面网格（symme 面用完即删）

    🔴 **使用时机**：各向异性处理（`AerospacePlaneAnisoProcessAnisotropy`）完成之后、
    体创建（`UGBlockCreate`）之前。半模场景下不设边界线，`UGBlockCreate` 会失败。

    ⚠️ **静默失败陷阱**：对称面网格不存在时（或 `symme` 组缺失），对称面判定失败、
    退回兜底轴，`boundary_line_count` 为 `0`，但顶层 `status_NewModel` **仍为 `success`**。
    因此必须**同时检查 `boundary_line_count > 0`**，只看 `status_NewModel` 会漏判。

    Returns:
        JSON 字符串，格式：
        {"status_NewModel":"success|failed","boundary":{...},"delete_symmetry_mesh":{...},
         "boundary_line_count":N,"deleted_symmetry_domain_count":M}
        `boundary` 内含诊断字段：`symmetry_axis`(0=X/1=Y/2=Z)、
        `symmetry_axis_source`("auto"/"param"/"fallback")、`symmetry_plane_coord`、
        `boundary_line_status`("success"/"failed"/"no_lines"/"disabled")。
        🔴 **判定键是 `status_NewModel`，不是 `status`**（与飞机/导弹不同）；
        且须叠加 `boundary_line_count > 0` 才算真正成功。
    """
    return send_post_request("FinalizeHalfModel", {})


def CreateAerospacePlaneFarFieldBlock():
    """创建空天飞机球形外场 + 体块（一键，无参数；后端接口名 CreateAerospacePlaneFarFieldBlock）。

    ⚠️ **占位注册：后端接口尚未实现，当前调用会返回 status="error"。**
    实现前按 SKILL.md 回退：通用 UGBlockCreate（先 GetCreateBlockDefaultParam
    取默认 geoParam/meshSize 再按文档规则缩放）；🔴 半模场景体创建前必须先调
    FinalizeHalfModel() 设置半模边界线，否则 UGBlockCreate 失败。

    内置逻辑（对标 CreateMissileFarFieldBlock，DEVELOPMENT.md §8）：
    - **外场形状**：球形（区别于导弹弓形）
    - **外场大小**：由马赫数确定 —— 0–1 Ma → 20 × 特征长度；> 1 Ma → 10 × 特征长度
      （特征长度来自 SPIDER::Data，需先跑 GetAerospacePlaneDimensions）
    - 自动居中、创建体块
    - 场景支持：无外场+全模直接体创建；无外场+半模先设置半模边界线再体创建

    Returns:
        成功时返回 "true"。失败时返回 status="error"。
    """
    return send_post_request("CreateAerospacePlaneFarFieldBlock", {})
