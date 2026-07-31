"""MCP (Model Context Protocol) 客户端：把第三方 MCP servers 接入 Allen 的工具集。

工作流：
1. backend 启动时 lifespan 调 `await get_mcp_manager().start()`，读
   `backend/mcp.json`（gitignored）并 spawn 各 MCP server 子进程；
2. 启动期对每个 server 调 `tools/list` 拉 schema，转成 OpenAI tools 兼容格式，
   工具名加 `mcp__<server>__` 前缀防重；
3. agent_executor.TOOL_SPECS 启动时合并 manager.tools_spec() 进去；
4. agent_loop 决策出 tool_calls，agent_executor.execute_tool 看到名字以
   `mcp__` 开头就路由到 manager.call()；
5. backend 关闭时 lifespan 调 `await get_mcp_manager().stop()` 干净退出。

任何启动/调用错误都吞到 logger.warning，不让 MCP 故障影响主对话。
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

logger = logging.getLogger(__name__)


def _config_path() -> Path:
    """优先用 MCP_CONFIG_PATH 环境变量；否则按下面顺序找：
    1. STORAGE_BASE_PATH/mcp.json  （推荐：docker volume 持久化 + 用户在 host 编辑）
    2. backend/mcp.json            （开发期，源码同级；容器化部署没挂源码就找不到）
    """
    env = os.environ.get("MCP_CONFIG_PATH", "").strip()
    if env:
        return Path(env)

    # 1) storage 目录下；docker compose 挂了 ./backend/storage:/app/storage volume，
    #    用户在 host 改 backend/storage/mcp.json 立即生效，重启 backend 即可。
    try:
        from app.config import get_settings

        storage = (get_settings().STORAGE_BASE_PATH or "").strip()
        if storage:
            p = Path(storage).resolve() / "mcp.json"
            if p.is_file():
                return p
    except Exception:
        pass

    # 2) 源码同级（backend/mcp.json）；纯本地开发或源码 mount 时有效
    return Path(__file__).resolve().parent.parent.parent / "mcp.json"


class MCPManager:
    def __init__(self) -> None:
        self._stack: AsyncExitStack | None = None
        # server_name -> ClientSession
        self._sessions: dict[str, ClientSession] = {}
        # OpenAI 兼容 tool specs（含 mcp__<server>__ 前缀的 name）
        self._tools: list[dict[str, Any]] = []
        # 工具名 → (server_name, raw_tool_name)
        self._tool_routes: dict[str, tuple[str, str]] = {}
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    def tools_spec(self) -> list[dict[str, Any]]:
        """返回 OpenAI-compatible tool specs；可直接 extend 到 agent_executor.TOOL_SPECS。"""
        return list(self._tools)

    def tool_count(self) -> int:
        return len(self._tools)

    def server_names(self) -> list[str]:
        return list(self._sessions.keys())

    async def start(self, config_path: Path | None = None) -> None:
        """读 mcp.json，启动所有配置的 MCP servers 并拉 tools 列表。

        启动失败的 server 仅 warning，不抛——让 backend 主流程不被 MCP 拖死。
        """
        if self._started:
            return
        self._started = True
        path = config_path or _config_path()
        if not path.is_file():
            logger.info("[mcp] 未找到 %s；跳过 MCP 集成（无第三方工具加入）", path)
            return

        try:
            raw = path.read_text(encoding="utf-8")
            config = json.loads(raw)
        except Exception as e:
            logger.warning("[mcp] 解析 %s 失败：%s；跳过 MCP", path, e)
            return

        servers = config.get("mcpServers") or {}
        if not isinstance(servers, dict) or not servers:
            logger.info("[mcp] %s 内无 mcpServers 配置；跳过", path)
            return

        self._stack = AsyncExitStack()
        await self._stack.__aenter__()

        for name, cfg in servers.items():
            try:
                await self._connect_one(name, cfg)
            except Exception as e:
                # 单 server 失败不影响其他
                logger.warning("[mcp] 启动 server %r 失败：%s", name, e)

        logger.info(
            "[mcp] 启动完成：%d 个 server，共 %d 个工具",
            len(self._sessions),
            len(self._tools),
        )

    async def _connect_one(self, name: str, cfg: dict[str, Any]) -> None:
        """启动单个 MCP server (stdio)，注册到 session 表 + 拉工具。"""
        assert self._stack is not None

        if not isinstance(cfg, dict):
            raise ValueError(f"server config 必须是 dict，得到 {type(cfg).__name__}")
        command = cfg.get("command")
        if not command or not isinstance(command, str):
            raise ValueError("缺少 command 字段")
        args = cfg.get("args") or []
        if not isinstance(args, list):
            raise ValueError("args 必须是 list")
        env_cfg = cfg.get("env")
        env: dict[str, str] | None = None
        if isinstance(env_cfg, dict):
            env = {str(k): str(v) for k, v in env_cfg.items()}

        params = StdioServerParameters(
            command=command,
            args=[str(a) for a in args],
            env=env,
        )
        # AsyncExitStack 持续 hold context，避免 with 退出时 close 子进程
        read, write = await self._stack.enter_async_context(stdio_client(params))
        session = await self._stack.enter_async_context(ClientSession(read, write))
        await session.initialize()

        tools_resp = await session.list_tools()
        added = 0
        for t in tools_resp.tools:
            namespaced = f"mcp__{name}__{t.name}"
            # OpenAI tools name pattern: ^[a-zA-Z0-9_-]{1,64}$
            if not _is_valid_tool_name(namespaced):
                logger.warning(
                    "[mcp] 跳过工具 %s.%s：合成名 %s 不符合 OpenAI 命名规则",
                    name,
                    t.name,
                    namespaced,
                )
                continue
            schema = t.inputSchema or {"type": "object", "properties": {}}
            description = (t.description or "").strip()
            # 在描述前缀里标记 MCP 来源，让 LLM 知道这是外部工具
            tagged_desc = (
                f"[MCP · {name}] {description}" if description else f"[MCP · {name}]"
            )
            self._tools.append(
                {
                    "name": namespaced,
                    "description": tagged_desc,
                    "parameters": schema,
                }
            )
            self._tool_routes[namespaced] = (name, t.name)
            added += 1
        self._sessions[name] = session
        logger.info("[mcp] 连接 server %r 成功，载入 %d 工具", name, added)

    async def call(self, full_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """调用一个 mcp__<server>__<tool> 工具。

        返回:
            {"ok": bool, "text": str, "is_error": bool}
        """
        route = self._tool_routes.get(full_name)
        if route is None:
            raise ValueError(f"未注册的 MCP 工具：{full_name}")
        server, tool = route
        session = self._sessions.get(server)
        if session is None:
            raise RuntimeError(f"MCP server {server!r} 已离线")

        result = await session.call_tool(tool, arguments or {})
        # MCP 返回 content 数组（可能多种 type）；提取纯文本部分
        text_parts: list[str] = []
        for c in result.content or []:
            txt = getattr(c, "text", None)
            if isinstance(txt, str):
                text_parts.append(txt)
        text = "\n".join(text_parts)
        is_error = bool(getattr(result, "isError", False))
        return {
            "ok": not is_error,
            "text": text,
            "is_error": is_error,
        }

    async def stop(self) -> None:
        """关闭所有 sessions 与子进程。"""
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception as e:
                logger.warning("[mcp] 关闭时异常：%s", e)
            self._stack = None
        self._sessions.clear()
        self._tools.clear()
        self._tool_routes.clear()
        self._started = False


def _is_valid_tool_name(name: str) -> bool:
    if not name or len(name) > 64:
        return False
    return all(c.isalnum() or c in ("_", "-") for c in name)


# 进程级单例
_MANAGER: MCPManager | None = None


def get_mcp_manager() -> MCPManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = MCPManager()
    return _MANAGER
