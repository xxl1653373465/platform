"""GridStar boundary 业务域工具。"""

from client import send_post_request


def BorderConditionAddGroup(name: str, groupID: int, colorNumber: int):
    """新建边界条件组.

    Args:
        name: 边界条件组名称.
        groupID: 边界条件组 ID.
        colorNumber: 边界条件组颜色编号,取值范围 0-5.

    Returns:
        工具调用结果,"true"代表成功,"false"代表失败.
    """
    return send_post_request("BorderConditionAddGroup", {"name":name,"groupID":groupID,"colorNumber":colorNumber})


def BorderConditionDeleteGroup(name: str, groupID: int):
    """删除边界条件组.

    Args:
        name: 边界条件组名称.
        groupID: 边界条件组 ID.

    Returns:
        工具调用结果,"true"代表成功,"false"代表失败.
    """
    return send_post_request("BorderConditionDeleteGroup", {"name":name,"groupID":groupID})


def BorderConditioConfigProperty(name: str, property: int, groupID: int, number: int):
    """设置边界条件组的属性.

    Args:
        name: 边界条件组名称.
        property: 边界条件组属性,-10 表示无边界条件,1 表示传值,2 表示对接,3 表示无粘固壁,
                4 表示粘性固壁,7 表示远场,8 表示对称,10 表示流入,11 表示流出,
                12 表示喷流入口,13 表示喷流出口.
        groupID: 边界条件组 ID.
        number: 修改的是第几个参数,1 表示 name,2 表示 property,3 表示 groupID.

    Returns:
        工具调用结果,"true"代表成功,"false"代表失败.
    """
    return send_post_request("BorderConditioConfigProperty", {"name":name,"property":property,"groupID":groupID,"number":number})


def BorderConditionSaveDataToDomain(domainIDs: str, name: str, groupID: int, property: int):
    """将边界条件组的属性设置到网格面上.

    Args:
        domainIDs: 选择的网格面 ID,例如"5,6,7".
        name: 边界条件组名称.
        groupID: 边界条件组 ID.
        property: 边界条件组的属性,-10 表示无边界条件,1 表示传值,2 表示对接,3 表示无粘固壁,
                4 表示粘性固壁,7 表示远场,8 表示对称,10 表示流入,11 表示流出,
                12 表示喷流入口,13 表示喷流出口.

    Returns:
        工具调用结果,"true"代表成功,"false"代表失败.
    """
    return send_post_request("BorderConditionSaveDataToDomain", {"domainIDs":domainIDs,"name":name,"groupID":groupID,"property":property})


def GetAllBorderConditionGroups():
    """获取当前所有边界条件分组信息.

    Returns:
        返回 JSON 字符串,格式如下:
        {"groups":[{"name":"fuselage","groupID":100,"property":-10,"domains":[4,31,55]}, ...]}
        其中 name 为边界条件组名称,groupID 为组 ID,
        property 为边界条件属性(-10 表示无边界条件, 1 表示传值, 2 表示对接, 3 表示无粘固壁,
        4 表示粘性固壁, 7 表示远场, 8 表示对称, 10 表示流入, 11 表示流出,
        12 表示喷流入口, 13 表示喷流出口),
        domains 为该组下挂载的网格面 ID 列表.
        如果没有任何边界条件组,返回 {"groups":[]}.
    """
    return send_post_request("GetAllBorderConditionGroups", {})


def SetupBorderConditionsFromSplitAssembly(propertyMap: str = ""):
    """一键完成边界条件初始化与设置：基于分部件分组自动创建边界条件组并挂载网格面.

    封装 boundary-conditions.md 场景 A（基于分部件自动初始化）的完整流程：
    获取分部件分组 → 创建边界条件组（groupID 从 100 递增，颜色 0-5 循环）→
    获取每组网格面 → 挂载到对应组。同名的已有边界条件组会被复用（不重复创建、
    不覆盖已有属性），并可通过 propertyMap 顺带完成逐组属性设置（场景 C）。

    使用场景：部件分割完成后、表面网格已生成，需要首次铺底边界条件，
    或按分部件分组批量设置边界条件属性时。一次调用替代原先 1+N+N+N 次分步工具调用。

    Args:
        propertyMap: 可选，JSON 字符串，指定各分部件组的边界条件属性，
                    如 '{"fuselage": 4, "farfield": 7}'。
                    键为分部件分组名，值为边界条件属性（-10 无边界条件, 1 传值, 2 对接,
                    3 无粘固壁, 4 粘性固壁, 7 远场, 8 对称, 10 流入, 11 流出,
                    12 喷流入口, 13 喷流出口）。
                    缺省为空字符串时：新建组统一写 -10（铺底模式），
                    已有组保持当前属性不变。

    Returns:
        JSON 字符串，格式如下：
        {"status":"success","total_groups":12,"created_groups":10,"reused_groups":2,
         "mounted_domains":87,"warning_count":1,"error_count":0,
         "groups":[{"name":"fuselage","groupID":100,"colorNumber":0,"property":-10,
                    "created":true,"propertyUpdated":false,"domainCount":12,
                    "domains":[4,31,55],"status":"success"}, ...]}
        status 取值：success（全部成功或仅有 warning）/ partial（部分组失败）/
        failed（前置条件不满足或参数错误，未执行任何操作）。
        groups 内每组 status：success / warning（该分部件分组下无网格面，组已建但未挂载）/
        error（建组、改属性或挂面失败）。
        失败回退：status=failed 或 partial 时，可回退到分步调用各原子工具
        （BorderConditionAddGroup / GetSpliteAssemlyDomainsBatch /
        BorderConditionSaveDataToDomain / BorderConditioConfigProperty,
        按 boundary-conditions.md 场景 A 分步流程）。
    """
    return send_post_request("SetupBorderConditionsFromSplitAssembly", {"propertyMap": propertyMap}, timeout=120)

