"""一个 Python MCP demo server，供 backend 自身测试 MCP 集成用。

不引用 backend 任何其它模块（避免循环依赖）；纯 stdio 协议。
用法（用户配 backend/mcp.json 时）：
    {
      "mcpServers": {
        "demo": {
          "command": "python",
          "args": ["-m", "app.agents.mcp_demo_server"]
        }
      }
    }

提供两个工具：
- echo(text):   原样回声
- get_time():    返回当前 ISO 8601 时间字符串
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import mcp.server.stdio
import mcp.types as types
from mcp.server import Server

server: Server = Server("studymate-demo")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="echo",
            description="原样回声用户传入的 text；用于验证 MCP 链路连通。",
            inputSchema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "要回声的字符串"},
                },
                "required": ["text"],
            },
        ),
        types.Tool(
            name="get_time",
            description="返回 demo MCP server 进程当前的 ISO 8601 时间字符串。",
            inputSchema={
                "type": "object",
                "properties": {},
                "required": [],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    if name == "echo":
        return [types.TextContent(type="text", text=str(arguments.get("text", "")))]
    if name == "get_time":
        return [
            types.TextContent(
                type="text",
                text=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        ]
    return [types.TextContent(type="text", text=f"unknown tool: {name}")]


async def main() -> None:
    async with mcp.server.stdio.stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
