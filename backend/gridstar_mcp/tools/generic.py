"""通用转发工具：GridStar.exe 新注册函数免改封装层即可被平台调用。

平台侧在 tool 表登记函数名与参数 schema（gs_function 列），
执行时 tool_exec 把「函数名(参数)」翻译成本工具的调用。
"""
from client import send_post_request


def CallGridStarFunction(function: str, param: dict):
    """按名调用 GridStar 侧注册的任意函数（通用转发入口）。

    用于 GridStar 已注册但尚无专用封装工具的函数：平台在工具登记表
    登记函数名与参数结构后，经本工具转发执行，无需新增封装代码。

    Args:
        function: GridStar 函数名，必须与 GridStar 侧注册的函数名完全一致.
        param: 函数参数字典，无参数时传 {}.

    Returns:
        工具调用结果，{"status": "success"/"error", "result": ...}.
    """
    return send_post_request(function, param or {})
