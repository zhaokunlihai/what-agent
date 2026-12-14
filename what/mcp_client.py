"""MCP（Model Context Protocol）客户端。

设计要点：
- MCP SDK 是 asyncio 的，而我们的 agent 是同步的；
  所以在一个**后台线程**里跑一个常驻事件循环，主线程用 run_coroutine_threadsafe 调它。
- 启动时连接 mcp.json 里所有服务器、拉取工具列表；
  每个 MCP 工具在模型眼里就是一个普通 function，名字是 mcp__服务器__工具。
- 支持两种传输：stdio（本地进程）和 streamable HTTP（远程服务）。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

CONNECT_TIMEOUT = 90.0
CALL_TIMEOUT = 180.0


class MCPError(Exception):
    pass


def _qualify(server: str, tool: str) -> str:
    """生成模型可见的工具名：mcp__服务器__工具（超过 64 字符会截断加哈希）。"""

    def clean(s: str) -> str:
        return re.sub(r"[^0-9a-zA-Z_]", "_", s)

    qualified = f"mcp__{clean(server)}__{clean(tool)}"
    if len(qualified) > 64:
        import hashlib

        digest = hashlib.sha1(qualified.encode("utf-8")).hexdigest()[:8]
        qualified = f"mcp__{digest}__{clean(tool)[:48]}"
    return qualified


def _clean_schema(schema: Any) -> dict:
    """把 MCP 的 inputSchema 洗成 OpenAI 能接受的 JSON Schema。"""
    if not isinstance(schema, dict) or not schema:
        return {"type": "object", "properties": {}}
    out = dict(schema)
    out.pop("$schema", None)
    out.pop("$id", None)
    if "type" not in out:
        out["type"] = "object"
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out


def _expand(value: Any, mapping: dict[str, str]) -> Any:
    """支持 ${PROJECT_ROOT} / ${PYTHON} / ${WORKSPACE} 占位符和 %ENV% 变量。"""
    if isinstance(value, str):
        for key, replacement in mapping.items():
            value = value.replace(key, replacement)
        return os.path.expandvars(value)
    if isinstance(value, list):
        return [_expand(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, mapping) for k, v in value.items()}
    return value


class MCPManager:
    def __init__(
        self,
        config_path: Path | None = None,
        project_root: Path | None = None,
        python_exe: str | None = None,
        workspace: Path | None = None,
    ) -> None:
        self.config_path = Path(config_path) if config_path else None
        self.project_root = Path(project_root) if project_root else Path.cwd()
        self.python_exe = python_exe or "python"
        self.workspace = Path(workspace) if workspace else Path.cwd()

        self.servers: dict[str, dict] = {}
        self.tools: list[dict] = []
        self.connected: dict[str, bool] = {}
        self.errors: dict[str, str] = {}
        self.errlog_dir = self.project_root / ".sessions"

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._sessions: dict[str, Any] = {}
        self._stacks: dict[str, AsyncExitStack] = {}
        self._errlogs: list[Any] = []
        self._closed = False

    # ------------------------------------------------------------ 配置
    def load_config(self) -> dict[str, dict]:
        if not self.config_path or not self.config_path.is_file():
            return {}
        try:
            # utf-8-sig：兼容记事本保存的带 BOM 的 mcp.json
            raw = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as e:
            raise MCPError(f"{self.config_path.name} 不是合法 JSON：{e}") from e
        servers = raw.get("mcpServers") or raw.get("servers") or {}
        mapping = {
            "${PROJECT_ROOT}": str(self.project_root),
            "${PYTHON}": str(self.python_exe),
            "${WORKSPACE}": str(self.workspace),
        }
        out: dict[str, dict] = {}
        for name, conf in servers.items():
            if not isinstance(conf, dict) or conf.get("disabled"):
                continue
            out[name] = _expand(conf, mapping)
        return out

    # ------------------------------------------------------------ 生命周期
    def start(self) -> "MCPManager":
        try:
            self.servers = self.load_config()
        except MCPError as e:
            self.errors["config"] = str(e)
            return self
        if not self.servers:
            return self

        self._thread = threading.Thread(target=self._run_loop, name="mcp-loop", daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            self.errors["loop"] = "MCP 事件循环启动超时"
            return self
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(self._connect_all(), self._loop)
        try:
            future.result(CONNECT_TIMEOUT)
        except Exception as e:  # 单个服务器失败不应拖垮整体
            self.errors["connect"] = f"{type(e).__name__}: {e}"
        return self

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    async def _connect_all(self) -> None:
        for name, conf in self.servers.items():
            try:
                await self._connect_one(name, conf)
                self.connected[name] = True
            except Exception as e:
                self.connected[name] = False
                self.errors[name] = f"{type(e).__name__}: {e}"

    async def _connect_one(self, name: str, conf: dict) -> None:
        from mcp import ClientSession, StdioServerParameters

        stack = AsyncExitStack()
        try:
            if conf.get("url"):
                from mcp.client.streamable_http import streamable_http_client

                read, write, *_ = await stack.enter_async_context(
                    streamable_http_client(str(conf["url"]))
                )
            else:
                from mcp.client.stdio import stdio_client

                command = str(conf.get("command") or "")
                if not command:
                    raise MCPError(f"服务器 {name} 既没有 command 也没有 url")
                env = dict(os.environ)
                env.update({str(k): str(v) for k, v in (conf.get("env") or {}).items()})
                params = StdioServerParameters(
                    command=command,
                    args=[str(a) for a in (conf.get("args") or [])],
                    env=env,
                    cwd=str(conf["cwd"]) if conf.get("cwd") else None,
                )
                # 服务器 stderr 重定向到文件，避免把它的日志刷到 agent 的终端上
                self.errlog_dir.mkdir(parents=True, exist_ok=True)
                safe_name = re.sub(r"[^0-9a-zA-Z_-]", "_", name)
                errlog = open(
                    self.errlog_dir / f"mcp-{safe_name}.err.log",
                    "a",
                    encoding="utf-8",
                    errors="replace",
                )
                self._errlogs.append(errlog)
                read, write = await stack.enter_async_context(stdio_client(params, errlog=errlog))

            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            result = await session.list_tools()
            for tool in result.tools:
                self.tools.append(
                    {
                        "server": name,
                        "name": tool.name,
                        "qualified": _qualify(name, tool.name),
                        "description": tool.description or f"MCP 工具 {name}/{tool.name}",
                        "schema": _clean_schema(tool.inputSchema),
                    }
                )
            self._sessions[name] = session
            self._stacks[name] = stack
        except Exception:
            try:
                await stack.aclose()
            except Exception:
                pass
            raise

    # ------------------------------------------------------------ 给模型的工具定义
    def schemas(self) -> list[dict]:
        out = []
        for tool in self.tools:
            desc = tool["description"]
            if tool["server"]:
                desc = f"[MCP:{tool['server']}] {desc}"
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool["qualified"],
                        "description": desc[:1024],
                        "parameters": tool["schema"],
                    },
                }
            )
        return out

    # ------------------------------------------------------------ 调用
    def call(self, qualified: str, arguments: dict, timeout: float = CALL_TIMEOUT) -> tuple[bool, str]:
        tool = next((t for t in self.tools if t["qualified"] == qualified), None)
        if tool is None:
            return False, f"错误：不存在 MCP 工具 {qualified}"
        session = self._sessions.get(tool["server"])
        if session is None:
            return False, f"错误：MCP 服务器 {tool['server']} 未连接（{self.errors.get(tool['server'], '未知原因')}）"
        if self._loop is None:
            return False, "错误：MCP 事件循环未就绪"
        future = asyncio.run_coroutine_threadsafe(
            self._call_async(tool, session, arguments), self._loop
        )
        try:
            return future.result(timeout)
        except TimeoutError:
            return False, f"错误：MCP 工具 {qualified} 调用超时（{timeout}s）"
        except Exception as e:
            return False, f"错误：MCP 调用失败 {type(e).__name__}: {e}"

    async def _call_async(self, tool: dict, session: Any, arguments: dict) -> tuple[bool, str]:
        from mcp import types

        try:
            result = await session.call_tool(tool["name"], arguments)
        except Exception as e:
            return False, f"错误：{type(e).__name__}: {e}"

        chunks: list[str] = []
        for item in getattr(result, "content", []) or []:
            if isinstance(item, types.TextContent):
                chunks.append(item.text)
            elif isinstance(item, types.ImageContent):
                chunks.append(f"[图片内容 {item.mimeType}，{len(item.data)} 字节，此处省略]")
            elif isinstance(item, types.EmbeddedResource):
                res = getattr(item, "resource", None)
                text = getattr(res, "text", None)
                chunks.append(text if text else f"[资源 {getattr(res, 'uri', '?')}]")
            else:
                chunks.append(str(item))
        output = "\n".join(chunks).strip() or "（MCP 工具执行成功，但没有返回内容）"
        is_error = bool(getattr(result, "isError", False))
        return (not is_error), output

    # ------------------------------------------------------------ 收尾
    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop).result(10)
            except Exception:
                pass
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except Exception:
                pass
        self._sessions.clear()
        self._stacks.clear()

    async def _shutdown(self) -> None:
        for stack in list(self._stacks.values()):
            try:
                await stack.aclose()
            except Exception:
                pass
        for handle in self._errlogs:
            try:
                handle.close()
            except Exception:
                pass
        self._errlogs.clear()

    # ------------------------------------------------------------ 展示
    def status_lines(self) -> list[str]:
        lines: list[str] = []
        if self.errors.get("config"):
            lines.append(f"⚠ mcp.json 配置有误，已跳过 MCP（不影响主功能）：{self.errors['config']}")
        if not self.servers:
            if not lines:
                lines.append("未配置 MCP 服务器（可在项目根目录建 mcp.json）")
            return lines
        for name in self.servers:
            ok = self.connected.get(name, False)
            count = sum(1 for t in self.tools if t["server"] == name)
            if ok:
                lines.append(f"{name}: 已连接，{count} 个工具")
            else:
                lines.append(f"{name}: 连接失败 —— {self.errors.get(name, '未知原因')}")
        for key in ("loop", "connect"):
            if key in self.errors:
                lines.append(f"[{key}] {self.errors[key]}")
        return lines

    @property
    def tool_count(self) -> int:
        return len(self.tools)


def summarize_tool_names(manager: MCPManager | None) -> list[str]:
    if manager is None:
        return []
    return [t["qualified"] for t in manager.tools]
