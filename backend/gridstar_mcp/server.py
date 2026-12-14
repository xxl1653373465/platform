"""GridStar MCP Server（平台自有薄封装，自 GridStarAgent/agent 移植）。

工具实现全部是「同名函数 → send_post_request → GridStar.exe :1313」的转发。
自本版本起新增工具不再需要修改本目录：GridStar.exe 侧注册好函数后，
在平台前端登记「函数名 + 描述 + 参数 schema」（tool 表 gs_function），
执行时由 tool_exec 翻译为通用转发工具 CallGridStarFunction 调用。

启动方式与移植前一致：python server.py（SSE, 默认 127.0.0.1:5656），
由 app/services/services_mgr.py::_ensure_mcp() 拉起。

多后端：环境变量 GRIDSTAR_HTTP_URL 指定目标后端（默认 http://127.0.0.1:1313），
MCP_PORT/MCP_HOST 指定本实例监听地址。例如第二个后端在 1314：
  GRIDSTAR_HTTP_URL=http://127.0.0.1:1314 MCP_PORT=5657 GRIDSTAR_TOOL_MODE=generic python server.py
平台把 5657 注册为独立 MCP 服务/客户端即可按工具名路由到对应后端。

GRIDSTAR_TOOL_MODE：full（默认）= 全部静态封装 + 通用转发，主实例用；
generic = 仅通用转发，新后端实例推荐——新函数在平台按名登记直注即可调用，
避免把主实例的百个同名静态封装也暴露到新后端（多数函数在新后端并不存在）。
"""
import os

from fastmcp import FastMCP

from registry import register_tools

MCP_HOST = os.environ.get("MCP_HOST", "127.0.0.1")
MCP_PORT = int(os.environ.get("MCP_PORT", "5656"))
TOOL_MODE = os.environ.get("GRIDSTAR_TOOL_MODE", "full").strip().lower()

if TOOL_MODE == "generic":
    from tools.generic import CallGridStarFunction
    mcp = FastMCP()
    mcp.tool()(CallGridStarFunction)
else:
    mcp = register_tools(FastMCP())

if __name__ == "__main__":
    mcp.run(transport="sse", host=MCP_HOST, port=MCP_PORT)
