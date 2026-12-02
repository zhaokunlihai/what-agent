"""dsagent 本地网页控制台（单机、127.0.0.1、无外部依赖）。

用法：
    python -m dsagent.webapp            # 默认 http://127.0.0.1:8765
    set DSAGENT_WEB_PORT=8770 & python -m dsagent.webapp

设计：
- 只有一个用户（你），一个 Agent 实例，串行执行
- /api/chat 用 SSE 流式返回：文本增量、思考、工具调用、工具结果、图片
- 写文件和执行命令默认自动允许（页面上可关掉）
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import queue
import re
import shutil
import sys
import threading
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

import time

from . import sessions as sess
from .config import is_intranet_url, load_config
from .context import MEMORY_ARCHIVE, MAX_MEMORY_CHARS, compact_memory, memory_path
from .loop import Agent
from .fallback import detect_capabilities, self_check_answer
from .mcp_client import MCPManager
from .modelconfig import (
    apply_model_config,
    list_models,
    mask_key,
    normalize_base_url,
    test_chat,
)
from .sessions import new_session_id
from .tools import tool_list_skills
from .ui import UI
from .web_admin import Scheduler, TaskQueue, WebExtras
from .webui import INDEX_HTML as WEB_INDEX_HTML

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- Web UI 桥接
class WebUI(UI):
    """把 Agent 的输出事件推到一个队列里，由 SSE 转发到浏览器。"""

    def __init__(self, sink: queue.Queue, recorder=None) -> None:
        super().__init__(color=False)
        self.sink = sink
        self._buffer: list[str] = []
        self.recorder = recorder

    def _emit(self, event: str, **data) -> None:
        item = {"type": event, **data}
        if self.recorder is not None:
            try:
                self.recorder(item)
            except Exception:  # noqa: BLE001
                pass
        self.sink.put(item)

    def _flush(self) -> None:
        if self._buffer:
            text = "".join(self._buffer)
            self._buffer.clear()
            self._emit("text", text=text)

    # ---- 流式文本（攒一下再发，减少事件数量） ----
    def text_stream(self, piece: str) -> None:
        if not piece:
            return
        self._buffer.append(piece)
        if len("".join(self._buffer)) >= 40 or "\n" in piece:
            self._flush()

    def finish(self) -> None:
        self._flush()

    def thinking_stream(self, piece: str) -> None:
        if piece and self.show_thinking:
            self._emit("thinking", text=piece)

    # ---- 结构化事件 ----
    def tool_start(self, name: str, args_preview: str) -> None:
        self._flush()
        self._emit("tool_start", name=name, args=args_preview)

    def tool_result(self, ok: bool, preview: str) -> None:
        self._emit("tool_result", ok=ok, preview=preview)

    def info(self, msg: str) -> None:
        self._flush()
        self._emit("info", text=msg)

    def warn(self, msg: str) -> None:
        self._flush()
        self._emit("warn", text=msg)

    def error(self, msg: str) -> None:
        self._flush()
        self._emit("error", text=msg)

    def usage_line(self, prompt_tokens: int, completion_tokens: int) -> None:
        self._emit("usage", prompt=prompt_tokens, completion=completion_tokens)

    def parallel_start(self, count: int) -> None:
        self._emit("parallel", count=count)

    def images_attached(self, images: list[dict]) -> None:
        for image in images:
            self._emit(
                "image",
                data_url=image.get("data_url", ""),
                path=str(image.get("path", "")),
                bytes=image.get("bytes", 0),
                note=image.get("note", ""),
            )

    def subagent_start(self, depth: int, description: str) -> None:
        self._emit("subagent_start", depth=depth, description=description)

    def subagent_end(self, description: str, prompt_tokens: int, completion_tokens: int) -> None:
        self._emit("subagent_end", description=description, prompt=prompt_tokens,
                   completion=completion_tokens)

    # ---- 交互（网页模式不支持逐次确认） ----
    def prompt(self, hint: str = "你") -> str:
        raise RuntimeError("网页模式不支持交互输入")

    def approve(self, action: str, detail: str) -> str:
        self._emit("warn", text=f"网页模式自动拒绝 {action}（请打开「自动允许写操作」）")
        return "no"


# ---------------------------------------------------------------- 应用状态
class AppState:
    def __init__(self) -> None:
        self.cfg = load_config(
            auto_approve=True,
            allow_outside=True,
            parallel_reads=True,
        )
        self.mcp: MCPManager | None = None
        mcp_path = PROJECT_ROOT / "mcp.json"
        if mcp_path.is_file():
            try:
                self.mcp = MCPManager(
                    mcp_path,
                    project_root=PROJECT_ROOT,
                    python_exe=sys.executable,
                    workspace=self.cfg.workspace,
                ).start()
            except Exception:
                self.mcp = None
        self.agent = Agent(self.cfg, WebUI(queue.Queue()), mcp=self.mcp)
        self.lock = threading.Lock()
        self.turns = 0
        # 断点续流：本轮事件缓冲（页面刷新后可重放）
        self.events: list[dict] = []
        self.chat_active = False
        self.batch_active = False
        self.batch_cancel = threading.Event()
        self.last_answer = ""
        self.init_extras()
        self.tabs: dict[str, TabState] = {}
        self.background: dict[str, TabState] = {}
        self.background_history: list[dict] = []
        self.notifications: list[dict] = []
        self.notification_seq = 0
        self.capabilities: dict = {}
        self.model_health: dict = {"ok": None, "latency_ms": None, "checked_at": 0, "error": ""}
        threading.Thread(target=self._detect_caps, daemon=True).start()
        threading.Thread(target=self._health_loop, daemon=True).start()

    def record_event(self, item: dict) -> None:
        if not isinstance(item, dict):
            return
        entry = {"i": len(self.events), **item}
        self.events.append(entry)
        if len(self.events) > 3000:
            self.events = self.events[-2000:]

    def _run_isolated(self, task: str) -> str:
        """定时/队列任务：等交互空闲后用一个新 Agent 执行。"""
        if not self.lock.acquire(timeout=600):
            return "（服务器忙，本次跳过）"
        try:
            agent = Agent(self.cfg, WebUI(queue.Queue()))
            return agent.run_turn(task)
        finally:
            self.lock.release()

    def run_scheduled(self, prompt: str, job_id: str) -> str:
        return self._run_isolated(prompt)

    def _health_loop(self) -> None:
        """每分钟探一次模型接口，页面亮绿灯/红灯。"""
        import urllib.request

        while True:
            started = time.time()
            try:
                req = urllib.request.Request(
                    self.cfg.base_url.rstrip("/") + "/models",
                    headers={"Authorization": f"Bearer {self.cfg.api_key}"},
                )
                with urllib.request.urlopen(req, timeout=4) as resp:  # noqa: S310
                    resp.read(2048)
                self.model_health = {"ok": True,
                                     "latency_ms": round((time.time() - started) * 1000),
                                     "checked_at": time.time(), "error": ""}
            except Exception as exc:  # noqa: BLE001
                self.model_health = {"ok": False, "latency_ms": None,
                                     "checked_at": time.time(),
                                     "error": f"{type(exc).__name__}: {exc}"[:200]}
            time.sleep(60)

    def _detect_caps(self) -> None:
        try:
            caps = detect_capabilities(self.cfg)
            self.capabilities = caps
            window = int(caps.get("context_window") or 0)
            # 只有用户没显式配置过（env/CLI 为 0）才自动采用
            if window and not self.cfg.context_window:
                self.cfg.context_window = window
                if self.cfg.compact_at == 150_000:
                    self.cfg.compact_at = max(2000, int(window * 0.55))
        except Exception:  # noqa: BLE001
            self.capabilities = {"ok": False}

    def run_queued(self, task: str) -> str:
        return self._run_isolated(task)

    def init_extras(self) -> None:
        self.extras = WebExtras(self.cfg.workspace, memory_path(self.cfg),
                                self.cfg.workspace / MEMORY_ARCHIVE, MAX_MEMORY_CHARS)
        self.scheduler = Scheduler(self.cfg.workspace / "output" / "scheduled.json",
                                   self.extras.schedule_log_dir, self.run_scheduled,
                                   lambda: self.cfg)
        self.queue = TaskQueue(self.run_queued)
        self.scheduler.start()
        self.queue.start()

    def switch_model(self, url: str, key: str, model: str, persist: bool = True) -> dict:
        """切换模型服务：应用配置 + 重建客户端（可选写入 .env）。"""
        summary = apply_model_config(url, key or self.cfg.api_key, model, persist=persist)
        self.cfg.base_url = summary["base_url"]
        self.cfg.model = summary["model"]
        self.cfg.api_key = summary["api_key"]
        self.cfg.offline = summary["intranet"]
        self.agent.set_model(
            model=self.cfg.model,
            base_url=self.cfg.base_url,
            api_key=self.cfg.api_key,
        )
        return summary


STATE: AppState | None = None


def get_state() -> AppState:
    global STATE
    if STATE is None:
        STATE = AppState()
    return STATE


def extras():
    return get_state().extras


class TabState:
    """一个浏览器标签页独立的一套 Agent/锁/事件流（多标签互不干扰）。"""

    def __init__(self, state: "AppState", tab_id: str) -> None:
        self.tab_id = tab_id
        self.agent = Agent(state.cfg, WebUI(queue.Queue()))
        self.lock = threading.Lock()
        self.events: list[dict] = []
        self.active = False
        self.last_answer = ""
        self.anchors: list[dict] = []
        self.started_at: float = 0.0
        self.finished_at: float = 0.0
        self.last_error = ""

    def record_event(self, item: dict) -> None:
        entry = {"i": len(self.events), **item}
        self.events.append(entry)
        if len(self.events) > 3000:
            self.events = self.events[-2000:]


def _tab_state(request: Request) -> tuple["AppState", TabState]:
    state = get_state()
    tab_id = (request.headers.get("x-tab-id") or request.query_params.get("tab") or "default").strip()[:64]
    tab_id = tab_id or "default"
    tab = state.tabs.get(tab_id)
    if tab is None:
        tab = TabState(state, tab_id)
        state.tabs[tab_id] = tab
        if len(state.tabs) > 24:
            for old_id in list(state.tabs)[:-24]:
                state.tabs.pop(old_id, None)
    return state, tab


def _run_with_degrade(cfg, agent: Agent, content, push) -> str:
    """降级策略链：请求/工具调用异常时，关思考 + 清 chat_template_kwargs 重试一次。"""
    try:
        return agent.run_turn(content)
    except Exception as exc:  # noqa: BLE001
        text = str(exc).lower()
        if not any(k in text for k in ("tool", "function", "thinking", "bad request", "400", "参数")):
            raise
        push({"type": "warn", "text": "检测到模型请求/工具调用异常，正在降级重试（关闭思考模式）…"})
        cfg.enable_thinking = False
        cfg.extra_body.pop("chat_template_kwargs", None)
        return agent.run_turn(content)



# ---------------------------------------------------------------- 路由
async def index(request: Request) -> HTMLResponse:
    # 直接引用 webui 里的页面；禁缓存，避免升级后浏览器拿旧布局
    return HTMLResponse(WEB_INDEX_HTML,
                        headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})


async def api_info(request: Request) -> JSONResponse:
    state = get_state()
    agent = state.agent
    return JSONResponse(
        {
            "model": state.cfg.model,
            "base_url": state.cfg.base_url,
            "offline": state.cfg.offline,
            "workspace": str(state.cfg.workspace),
            "session_id": agent.session_id,
            "auto_approve": state.cfg.auto_approve,
            "key_masked": mask_key(state.cfg.api_key),
            "context_window": agent._context_window(),
            "context_pct": agent._context_pct(),
            "context_tokens": agent._context_pressure(),
            "compact_at": state.cfg.compact_at,
            "thinking": state.cfg.enable_thinking,
            "max_images": state.cfg.max_images,
            "max_upload_mb": state.cfg.max_upload_mb,
            "skills": sorted(agent.ctx.skills),
            "tools": [t["function"]["name"] for t in agent.tool_schemas],
            "mcp": state.mcp.status_lines() if state.mcp else [],
            "turns": state.turns,
            "capabilities": state.capabilities,
        "model_health": state.model_health,
            "model_health": state.model_health,
        }
    )


async def api_reset(request: Request) -> JSONResponse:
    state = get_state()
    state.agent.reset()
    state.agent.session_id = new_session_id()
    state.agent.session_path = sess.transcript_path(state.agent.session_id)
    state.turns = 0
    return JSONResponse({"ok": True, "session_id": state.agent.session_id})


async def api_chat(request: Request) -> StreamingResponse | JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "请求体不是合法 JSON"}, status_code=400)

    mode = str(body.get("mode") or "").strip()
    message = str(body.get("message") or "").strip()
    images = body.get("images") or []
    if mode in ("regenerate", "edit_last"):
        messages = state.agent.messages
        last_user = None
        for index in range(len(messages) - 1, -1, -1):
            if messages[index].get("role") == "user":
                last_user = index
                break
        if last_user is None:
            return JSONResponse({"error": "没有可重发的用户消息"}, status_code=400)
        original = messages[last_user].get("content")
        original_text = original if isinstance(original, str) else ""
        if mode == "edit_last":
            new_text = str(body.get("text") or "").strip()
            if not new_text:
                return JSONResponse({"error": "编辑后的内容为空"}, status_code=400)
            run_content = new_text
        else:
            run_content = original_text
            if not run_content:
                return JSONResponse({"error": "上一条消息没有文字内容"}, status_code=400)
        # 先存一份分支，保留旧对话
        try:
            branch = sess.load(state.agent.session_id) or {}
            branch = json.loads(json.dumps(branch))
            branch["id"] = new_session_id()
            branch["title"] = (branch.get("title") or "会话") + "（分支）"
            branch["messages"] = messages[:last_user]
            branch["turns"] = max(0, int(branch.get("turns") or 1) - 1)
            sess.save(branch)
            state.agent.messages = messages[:last_user]
            message = run_content
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": f"创建分支失败：{exc}"}, status_code=500)
    content = message
    if isinstance(images, list) and images:
        parts: list[dict] = []
        if message:
            parts.append({"type": "text", "text": message})
        from .images import compress_data_url

        for data_url in images[: state.cfg.max_images]:
            if isinstance(data_url, str) and data_url.startswith("data:image"):
                shrunk, _note = compress_data_url(data_url)
                parts.append({"type": "image_url", "image_url": {"url": shrunk}})
        if parts:
            content = parts
    if not message and content == message:
        return JSONResponse({"error": "消息为空"}, status_code=400)
    auto_approve = bool(body.get("auto_approve", True))

    if not state.lock.acquire(blocking=False):
        # 强制打断后立刻提新要求：请求上一轮停止，最多等 20 秒
        state.agent.cancel_event.set()
        deadline = time.time() + 20
        acquired = False
        while time.time() < deadline:
            time.sleep(0.2)
            if state.lock.acquire(blocking=False):
                acquired = True
                break
        if not acquired:
            return JSONResponse({"error": "上一轮还在收尾，请稍等几秒再发"}, status_code=429)

    state.cfg.auto_approve = auto_approve
    sink: queue.Queue = queue.Queue()
    state.agent.ui = WebUI(sink, recorder=state.record_event)
    state.events = []
    state.chat_active = True
    state.agent.cancel_event.clear()

    def push(item: dict) -> None:
        state.record_event(item)
        sink.put(item)

    def push_safe(item: dict) -> None:
        state.record_event(item)
        sink.put(item)

    def worker() -> None:
        try:
            answer = _run_with_degrade(state.cfg, state.agent, content, push_safe)
            for warning in self_check_answer(answer):
                push_safe({"type": "warn", "text": "自检：" + warning})
            state.turns += 1
            state.last_answer = answer or ""
            if state.turns == 1:
                try:
                    raw = content if isinstance(content, str) else message
                    clean = re.sub(r"\s+", " ", str(raw)).strip()
                    title = clean[:30] + ("…" if len(clean) > 30 else "")
                    if title:
                        sess.rename_session(state.agent.session_id, title)
                except Exception:  # noqa: BLE001
                    pass
            push({"type": "done", "answer": answer})
        except Exception as e:  # 出错也要让前端知道
            push({"type": "error", "text": f"{type(e).__name__}: {e}"})
            push({"type": "done", "answer": ""})
        finally:
            state.chat_active = False
            state.lock.release()
            sink.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_stream():
        loop = asyncio.get_event_loop()
        while True:
            item = await loop.run_in_executor(None, sink.get)
            if item is None:
                break
            yield "data: " + json.dumps(item, ensure_ascii=False) + "\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def api_model_probe(request: Request) -> JSONResponse:
    """拉取模型列表：用户只填 URL + key 就能知道该用哪个模型。"""
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        body = {}
    url = str(body.get("url") or state.cfg.base_url).strip()
    key = str(body.get("key") or "").strip() or state.cfg.api_key
    try:
        normalized = normalize_base_url(url)
        models = list_models(normalized, key)
    except (RuntimeError, ValueError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    return JSONResponse(
        {
            "ok": True,
            "models": models,
            "intranet": is_intranet_url(normalized),
            "base_url": normalized,
            "key_masked": mask_key(key),
            "current": state.cfg.model,
        }
    )


async def api_model_apply(request: Request) -> JSONResponse:
    """测试并应用新模型配置（默认写入 .env）。"""
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)

    url = str(body.get("url") or state.cfg.base_url).strip()
    key = str(body.get("key") or "").strip()
    model = str(body.get("model") or "").strip()
    persist = bool(body.get("persist", True))
    if not model:
        return JSONResponse({"ok": False, "error": "模型名不能为空"}, status_code=400)

    try:
        normalized = normalize_base_url(url)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    if not state.lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "正在对话中，稍后再切换"}, status_code=429)
    try:
        effective_key = key or state.cfg.api_key
        try:
            reply = test_chat(normalized, effective_key, model)["reply"]
        except RuntimeError as e:
            return JSONResponse({"ok": False, "error": f"测试对话失败：{e}"}, status_code=400)
        summary = state.switch_model(normalized, effective_key, model, persist=persist)
    finally:
        state.lock.release()
    return JSONResponse({"ok": True, "reply": reply, **{k: v for k, v in summary.items() if k != "api_key"}})



# ---------------------------------------------------------------- CLI 功能 API
async def api_sessions(request: Request) -> JSONResponse:
    state = get_state()
    try:
        limit = int(request.query_params.get("limit", "20"))
    except ValueError:
        limit = 20
    include_archived = request.query_params.get("archived") in ("1", "true", "yes")
    metas = sess.list_metas(max(1, min(limit, 200)), include_archived=include_archived)
    tab_id = (request.headers.get("x-tab-id") or "").strip()
    current = state.tabs[tab_id].agent.session_id if tab_id in state.tabs else state.agent.session_id
    try:
        total = len(sess.list_metas(1000))
    except Exception:  # noqa: BLE001
        total = len(metas)
    return JSONResponse({"ok": True, "sessions": metas, "current": current,
                         "archived": include_archived, "total": total})


async def api_session_select(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    session_id = str(body.get("id") or "").strip()
    if not session_id:
        return JSONResponse({"ok": False, "error": "缺少会话 id"}, status_code=400)
    if not state.lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "正在对话中，稍后再切换"}, status_code=429)
    try:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到这个会话"}, status_code=404)
        state.agent.load_state(data)
        if data.get("model"):
            state.cfg.model = str(data["model"])
            state.agent.set_model(url=state.cfg.base_url, key=state.cfg.api_key,
                                  model=state.cfg.model)
        state.turns = int(data.get("turns") or 0)
    finally:
        state.lock.release()
    return JSONResponse({"ok": True, "session_id": state.agent.session_id,
                         "turns": state.turns})


async def api_search(request: Request) -> JSONResponse:
    keyword = str(request.query_params.get("q") or "")
    return JSONResponse({"ok": True, "results": sess.search_sessions(keyword, limit=10)})


async def api_stats(request: Request) -> JSONResponse:
    state = get_state()
    data = state.agent.session_stats()
    data.setdefault("compact_at", state.cfg.compact_at)
    data.setdefault("context_window", state.cfg.context_window)
    return JSONResponse(data)


async def api_compact(request: Request) -> JSONResponse:
    state = get_state()
    if not state.lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "正在对话中，稍后再压缩"}, status_code=429)
    try:
        ok = state.agent.compact_now()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status_code=500)
    finally:
        state.lock.release()
    return JSONResponse({"ok": bool(ok), "messages": len(state.agent.messages)})


async def api_memory(request: Request) -> JSONResponse:
    state = get_state()
    path = memory_path(state.cfg)
    content = ""
    chars = 0
    entries = 0
    if path.is_file():
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
        chars = len(content)
        entries = sum(1 for line in content.splitlines() if line.strip().startswith("- "))
    archive = path.parent / MEMORY_ARCHIVE
    return JSONResponse({
        "ok": True, "path": str(path), "content": content[-4000:], "chars": chars,
        "entries": entries, "limit": MAX_MEMORY_CHARS,
        "archive": str(archive) if archive.is_file() else "",
    })


async def api_memory_clean(request: Request) -> JSONResponse:
    state = get_state()
    return JSONResponse(compact_memory(state.cfg))


async def api_skills(request: Request) -> JSONResponse:
    state = get_state()
    try:
        text = tool_list_skills(state.agent.ctx)
    except Exception as exc:  # noqa: BLE001
        text = f"读取技能失败：{type(exc).__name__}: {exc}"
    return JSONResponse({"ok": True, "text": text,
                         "skills": sorted(state.agent.ctx.skills)})


async def api_audit(request: Request) -> JSONResponse:
    state = get_state()
    try:
        limit = int(request.query_params.get("limit", "60"))
    except ValueError:
        limit = 60
    path = Path(state.cfg.audit_path) if state.cfg.audit_path else state.cfg.workspace / "audit.jsonl"
    entries: list[dict] = []
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, min(limit, 500)):]
            for line in lines:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass
    return JSONResponse({"ok": True, "path": str(path), "entries": entries})


async def api_model_info(request: Request) -> JSONResponse:
    state = get_state()
    return JSONResponse({
        "ok": True, "model": state.cfg.model, "base_url": state.cfg.base_url,
        "key_masked": mask_key(state.cfg.api_key), "offline": state.cfg.offline,
        "thinking": state.cfg.enable_thinking, "context_window": state.cfg.context_window,
        "compact_at": state.cfg.compact_at, "workspace": str(state.cfg.workspace),
    })


async def api_batch(request: Request) -> StreamingResponse | JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "请求体不是合法 JSON"}, status_code=400)
    tasks = [str(t).strip() for t in (body.get("tasks") or []) if str(t).strip()][:50]
    if not tasks:
        return JSONResponse({"error": "没有任务"}, status_code=400)
    auto_approve = bool(body.get("auto_approve", True))
    if not state.lock.acquire(blocking=False):
        return JSONResponse({"error": "上一轮还在执行，稍等"}, status_code=429)
    state.cfg.auto_approve = auto_approve
    sink: queue.Queue = queue.Queue()

    state.batch_cancel.clear()
    state.batch_active = True

    def push_batch(item: dict) -> None:
        state.record_event(item)
        sink.put(item)

    def worker() -> None:
        ok_count = 0
        failed = 0
        for index, task in enumerate(tasks, start=1):
            if state.batch_cancel.is_set():
                break
            push_batch({"type": "batch_start", "index": index, "total": len(tasks),
                        "task": task[:200]})
            started = time.monotonic()
            try:
                agent = Agent(state.cfg, WebUI(queue.Queue()))
                answer = agent.run_turn(task)
                st = agent.last_turn_stats or {}
                ok_count += 1
                push_batch({"type": "batch_done", "index": index, "status": "ok",
                          "steps": st.get("steps", 0),
                          "tool_calls": st.get("tool_calls", 0),
                          "end_reason": st.get("end_reason", ""),
                          "elapsed": round(time.monotonic() - started, 1),
                          "answer": str(answer)[:400]})
            except Exception as exc:  # noqa: BLE001
                failed += 1
                push_batch({"type": "batch_done", "index": index, "status": "error",
                          "elapsed": round(time.monotonic() - started, 1),
                          "error": f"{type(exc).__name__}: {exc}"})
        state.batch_active = False
        state.lock.release()
        push_batch({"type": "batch_end", "ok": ok_count, "failed": failed})
        sink.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_stream():
        loop = asyncio.get_event_loop()
        while True:
            item = await loop.run_in_executor(None, sink.get)
            if item is None:
                break
            yield "data: " + json.dumps(item, ensure_ascii=False) + "\n\n"

    return StreamingResponse(
        event_stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )




def _history_for_ui(session_id: str, fallback_messages: list[dict]) -> list[dict]:
    """历史消息优先从 .jsonl 重建（完整），失败再回退到 .json 状态。"""
    if session_id:
        try:
            transcript = sess.load_transcript_messages(session_id)
            if transcript:
                return transcript[-1500:]
        except Exception:  # noqa: BLE001
            pass
    return _ui_messages(fallback_messages)

def _ui_messages(messages: list[dict]) -> list[dict]:
    """把会话历史整理成前端可渲染的结构（跳过 system，工具调用折叠）。"""
    out: list[dict] = []
    for message in messages or []:
        role = message.get("role")
        content = message.get("content")
        if role == "system":
            continue
        if role == "user":
            text = ""
            images = 0
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text":
                        text += str(part.get("text") or "")
                    elif part.get("type") == "image_url":
                        images += 1
            if text.strip() or images:
                out.append({"role": "user", "text": text[:4000], "images": images})
        elif role == "assistant":
            text = content if isinstance(content, str) else ""
            tools = []
            for call in message.get("tool_calls") or []:
                fn = call.get("function") or {}
                tools.append({"name": fn.get("name", ""), "args": str(fn.get("arguments") or "")[:300]})
            if (text or "").strip() or tools:
                out.append({"role": "assistant", "text": text[:8000], "tools": tools})
        elif role == "tool":
            result = content if isinstance(content, str) else str(content)
            out.append({
                "role": "tool",
                "ok": not result.startswith("错误："),
                "preview": result[:500],
            })
    return out[-200:]


async def api_session_messages(request: Request) -> JSONResponse:
    state = get_state()
    session_id = str(request.query_params.get("id") or "").strip()
    if session_id:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到这个会话"}, status_code=404)
        return JSONResponse({
            "ok": True,
            "session_id": session_id,
            "messages": _ui_messages(data.get("messages") or []),
        })
    return JSONResponse({
        "ok": True,
        "session_id": state.agent.session_id,
        "messages": _history_for_ui(state.agent.session_id, state.agent.messages),
    })



async def api_chat_stop(request: Request) -> JSONResponse:
    state = get_state()
    if not state.chat_active:
        return JSONResponse({"ok": False, "error": "当前没有正在执行的任务"})
    state.agent.cancel_event.set()
    return JSONResponse({"ok": True, "stopping": True})


async def api_chat_status(request: Request) -> JSONResponse:
    state = get_state()
    return JSONResponse({
        "ok": True, "active": state.chat_active, "count": len(state.events),
        "session_id": state.agent.session_id,
    })


async def api_chat_events(request: Request) -> JSONResponse:
    state = get_state()
    try:
        since = int(request.query_params.get("since", "0"))
    except ValueError:
        since = 0
    items = [item for item in state.events if int(item.get("i", 0)) >= since]
    return JSONResponse({"ok": True, "active": state.chat_active, "events": items,
                         "session_id": state.agent.session_id})


async def api_session_export(request: Request) -> JSONResponse:
    state = get_state()
    session_id = str(request.query_params.get("id") or "").strip()
    if session_id:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到这个会话"}, status_code=404)
        messages = data.get("messages") or []
        sid = session_id
    else:
        messages = state.agent.messages
        sid = state.agent.session_id
    if request.query_params.get("format") == "json":
        payload = {
            "id": sid,
            "messages": messages,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        return JSONResponse({"ok": True, "session": payload})
    lines = [f"# dsagent 会话 {sid}", ""]
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role == "system":
            continue
        if role == "user":
            text = content if isinstance(content, str) else ""
            if isinstance(content, list):
                text = " ".join(str(p.get("text") or "") for p in content
                                if isinstance(p, dict) and p.get("type") == "text")
            if text.strip():
                lines += ["## 用户", "", text.strip(), ""]
        elif role == "assistant":
            text = content if isinstance(content, str) else ""
            if text.strip():
                lines += ["## 助手", "", text.strip(), ""]
            for call in message.get("tool_calls") or []:
                fn = call.get("function") or {}
                lines.append(f"> 工具调用：{fn.get('name', '')} `{str(fn.get('arguments') or '')[:300]}`")
                lines.append("")
        elif role == "tool":
            text = content if isinstance(content, str) else str(content)
            lines += ["> 工具结果：", "> " + text[:800].replace("\n", "\n> "), ""]
    markdown = "\n".join(lines).strip() + "\n"
    return JSONResponse({"ok": True, "session_id": sid, "markdown": markdown})


async def api_session_rename(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    sid = str(body.get("id") or "").strip()
    title = str(body.get("title") or "").strip()
    if not sid or not title:
        return JSONResponse({"ok": False, "error": "缺少会话 id 或标题"}, status_code=400)
    ok = sess.rename_session(sid, title)
    return JSONResponse({"ok": ok, "session_id": sid, "title": title})


async def api_session_delete(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    sid = str(body.get("id") or "").strip()
    if not sid:
        return JSONResponse({"ok": False, "error": "缺少会话 id"}, status_code=400)
    if sid == get_state().agent.session_id:
        return JSONResponse({"ok": False, "error": "不能删除当前正在用的会话"}, status_code=400)
    removed = sess.delete_session(sid)
    return JSONResponse({"ok": bool(removed), "session_id": sid})


async def api_session_pin(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    sid = str(body.get("id") or "").strip()
    if not sid:
        return JSONResponse({"ok": False, "error": "缺少会话 id"}, status_code=400)
    ok = sess.set_pinned(sid, bool(body.get("pinned", True)))
    return JSONResponse({"ok": ok, "session_id": sid})


async def api_batch_stop(request: Request) -> JSONResponse:
    state = get_state()
    if not state.batch_active:
        return JSONResponse({"ok": False, "error": "当前没有批量任务"})
    state.batch_cancel.set()
    return JSONResponse({"ok": True})


async def api_upload(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    name = str(body.get("name") or "upload.bin").strip()
    data = str(body.get("data") or "")
    if "," in data and data.strip().startswith("data:"):
        data = data.split(",", 1)[1]
    try:
        raw = base64.b64decode(data, validate=False)
    except Exception:
        return JSONResponse({"ok": False, "error": "文件内容不是合法 base64"}, status_code=400)
    state = get_state()
    limit_mb = int(getattr(state.cfg, "max_upload_mb", 100))
    if len(raw) > limit_mb * 1024 * 1024:
        return JSONResponse({"ok": False, "error": f"文件超过 {limit_mb}MB 上限"}, status_code=400)
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "._- ") or "upload.bin"
    target_dir = state.cfg.workspace / "output" / "uploads"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}"
    try:
        target.write_bytes(raw)
    except OSError as exc:
        return JSONResponse({"ok": False, "error": f"保存失败：{exc}"}, status_code=500)
    return JSONResponse({
        "ok": True, "name": safe, "path": str(target.relative_to(state.cfg.workspace)),
        "size": len(raw),
    })


async def api_model_params_get(request: Request) -> JSONResponse:
    cfg = get_state().cfg
    return JSONResponse({
        "ok": True, "temperature": cfg.temperature, "max_tokens": cfg.max_tokens,
        "enable_thinking": cfg.enable_thinking, "context_window": cfg.context_window,
        "compact_at": cfg.compact_at, "max_steps": cfg.max_steps,
    })


async def api_model_params_set(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    cfg = state.cfg
    try:
        if body.get("temperature") is not None:
            cfg.temperature = max(0.0, min(float(body["temperature"]), 2.0))
        if body.get("max_tokens") is not None:
            cfg.max_tokens = max(256, min(int(body["max_tokens"]), 65536))
        if body.get("max_steps") is not None:
            cfg.max_steps = max(1, min(int(body["max_steps"]), 500))
        if "enable_thinking" in body:
            cfg.enable_thinking = None if body["enable_thinking"] is None else bool(body["enable_thinking"])
        if body.get("context_window") is not None:
            cfg.context_window = max(0, int(body["context_window"]))
        if body.get("compact_at") is not None:
            cfg.compact_at = max(2000, int(body["compact_at"]))
    except (TypeError, ValueError) as exc:
        return JSONResponse({"ok": False, "error": f"参数不合法：{exc}"}, status_code=400)
    return JSONResponse({"ok": True, "temperature": cfg.temperature,
                         "max_tokens": cfg.max_tokens, "enable_thinking": cfg.enable_thinking,
                         "context_window": cfg.context_window, "compact_at": cfg.compact_at,
                         "max_steps": cfg.max_steps})


async def api_memory_save(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    content = str(body.get("content") or "")
    if len(content) > 20000:
        return JSONResponse({"ok": False, "error": "内容太长（上限 20000 字符）"}, status_code=400)
    path = memory_path(state.cfg)
    try:
        path.write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")
        compacted = compact_memory(state.cfg)
    except OSError as exc:
        return JSONResponse({"ok": False, "error": f"写入失败：{exc}"}, status_code=500)
    return JSONResponse({"ok": True, "chars": len(path.read_text(encoding="utf-8")),
                         "compacted": compacted})



# ================================================================ v24 扩展 API
def _json_body(request: Request):
    return None


async def api_files(request: Request) -> JSONResponse:
    query = str(request.query_params.get("q") or "")
    files = await asyncio.to_thread(extras().list_files, query)
    return JSONResponse({"ok": True, "files": files})


async def api_file_preview(request: Request) -> JSONResponse:
    path = str(request.query_params.get("path") or "")
    data = await asyncio.to_thread(extras().preview_file, path)
    return JSONResponse(data)


async def healthz(request: Request) -> JSONResponse:
    """给内网监控/浏览器探活用：不依赖模型调用。"""
    state = get_state()
    return JSONResponse({
        "ok": True,
        "status": "healthy",
        "model": state.cfg.model,
        "workspace": str(state.cfg.workspace),
        "session_id": state.agent.session_id,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })


async def api_templates(request: Request) -> JSONResponse:
    state = get_state()
    if request.method == "POST":
        body = await request.json()
        action = str(body.get("action") or "add")
        try:
            if action == "delete":
                items = extras().delete_template(str(body.get("name") or ""))
            else:
                items = extras().save_template(str(body.get("name") or ""),
                                               str(body.get("prompt") or ""))
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True, "templates": items})
    return JSONResponse({"ok": True, "templates": extras().list_templates()})


async def api_results(request: Request) -> JSONResponse:
    state = get_state()
    if request.method == "POST":
        body = await request.json()
        name = str(body.get("name") or "任务结果").strip()
        content = str(body.get("content") or "")
        if body.get("from_last"):
            content = state.last_answer or content
        if not content.strip():
            return JSONResponse({"ok": False, "error": "没有可保存的内容"}, status_code=400)
        saved = extras().save_result(name, content, state.agent.session_id)
        return JSONResponse({"ok": True, **saved})
    return JSONResponse({"ok": True, "results": extras().list_results()})


async def api_results_diff(request: Request) -> JSONResponse:
    a = str(request.query_params.get("a") or "")
    b = str(request.query_params.get("b") or "")
    if not a or not b:
        return JSONResponse({"ok": False, "error": "需要两个文件名"}, status_code=400)
    return JSONResponse({"ok": True, "diff": extras().diff_results(a, b)})


async def api_memory_entries(request: Request) -> JSONResponse:
    if request.method == "POST":
        body = await request.json()
        entries = body.get("entries")
        if not isinstance(entries, list):
            return JSONResponse({"ok": False, "error": "entries 必须是数组"}, status_code=400)
        info = extras().save_memory_entries([str(x) for x in entries])
        return JSONResponse({"ok": True, **info, "items": extras().memory_entries()})
    return JSONResponse({"ok": True, "items": extras().memory_entries()})


async def api_docs_search(request: Request) -> JSONResponse:
    keyword = str(request.query_params.get("q") or "")
    hits = await asyncio.to_thread(extras().search_docs, keyword)
    return JSONResponse({"ok": True, "hits": hits})


async def api_share_create(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        body = {}
    session_id = str(body.get("session_id") or "").strip()
    if session_id:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到会话"}, status_code=404)
        messages = data.get("messages") or []
        sid = session_id
    else:
        messages = state.agent.messages
        sid = state.agent.session_id
    parts = [f"<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
             f"<title>会话分享 {sid}</title><style>body{{font-family:-apple-system,'Segoe UI',"
             f"'Microsoft YaHei',sans-serif;max-width:860px;margin:40px auto;padding:0 16px;"
             f"background:#f5f7fb;color:#1f2937;line-height:1.7}}"
             f".m{{background:#fff;border:1px solid #e4e9f2;border-radius:12px;padding:12px 16px;"
             f"margin:10px 0;white-space:pre-wrap}}.u{{background:#e8f1ff}}.r{{color:#8493a8;"
             f"font-size:12px}}</style></head><body>"]
    parts.append(f"<h2>dsagent 会话分享</h2><div class='r'>会话：{sid} · 分享时间："
                 f"{time.strftime('%Y-%m-%d %H:%M:%S')}</div>")
    for message in messages:
        role = message.get("role")
        content = message.get("content")
        if role not in ("user", "assistant"):
            continue
        text = content if isinstance(content, str) else ""
        if not text.strip():
            continue
        label = "用户" if role == "user" else "助手"
        cls = "m u" if role == "user" else "m"
        escaped = (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        parts.append(f"<div class='r'>{label}</div><div class='{cls}'>{escaped}</div>")
    parts.append("</body></html>")
    name = extras().save_share("".join(parts))
    return JSONResponse({"ok": True, "url": f"/share/{name}", "name": name})


async def share_page(request: Request) -> HTMLResponse:
    name = str(request.path_params.get("name") or "")
    html = extras().read_share(name)
    if html is None:
        return HTMLResponse("分享不存在或已过期", status_code=404)
    return HTMLResponse(html)


async def api_schedule(request: Request) -> JSONResponse:
    state = get_state()
    if request.method == "POST":
        body = await request.json()
        action = str(body.get("action") or "add")
        if action == "delete":
            return JSONResponse({"ok": state.scheduler.delete(str(body.get("id") or "")),
                                 "jobs": state.scheduler.list()})
        if action == "toggle":
            job = state.scheduler.toggle(str(body.get("id") or ""))
            return JSONResponse({"ok": job is not None, "job": job, "jobs": state.scheduler.list()})
        try:
            job = state.scheduler.add(str(body.get("prompt") or ""),
                                      int(body.get("every_minutes") or 60))
        except (ValueError, TypeError) as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True, "job": job, "jobs": state.scheduler.list()})
    return JSONResponse({"ok": True, "jobs": state.scheduler.list()})


async def api_queue(request: Request) -> JSONResponse:
    state = get_state()
    if request.method == "POST":
        body = await request.json()
        action = str(body.get("action") or "add")
        if action == "clear":
            removed = state.queue.clear(only_done=bool(body.get("only_done", True)))
            return JSONResponse({"ok": True, "removed": removed, "items": state.queue.list()})
        try:
            item = state.queue.add(str(body.get("task") or ""))
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return JSONResponse({"ok": True, "item": item, "items": state.queue.list()})
    return JSONResponse({"ok": True, "items": state.queue.list()})


async def api_session_archive(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    sid = str(body.get("id") or "").strip()
    if not sid:
        return JSONResponse({"ok": False, "error": "缺少会话 id"}, status_code=400)
    ok = sess.set_archived(sid, bool(body.get("archived", True)))
    return JSONResponse({"ok": ok, "session_id": sid})


async def api_sessions_cleanup(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        body = {}
    only_archived = bool(body.get("archived_only", True))
    older_days = float(body.get("older_days") or 0)
    removed = []
    now = time.time()
    for meta in sess.list_metas(1000, include_archived=True):
        if only_archived and not meta.get("archived"):
            continue
        if older_days > 0:
            updated = str(meta.get("updated_at") or "")
            try:
                ts = time.mktime(time.strptime(updated[:19], "%Y-%m-%dT%H:%M:%S"))
            except (ValueError, OverflowError):
                ts = 0
            if now - ts < older_days * 86400:
                continue
        if sess.delete_session(meta["id"]):
            removed.append(meta["id"])
    return JSONResponse({"ok": True, "removed": removed, "count": len(removed)})


async def api_session_import(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    payload = body.get("session") if isinstance(body.get("session"), dict) else body
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return JSONResponse({"ok": False, "error": "缺少 messages"}, status_code=400)
    sid = new_session_id()
    state_dict = {
        "id": sid,
        "title": str(payload.get("title") or "导入的会话")[:60],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "turns": int(payload.get("turns") or 1),
        "totals": payload.get("totals") or {},
        "messages": messages,
    }
    sess.save(state_dict)
    return JSONResponse({"ok": True, "session_id": sid})



# ================================================================ 多标签独立会话
async def api_tab_info(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    agent = tab.agent
    return JSONResponse({
        "model": state.cfg.model, "base_url": state.cfg.base_url, "offline": state.cfg.offline,
        "workspace": str(state.cfg.workspace), "session_id": agent.session_id,
        "auto_approve": state.cfg.auto_approve, "key_masked": mask_key(state.cfg.api_key),
        "skills": sorted(agent.ctx.skills),
        "context_window": agent._context_window(), "context_pct": agent._context_pct(),
        "context_tokens": agent._context_pressure(), "compact_at": state.cfg.compact_at,
        "thinking": state.cfg.enable_thinking, "max_images": state.cfg.max_images,
        "max_upload_mb": state.cfg.max_upload_mb, "capabilities": state.capabilities,
        "tab_id": tab.tab_id,
    })


async def api_tab_reset(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    tab.agent.reset()
    tab.agent.session_id = new_session_id()
    tab.agent.session_path = sess.transcript_path(tab.agent.session_id)
    tab.active = False
    return JSONResponse({"ok": True, "session_id": tab.agent.session_id, "tab_id": tab.tab_id})


async def api_tab_select(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    session_id = str(body.get("id") or "").strip()
    if not session_id:
        return JSONResponse({"ok": False, "error": "缺少会话 id"}, status_code=400)
    busy = tab.lock.locked()
    if busy:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到这个会话"}, status_code=404)
        running_session = tab.agent.session_id
        state.background[f"{tab.tab_id}:{running_session}"] = tab
        if len(state.background) > 10:
            for old_key in list(state.background)[:-10]:
                if not state.background[old_key].active:
                    state.background.pop(old_key, None)
        new_tab = TabState(state, tab.tab_id)
        new_tab.agent.load_state(data)
        state.tabs[tab.tab_id] = new_tab
        return JSONResponse({"ok": True, "session_id": new_tab.agent.session_id,
                             "tab_id": tab.tab_id, "background": running_session})
    if not tab.lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "正在切换，请稍后再试"}, status_code=429)
    try:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到这个会话"}, status_code=404)
        tab.agent.load_state(data)
    finally:
        tab.lock.release()
    return JSONResponse({"ok": True, "session_id": tab.agent.session_id, "tab_id": tab.tab_id})


async def api_tab_messages(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    session_id = str(request.query_params.get("id") or "").strip()
    if session_id:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到这个会话"}, status_code=404)
        return JSONResponse({"ok": True, "session_id": session_id,
                             "messages": _history_for_ui(session_id, data.get("messages") or [])})
    return JSONResponse({"ok": True, "session_id": tab.agent.session_id,
                         "messages": _history_for_ui(tab.agent.session_id, tab.agent.messages)})


async def api_tab_status(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    return JSONResponse({"ok": True, "active": tab.active, "count": len(tab.events),
                         "session_id": tab.agent.session_id, "tab_id": tab.tab_id})


async def api_tab_stop(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    if not tab.active:
        return JSONResponse({"ok": False, "error": "这个标签页没有正在执行的任务"})
    tab.agent.cancel_event.set()
    return JSONResponse({"ok": True, "stopping": True})


async def api_tab_events(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    try:
        since = int(request.query_params.get("since", "0"))
    except ValueError:
        since = 0
    items = [item for item in tab.events if int(item.get("i", 0)) >= since]
    return JSONResponse({"ok": True, "active": tab.active, "events": items,
                         "session_id": tab.agent.session_id})


async def api_tab_chat(request: Request) -> StreamingResponse | JSONResponse:
    state, tab = _tab_state(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "请求体不是合法 JSON"}, status_code=400)

    mode = str(body.get("mode") or "").strip()
    message = str(body.get("message") or "").strip()
    images = body.get("images") or []
    content: str | list = message
    if mode in ("regenerate", "edit_last"):
        messages = tab.agent.messages
        last_user = None
        for index in range(len(messages) - 1, -1, -1):
            if messages[index].get("role") == "user":
                last_user = index
                break
        if last_user is None:
            return JSONResponse({"error": "没有可重发的用户消息"}, status_code=400)
        original = messages[last_user].get("content")
        original_text = original if isinstance(original, str) else ""
        if mode == "edit_last":
            run_content = str(body.get("text") or "").strip()
            if not run_content:
                return JSONResponse({"error": "编辑后的内容为空"}, status_code=400)
        else:
            run_content = original_text
            if not run_content:
                return JSONResponse({"error": "上一条消息没有文字内容"}, status_code=400)
        try:
            branch = sess.load(tab.agent.session_id) or {}
            branch = json.loads(json.dumps(branch))
            branch["id"] = new_session_id()
            branch["title"] = (branch.get("title") or "会话") + "（分支）"
            branch["messages"] = messages[:last_user]
            branch["turns"] = max(0, int(branch.get("turns") or 1) - 1)
            sess.save(branch)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": f"创建分支失败：{exc}"}, status_code=500)
        content = run_content
        message = run_content
    elif isinstance(images, list) and images:
        parts: list[dict] = []
        if message:
            parts.append({"type": "text", "text": message})
        from .images import compress_data_url

        for data_url in images[: state.cfg.max_images]:
            if isinstance(data_url, str) and data_url.startswith("data:image"):
                shrunk, _note = compress_data_url(data_url)
                parts.append({"type": "image_url", "image_url": {"url": shrunk}})
        if parts:
            content = parts
    if tab.anchors:
        prefix = "【用户钉住的重要上下文，请始终纳入考虑，不要丢失】\n" + "\n".join(
            f"- ({item.get('role')}) {item.get('text', '')[:800]}" for item in tab.anchors)
        if isinstance(content, str):
            content = prefix + "\n\n" + content
        elif isinstance(content, list):
            content = [{"type": "text", "text": prefix}] + content
    if not message and content == message:
        return JSONResponse({"error": "消息为空"}, status_code=400)

    if not tab.lock.acquire(blocking=False):
        tab.agent.cancel_event.set()
        deadline = time.time() + 20
        acquired = False
        while time.time() < deadline:
            time.sleep(0.2)
            if tab.lock.acquire(blocking=False):
                acquired = True
                break
        if not acquired:
            return JSONResponse({"error": "这个标签页上一轮还在收尾，稍等几秒"}, status_code=429)

    tab.events = []
    tab.active = True
    tab.started_at = time.time()
    tab.finished_at = 0.0
    tab.last_error = ""
    tab.agent.cancel_event.clear()
    sink: queue.Queue = queue.Queue()
    tab.agent.ui = WebUI(sink, recorder=tab.record_event)

    def push(item: dict) -> None:
        tab.record_event(item)
        sink.put(item)

    def worker() -> None:
        try:
            answer = _run_with_degrade(state.cfg, tab.agent, content, push)
            for warning in self_check_answer(answer):
                push({"type": "warn", "text": "自检：" + warning})
            tab.last_answer = answer or ""
            push({"type": "done", "answer": answer})
        except Exception as exc:  # noqa: BLE001
            tab.last_error = f"{type(exc).__name__}: {exc}"[:300]
            push({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
            push({"type": "done", "answer": ""})
        finally:
            tab.active = False
            tab.finished_at = time.time()
            try:
                key = next((k for k, v in state.background.items() if v is tab), "")
                if key:
                    info = sess.load(tab.agent.session_id) or {}
                    title = str(info.get("title") or tab.agent.session_id)
                    record = {
                        "key": key,
                        "session_id": tab.agent.session_id,
                        "title": title,
                        "ok": not tab.last_error,
                        "error": tab.last_error,
                        "finished_at": tab.finished_at,
                        "elapsed": round(tab.finished_at - (tab.started_at or tab.finished_at), 1),
                    }
                    state.background_history.insert(0, record)
                    state.background_history = state.background_history[:20]
                    state.notification_seq += 1
                    state.notifications.insert(0, {
                        "id": state.notification_seq,
                        "type": "background_done",
                        "text": ("后台任务完成：" if not tab.last_error else "后台任务失败：") + title,
                        "session_id": tab.agent.session_id,
                        "ok": not tab.last_error,
                    })
                    state.notifications = state.notifications[:30]
            except Exception:  # noqa: BLE001
                pass
            tab.lock.release()
            sink.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_stream():
        loop = asyncio.get_event_loop()
        while True:
            item = await loop.run_in_executor(None, sink.get)
            if item is None:
                break
            yield "data: " + json.dumps(item, ensure_ascii=False) + "\n\n"

    return StreamingResponse(
        event_stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def api_tab_export(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    session_id = str(request.query_params.get("id") or "").strip()
    if session_id:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到会话"}, status_code=404)
        messages = data.get("messages") or []
        sid = session_id
    else:
        messages = tab.agent.messages
        sid = tab.agent.session_id
    if request.query_params.get("format") == "json":
        return JSONResponse({"ok": True, "session": {"id": sid, "messages": messages,
                                                     "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S")}})
    lines = [f"# dsagent 会话 {sid}", ""]
    for item in messages:
        role = item.get("role")
        text = item.get("content")
        if role not in ("user", "assistant") or not isinstance(text, str) or not text.strip():
            continue
        lines += [f"## {'用户' if role == 'user' else '助手'}", "", text.strip(), ""]
    return JSONResponse({"ok": True, "session_id": sid, "markdown": "\n".join(lines)})



async def api_undo_status(request: Request) -> JSONResponse:
    state = get_state()
    from .undo import last

    return JSONResponse({"ok": True, "last": last(state.cfg.workspace)})


async def api_undo_last(request: Request) -> JSONResponse:
    state = get_state()
    if not state.lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "正在对话中，稍后再撤销"}, status_code=429)
    try:
        from .undo import restore_last

        entry = restore_last(state.cfg.workspace)
    finally:
        state.lock.release()
    if entry is None:
        return JSONResponse({"ok": False, "error": "没有可撤销的写入"})
    return JSONResponse({"ok": True, "restored": entry})



async def api_workspace_status(request: Request) -> JSONResponse:
    state = get_state()
    import json as _json

    recent_file = state.cfg.workspace / "output" / "workspace-recent.json"
    recent = []
    try:
        recent = _json.loads(recent_file.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        recent = []
    return JSONResponse({"ok": True, "workspace": str(state.cfg.workspace), "recent": recent[:10]})


async def api_workspace_switch(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    raw = str(body.get("path") or "").strip()
    if not raw:
        return JSONResponse({"ok": False, "error": "路径为空"}, status_code=400)
    target = Path(raw).expanduser()
    if not target.is_dir():
        return JSONResponse({"ok": False, "error": f"目录不存在：{target}"}, status_code=400)
    target = target.resolve()
    state.cfg.workspace = target
    try:
        state.extras.workspace = target
        state.extras.output = target / "output"
        state.extras.memory_path = target / "AGENTS.md"
    except Exception:  # noqa: BLE001
        pass
    state.agent = Agent(state.cfg, WebUI(queue.Queue()), mcp=state.mcp)
    state.tabs.clear()
    try:
        recent_file = target / "output" / "workspace-recent.json"
        recent_file.parent.mkdir(parents=True, exist_ok=True)
        recent = []
        if recent_file.is_file():
            import json as _json

            recent = _json.loads(recent_file.read_text(encoding="utf-8"))
        recent = [str(target)] + [p for p in recent if p != str(target)]
        recent_file.write_text(json.dumps(recent[:10], ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse({"ok": True, "workspace": str(target)})


async def api_save_text(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    name = str(body.get("name") or "saved").strip()
    content = str(body.get("content") or "")
    ext = str(body.get("ext") or "txt").strip().lstrip(".") or "txt"
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "._- ") or "saved"
    folder = state.cfg.workspace / "output" / "files"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}.{ext}"
    try:
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return JSONResponse({"ok": True, "path": str(target.relative_to(state.cfg.workspace))})


async def api_save_table(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    rows = body.get("rows") or []
    name = str(body.get("name") or "table").strip()
    if not isinstance(rows, list) or not rows:
        return JSONResponse({"ok": False, "error": "没有表格数据"}, status_code=400)
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "._- ") or "table"
    folder = state.cfg.workspace / "output" / "files"
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}"
    csv_path = base.with_suffix(".csv")
    try:
        import csv

        with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            for row in rows:
                writer.writerow([str(cell) for cell in (row if isinstance(row, list) else [row])])
    except OSError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    result = {"ok": True, "path": str(csv_path.relative_to(state.cfg.workspace))}
    try:
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        for row in rows:
            ws.append([str(cell) if cell is not None else "" for cell in (row if isinstance(row, list) else [row])])
        xlsx_path = base.with_suffix(".xlsx")
        wb.save(xlsx_path)
        result["xlsx"] = str(xlsx_path.relative_to(state.cfg.workspace))
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse(result)


async def api_memory_extract(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        body = {}
    session_id = str(body.get("session_id") or "").strip()
    messages = state.agent.messages
    if session_id:
        data = sess.load(session_id)
        if data is None:
            return JSONResponse({"ok": False, "error": "找不到会话"}, status_code=404)
        messages = data.get("messages") or []
    keywords = ("约定", "以后", "规则", "口径", "默认", "记住", "固定", "规范", "流程", "必须", "不要")
    candidates: list[str] = []
    for message in messages:
        if message.get("role") not in ("assistant", "user"):
            continue
        text = message.get("content")
        if not isinstance(text, str):
            continue
        for line in text.splitlines():
            line = line.strip(" -*\t")
            if 8 <= len(line) <= 120 and any(k in line for k in keywords):
                entry = f"- [{time.strftime('%Y-%m-%d')}] {line}"
                if entry not in candidates:
                    candidates.append(entry)
            if len(candidates) >= 8:
                break
        if len(candidates) >= 8:
            break
    return JSONResponse({"ok": True, "candidates": candidates[:8]})



# ================================================================ v30：提示词 / 锚点 / 预设
def _prompt_dir(workspace: Path) -> Path:
    folder = Path(workspace) / "output" / "prompts"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _prompt_profiles(workspace: Path) -> dict:
    path = _prompt_dir(workspace) / "profiles.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"active": "", "profiles": {}}


def _save_prompt_profiles(workspace: Path, data: dict) -> None:
    path = _prompt_dir(workspace) / "profiles.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _prompt_override_path(workspace: Path) -> Path:
    root = Path.cwd() if (Path.cwd() / "start.py").is_file() else Path(workspace)
    return root / "output" / "prompt-override.txt"


async def api_prompt(request: Request) -> JSONResponse:
    state = get_state()
    workspace = state.cfg.workspace
    data = _prompt_profiles(workspace)
    override = ""
    try:
        override = _prompt_override_path(workspace).read_text(encoding="utf-8")
    except OSError:
        override = ""
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
        action = str(body.get("action") or "save")
        name = str(body.get("name") or "").strip()[:60]
        content = str(body.get("content") or "")
        profiles = data.get("profiles") or {}
        history_path = _prompt_dir(workspace) / "history.jsonl"
        if action == "save":
            if not name or not content.strip():
                return JSONResponse({"ok": False, "error": "名称和内容不能为空"}, status_code=400)
            profiles[name] = {"content": content, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            data["profiles"] = profiles
            _save_prompt_profiles(workspace, data)
            try:
                with history_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                         "action": "save", "name": name,
                                         "content": content}, ensure_ascii=False) + "\n")
            except OSError:
                pass
        elif action == "delete":
            profiles.pop(name, None)
            if data.get("active") == name:
                data["active"] = ""
            data["profiles"] = profiles
            _save_prompt_profiles(workspace, data)
        elif action == "activate":
            item = profiles.get(name)
            if not item:
                return JSONResponse({"ok": False, "error": "没有这个配置"}, status_code=404)
            data["active"] = name
            _save_prompt_profiles(workspace, data)
            override_file = _prompt_override_path(workspace)
            override_file.parent.mkdir(parents=True, exist_ok=True)
            override_file.write_text(item.get("content") or "", encoding="utf-8")
            state.agent = Agent(state.cfg, WebUI(queue.Queue()), mcp=state.mcp)
            state.tabs.clear()
        elif action == "restore":
            try:
                index = int(body.get("index"))
            except (TypeError, ValueError):
                return JSONResponse({"ok": False, "error": "index 不合法"}, status_code=400)
            records = []
            try:
                for line in history_path.read_text(encoding="utf-8").splitlines():
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            except OSError:
                records = []
            if not (0 <= index < len(records)):
                return JSONResponse({"ok": False, "error": "历史记录不存在"}, status_code=404)
            item = records[index]
            profiles[item["name"]] = {"content": item["content"],
                                       "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            data["profiles"] = profiles
            _save_prompt_profiles(workspace, data)
        else:
            return JSONResponse({"ok": False, "error": "未知 action"}, status_code=400)
        data = _prompt_profiles(workspace)
    history = []
    try:
        for line in (_prompt_dir(workspace) / "history.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                history.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return JSONResponse({
        "ok": True,
        "active": data.get("active", ""),
        "profiles": [{"name": k, "updated_at": v.get("updated_at", "")}
                     for k, v in (data.get("profiles") or {}).items()],
        "content": ((data.get("profiles") or {}).get(str(request.query_params.get("name") or data.get("active") or "")) or {}).get("content", override),
        "history": list(reversed(history))[:30],
    })


def _presets_path(workspace: Path) -> Path:
    return Path(workspace) / "output" / "model-presets.json"


def _default_presets() -> dict:
    return {
        "快速": {"temperature": 0.2, "max_tokens": 2048, "enable_thinking": False, "max_steps": 30},
        "标准": {"temperature": 0.3, "max_tokens": 8192, "enable_thinking": None, "max_steps": 60},
        "严谨": {"temperature": 0.1, "max_tokens": 16000, "enable_thinking": True, "max_steps": 120},
    }


def _load_presets(workspace: Path) -> dict:
    try:
        data = json.loads(_presets_path(workspace).read_text(encoding="utf-8"))
        if isinstance(data, dict) and data:
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return _default_presets()


async def api_model_presets(request: Request) -> JSONResponse:
    state = get_state()
    presets = _load_presets(state.cfg.workspace)
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
        action = str(body.get("action") or "apply")
        name = str(body.get("name") or "").strip()
        if action == "save":
            params = body.get("params") or {}
            presets[name or f"预设{len(presets) + 1}"] = {
                "temperature": float(params.get("temperature", state.cfg.temperature)),
                "max_tokens": int(params.get("max_tokens", state.cfg.max_tokens)),
                "enable_thinking": params.get("enable_thinking", state.cfg.enable_thinking),
                "max_steps": int(params.get("max_steps", state.cfg.max_steps)),
            }
            _presets_path(state.cfg.workspace).parent.mkdir(parents=True, exist_ok=True)
            _presets_path(state.cfg.workspace).write_text(
                json.dumps(presets, ensure_ascii=False, indent=1), encoding="utf-8")
            return JSONResponse({"ok": True, "presets": presets})
        if action == "delete":
            presets.pop(name, None)
            _presets_path(state.cfg.workspace).write_text(
                json.dumps(presets, ensure_ascii=False, indent=1), encoding="utf-8")
            return JSONResponse({"ok": True, "presets": presets})
        item = presets.get(name)
        if not item:
            return JSONResponse({"ok": False, "error": "没有这个预设"}, status_code=404)
        state.cfg.temperature = float(item.get("temperature", state.cfg.temperature))
        state.cfg.max_tokens = int(item.get("max_tokens", state.cfg.max_tokens))
        state.cfg.max_steps = int(item.get("max_steps", state.cfg.max_steps))
        if "enable_thinking" in item:
            state.cfg.enable_thinking = item["enable_thinking"]
        return JSONResponse({"ok": True, "applied": name, "temperature": state.cfg.temperature,
                             "max_tokens": state.cfg.max_tokens,
                             "enable_thinking": state.cfg.enable_thinking,
                             "max_steps": state.cfg.max_steps})
    return JSONResponse({"ok": True, "presets": presets})


async def api_tab_anchors(request: Request) -> JSONResponse:
    state, tab = _tab_state(request)
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
        action = str(body.get("action") or "add")
        if action == "clear":
            tab.anchors = []
            return JSONResponse({"ok": True, "anchors": tab.anchors})
        if action == "delete":
            try:
                index = int(body.get("index"))
            except (TypeError, ValueError):
                return JSONResponse({"ok": False, "error": "index 不合法"}, status_code=400)
            if 0 <= index < len(tab.anchors):
                tab.anchors.pop(index)
            return JSONResponse({"ok": True, "anchors": tab.anchors})
        text = str(body.get("text") or "").strip()
        role = str(body.get("role") or "assistant")
        if not text:
            return JSONResponse({"ok": False, "error": "内容为空"}, status_code=400)
        if len(tab.anchors) >= 8:
            return JSONResponse({"ok": False, "error": "最多钉 8 条"}, status_code=400)
        tab.anchors.append({"role": role, "text": text[:4000],
                            "ts": time.strftime("%H:%M:%S")})
        return JSONResponse({"ok": True, "anchors": tab.anchors})
    return JSONResponse({"ok": True, "anchors": tab.anchors})



async def api_open_folder(request: Request) -> JSONResponse:
    """在服务器本机打开资源管理器并定位到文件/目录（内网单机用）。"""
    state = get_state()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    raw = str(body.get("path") or "").strip()
    if not raw:
        return JSONResponse({"ok": False, "error": "路径为空"}, status_code=400)
    target = Path(raw)
    if not target.is_absolute():
        target = state.cfg.workspace / target
    try:
        target = target.resolve()
    except OSError:
        pass
    if not target.exists():
        matches = []
        try:
            for path in state.cfg.workspace.rglob("*"):
                if path.is_file() and path.name.endswith(target.name):
                    matches.append(path)
                    if len(matches) > 3:
                        break
        except OSError:
            matches = []
        if len(matches) == 1:
            target = matches[0]
        else:
            return JSONResponse({"ok": False, "error": f"路径不存在：{target}"}, status_code=404)
    directory = target if target.is_dir() else target.parent
    try:
        import subprocess
        import sys as _sys

        if _sys.platform.startswith("win"):
            if target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                subprocess.Popen(["explorer", str(directory)])
        elif _sys.platform == "darwin":
            subprocess.Popen(["open", str(directory)])
        else:
            subprocess.Popen(["xdg-open", str(directory)])
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": f"打开失败：{exc}"}, status_code=500)
    return JSONResponse({"ok": True, "path": str(directory)})



async def api_tab_background(request: Request) -> JSONResponse:
    state = get_state()
    try:
        metas = {str(m.get("id")): m for m in sess.list_metas(200)}
    except Exception:  # noqa: BLE001
        metas = {}
    items = []
    now = time.time()
    for key, tab in list(state.background.items()):
        session_id = tab.agent.session_id
        meta = metas.get(session_id, {})
        start = tab.started_at or now
        end = tab.finished_at or now
        items.append({
            "key": key,
            "session_id": session_id,
            "title": str(meta.get("title") or session_id),
            "active": bool(tab.active),
            "started_at": start,
            "elapsed": round(max(0.0, end - start), 1),
            "events": len(tab.events),
            "error": tab.last_error,
        })
    return JSONResponse({"ok": True, "items": items,
                         "history": state.background_history[:10],
                         "notification_seq": state.notification_seq,
                         "active": sum(1 for x in items if x["active"])})


async def api_tab_background_stop(request: Request) -> JSONResponse:
    state = get_state()
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "请求体不是合法 JSON"}, status_code=400)
    key = str(body.get("key") or "").strip()
    tab = state.background.get(key)
    if tab is None:
        return JSONResponse({"ok": False, "error": "找不到这个后台任务"}, status_code=404)
    if not tab.active:
        return JSONResponse({"ok": True, "already_finished": True})
    tab.agent.cancel_event.set()
    return JSONResponse({"ok": True, "key": key})


async def api_notifications(request: Request) -> JSONResponse:
    state = get_state()
    try:
        after = int(request.query_params.get("after") or 0)
    except ValueError:
        after = 0
    items = [n for n in state.notifications if int(n.get("id") or 0) > after]
    return JSONResponse({"ok": True, "items": items, "last": state.notification_seq})



async def api_session_summary(request: Request) -> JSONResponse:
    session_id = str(request.query_params.get("id") or "").strip()
    if not session_id:
        return JSONResponse({"ok": False, "error": "缺少会话 id"}, status_code=400)
    path = sess.summary_path(session_id)
    if not path.is_file():
        return JSONResponse({"ok": False, "error": "这个会话还没有压缩摘要"}, status_code=404)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return JSONResponse({"ok": True, "session_id": session_id, "text": text[:20000]})


routes = [
    Route("/api/session/messages", api_session_messages),
    Route("/api/session/summary", api_session_summary),
    Route("/api/chat/stop", api_chat_stop, methods=["POST"]),
    Route("/api/chat/status", api_chat_status),
    Route("/api/chat/events", api_chat_events),
    Route("/api/session/export", api_session_export),
    Route("/api/session/rename", api_session_rename, methods=["POST"]),
    Route("/api/session/delete", api_session_delete, methods=["POST"]),
    Route("/api/session/pin", api_session_pin, methods=["POST"]),
    Route("/api/batch/stop", api_batch_stop, methods=["POST"]),
    Route("/api/upload", api_upload, methods=["POST"]),
    Route("/api/model/params", api_model_params_get),
    Route("/api/model/params/set", api_model_params_set, methods=["POST"]),
    Route("/api/memory/save", api_memory_save, methods=["POST"]),
    Route("/healthz", healthz),
    Route("/api/undo/status", api_undo_status),
    Route("/api/open-folder", api_open_folder, methods=["POST"]),
    Route("/api/prompt", api_prompt, methods=["GET", "POST"]),
    Route("/api/model/presets", api_model_presets, methods=["GET", "POST"]),
    Route("/api/tab/anchors", api_tab_anchors, methods=["GET", "POST"]),
    Route("/api/workspace/status", api_workspace_status),
    Route("/api/workspace/switch", api_workspace_switch, methods=["POST"]),
    Route("/api/save/text", api_save_text, methods=["POST"]),
    Route("/api/save/table", api_save_table, methods=["POST"]),
    Route("/api/memory/extract", api_memory_extract, methods=["POST"]),
    Route("/api/undo/last", api_undo_last, methods=["POST"]),
    Route("/api/tab/info", api_tab_info),
    Route("/api/tab/chat", api_tab_chat, methods=["POST"]),
    Route("/api/tab/reset", api_tab_reset, methods=["POST"]),
    Route("/api/tab/select", api_tab_select, methods=["POST"]),
    Route("/api/tab/messages", api_tab_messages),
    Route("/api/tab/status", api_tab_status),
    Route("/api/tab/background", api_tab_background),
    Route("/api/tab/background/stop", api_tab_background_stop, methods=["POST"]),
    Route("/api/notifications", api_notifications),
    Route("/api/tab/events", api_tab_events),
    Route("/api/tab/stop", api_tab_stop, methods=["POST"]),
    Route("/api/tab/export", api_tab_export),
    Route("/api/model/capabilities", lambda request: JSONResponse({"ok": True, "capabilities": get_state().capabilities})),
    Route("/api/files", api_files),
    Route("/api/file/preview", api_file_preview),
    Route("/api/templates", api_templates, methods=["GET", "POST"]),
    Route("/api/results", api_results, methods=["GET", "POST"]),
    Route("/api/results/diff", api_results_diff),
    Route("/api/memory/entries", api_memory_entries, methods=["GET", "POST"]),
    Route("/api/docs/search", api_docs_search),
    Route("/api/share", api_share_create, methods=["POST"]),
    Route("/share/{name}", share_page),
    Route("/api/schedule", api_schedule, methods=["GET", "POST"]),
    Route("/api/queue", api_queue, methods=["GET", "POST"]),
    Route("/api/session/archive", api_session_archive, methods=["POST"]),
    Route("/api/sessions/cleanup", api_sessions_cleanup, methods=["POST"]),
    Route("/api/session/import", api_session_import, methods=["POST"]),
    Route("/", index),
    Route("/api/info", api_info),
    Route("/api/chat", api_chat, methods=["POST"]),
    Route("/api/reset", api_reset, methods=["POST"]),
    Route("/api/model/probe", api_model_probe, methods=["POST"]),
    Route("/api/model/apply", api_model_apply, methods=["POST"]),
    Route("/api/sessions", api_sessions),
    Route("/api/session/select", api_session_select, methods=["POST"]),
    Route("/api/search", api_search),
    Route("/api/stats", api_stats),
    Route("/api/compact", api_compact, methods=["POST"]),
    Route("/api/memory", api_memory),
    Route("/api/memory/clean", api_memory_clean, methods=["POST"]),
    Route("/api/skills", api_skills),
    Route("/api/audit", api_audit),
    Route("/api/model/info", api_model_info),
    Route("/api/batch", api_batch, methods=["POST"]),
]



WEB_LOGIN_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>what · 访问口令</title><style>body{font-family:-apple-system,"Microsoft YaHei",sans-serif;
background:#f5f7fb;display:flex;align-items:center;justify-content:center;height:100vh;margin:0}
.card{background:#fff;border:1px solid #e4e9f2;border-radius:16px;padding:28px 32px;width:min(380px,90vw);
box-shadow:0 20px 60px rgba(15,23,42,.12)}h2{margin:0 0 6px;font-size:20px}
p{color:#6b7f99;font-size:13px;margin:0 0 16px}input{width:100%;box-sizing:border-box;padding:10px 12px;
border:1px solid #d4dce8;border-radius:10px;font-size:15px;margin-bottom:12px}
button{width:100%;padding:10px;border:0;border-radius:10px;background:#2f81f7;color:#fff;font-size:15px;cursor:pointer}
.err{color:#d99a94;font-size:13px;margin-bottom:10px}</style></head><body>
<div class="card"><h2>what · 需要访问口令</h2>
<p>这台电脑上的 AI 助手，输入管理员给的口令后使用。</p>
<form method="GET" id="f"><input type="password" id="t" placeholder="访问口令" autofocus>
<button type="submit">进入</button></form></div>
<script>document.getElementById('f').onsubmit=function(e){
e.preventDefault();location.href='/?token='+encodeURIComponent(document.getElementById('t').value);};</script>
</body></html>"""


class WebTokenMiddleware(BaseHTTPMiddleware):
    """设置了 DSAGENT_WEB_TOKEN 时，所有页面/接口都要口令（cookie 记住）。"""

    async def dispatch(self, request, call_next):
        token = _web_env("DSAGENT_WEB_TOKEN")
        if not token:
            return await call_next(request)
        if request.url.path in ("/healthz",):
            return await call_next(request)
        supplied = (request.query_params.get("token") or
                    request.cookies.get("ds_web_token") or "")
        if supplied == token:
            response = await call_next(request)
            if request.query_params.get("token"):
                response.set_cookie("ds_web_token", token, httponly=True, samesite="lax")
            return response
        if request.url.path in ("/", "/index.html"):
            return HTMLResponse(WEB_LOGIN_HTML, status_code=401)
        return JSONResponse({"ok": False, "error": "需要访问口令"}, status_code=401)


app = Starlette(routes=routes, middleware=[Middleware(WebTokenMiddleware)])


INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>dsagent 控制台</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: "Microsoft YaHei", "Segoe UI", system-ui, sans-serif;
         background:#0f1115; color:#e6e6e6; height:100vh; display:flex; flex-direction:column; }
  header { padding:10px 16px; border-bottom:1px solid #232733; display:flex; gap:14px;
           align-items:center; flex-wrap:wrap; background:#13161d; }
  header b { color:#5ec8ff; font-size:15px; }
  .meta { color:#8a93a6; font-size:12px; }
  .pill { background:#1b2130; border:1px solid #2b3345; border-radius:999px; padding:2px 9px;
          font-size:12px; color:#9fb0c9; }
  header .grow { flex:1; }
  button { background:#1d2536; color:#cfe3ff; border:1px solid #2c3a55; border-radius:8px;
           padding:6px 12px; cursor:pointer; font-size:13px; }
  button:hover { background:#243049; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  main { flex:1; overflow-y:auto; padding:18px 16px 8px; }
  .turn { max-width: 980px; margin: 0 auto 16px; }
  .user { background:#1c2a44; border:1px solid #2b4266; border-radius:12px; padding:10px 14px;
          margin-left:auto; max-width:80%; width:fit-content; white-space:pre-wrap; }
  .assistant { background:#151a24; border:1px solid #232c3d; border-radius:12px; padding:12px 14px;
               white-space:pre-wrap; line-height:1.6; }
  .tool { margin:6px 0; border-left:2px solid #3a4a6b; padding:4px 10px; color:#8fa6c8;
          font-size:12.5px; background:#121722; border-radius:0 6px 6px 0; white-space:pre-wrap; }
  .tool .name { color:#c792ea; }
  .tool.ok { border-left-color:#3d8b5f; }
  .tool.err { border-left-color:#a94442; color:#e08d8b; }
  .note { color:#8a93a6; font-size:12px; margin:4px 0; }
  .warn { color:#e0b95a; font-size:13px; margin:6px 0; }
  .errline { color:#ff7b72; font-size:13px; margin:6px 0; }
  .images { display:flex; gap:8px; flex-wrap:wrap; margin:8px 0; }
  .images img { max-height:180px; border-radius:8px; border:1px solid #2b3345; }
  footer { border-top:1px solid #232733; padding:10px 16px 14px; background:#13161d; }
  .inputrow { max-width: 980px; margin:0 auto; display:flex; gap:8px; align-items:flex-end; }
  textarea { flex:1; resize:vertical; min-height:46px; max-height:180px; background:#0f1115;
             color:#e6e6e6; border:1px solid #2c3a55; border-radius:10px; padding:10px 12px;
             font-size:14px; font-family:inherit; line-height:1.5; }
  textarea:focus { outline:none; border-color:#3f5d8f; }
  .status { max-width:980px; margin:6px auto 0; color:#7d879b; font-size:12px; }
  label { color:#9fb0c9; font-size:12.5px; display:flex; gap:6px; align-items:center; cursor:pointer; }
  .hidden { display:none !important; }
  .modal { position:fixed; inset:0; background:rgba(0,0,0,.55); display:flex;
           align-items:center; justify-content:center; z-index:20; }
  .modal-box { width:min(640px,92vw); background:#151a24; border:1px solid #2c3a55;
               border-radius:14px; padding:18px 20px; max-height:88vh; overflow:auto; }
  .modal-box h3 { margin:0 0 12px; color:#5ec8ff; font-size:16px; }
  .modal-box label { display:block; margin:10px 0; color:#9fb0c9; font-size:13px; }
  .modal-box input, .modal-box select { width:100%; margin-top:5px; background:#0f1115;
      color:#e6e6e6; border:1px solid #2c3a55; border-radius:8px; padding:8px 10px; font-size:13px; }
  .modal-box .row { display:flex; gap:8px; margin-top:14px; flex-wrap:wrap; }
  .modal-box .sub { color:#7d879b; font-size:12px; margin-top:8px; white-space:pre-wrap; }
  .hint { color:#5f6b80; font-size:12px; }
</style>
</head>
<body>
<header>
  <b>dsagent</b>
  <span class="meta" id="model">…</span>
  <span class="pill" id="skills"></span>
  <span class="pill" id="session"></span>
  <span class="pill" id="mcpStatus"></span>
  <span class="grow"></span>
  <label><input type="checkbox" id="autoApprove" checked> 自动允许写文件/执行命令</label>
  <button id="modelBtn">⚙ 模型</button>
  <button id="resetBtn">新会话</button>
</header>
<main id="log"></main>
<footer>
  <div class="inputrow">
    <textarea id="input" placeholder="输入任务，Enter 发送，Shift+Enter 换行。例如：看看 demo/研报.pdf 第2页图片里的编号是多少"></textarea>
    <button id="sendBtn">发送</button>
  </div>
  <div class="status" id="status">就绪</div>
</footer>

<div id="modal" class="modal hidden">
  <div class="modal-box">
    <h3>模型设置 · OpenAI 兼容接口（内网 Qwen / vLLM / Ollama）</h3>
    <label>接口地址 URL
      <input type="text" id="mUrl" placeholder="http://10.0.0.20:8000/v1">
    </label>
    <label>Token Key
      <input type="password" id="mKey" placeholder="留空=不修改；内网 vLLM/Ollama 通常填 EMPTY">
    </label>
    <label>模型（先点「获取模型列表」）
      <select id="mModelSel"><option value="">（待获取）</option></select>
    </label>
    <label>或手动输入模型名
      <input type="text" id="mModelText" placeholder="例如 Qwen3-27B">
    </label>
    <label><input type="checkbox" id="mPersist" checked> 写入 .env（下次启动仍生效）</label>
    <div class="sub" id="mStatus">就绪</div>
    <div class="row">
      <button id="mProbe">获取模型列表</button>
      <button id="mApply">测试并应用</button>
      <button id="mClose">关闭</button>
    </div>
  </div>
</div>
<script>
const log = document.getElementById('log');
const input = document.getElementById('input');
const sendBtn = document.getElementById('sendBtn');
const statusEl = document.getElementById('status');
const autoApprove = document.getElementById('autoApprove');
let busy = false;

function el(tag, cls, text) {
  const d = document.createElement(tag);
  if (cls) d.className = cls;
  if (text !== undefined) d.textContent = text;
  return d;
}
function scroll() { log.scrollTop = log.scrollHeight; }

async function loadInfo() {
  try {
    const r = await fetch('/api/info');
    const info = await r.json();
    document.getElementById('model').textContent =
      info.model + (info.offline ? ' · 离线模式' : '') + ' · ' + info.workspace;
    document.getElementById('model').title = info.base_url || '';
    document.getElementById('skills').textContent = '技能 ' + info.skills.length + ' 个';
    document.getElementById('skills').title = info.skills.join(', ');
    document.getElementById('session').textContent = '会话 ' + info.session_id;
    document.getElementById('mcpStatus').textContent = 'MCP ' + (info.mcp.length ? '已连接' : '未启用');
    if (!info.auto_approve) autoApprove.checked = false;
  } catch (e) { /* 忽略 */ }
}

function setBusy(v) {
  busy = v;
  sendBtn.disabled = v;
  input.disabled = v;
  statusEl.textContent = v ? '正在执行…' : '就绪';
}

async function send() {
  const text = input.value.trim();
  if (!text || busy) return;
  input.value = '';
  setBusy(true);

  const turn = el('div', 'turn');
  turn.appendChild(el('div', 'user', text));
  const box = el('div', 'assistant', '');
  turn.appendChild(box);
  let turnState = { answer: '' };
  log.appendChild(turn);
  scroll();

  try {
    const resp = await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text, auto_approve: autoApprove.checked})
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({error: resp.statusText}));
      box.textContent = '请求失败：' + (err.error || resp.status);
      setBusy(false); return;
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buf += decoder.decode(value, {stream: true});
      const parts = buf.split('\\n\\n');
      buf = parts.pop();
      for (const part of parts) {
        const line = part.split('\\n').find(l => l.startsWith('data: '));
        if (!line) continue;
        let ev;
        try { ev = JSON.parse(line.slice(6)); } catch (e) { continue; }
        handleEvent(ev, turn, box, turnState);
        scroll();
      }
    }
  } catch (e) {
    box.textContent = (box.textContent || '') + '\\n[界面异常] ' + e + '（请把浏览器控制台报错发我）';
  }
  setBusy(false);
  loadInfo();
}

function handleEvent(ev, turn, box, state) {
  if (ev.type === 'text') {
    state.answer += ev.text;
    box.textContent = state.answer;
  } else if (ev.type === 'thinking') {
    /* 默认不显示 */
  } else if (ev.type === 'tool_start') {
    const d = el('div', 'tool');
    d.appendChild(el('span', 'name', '⚙ ' + ev.name + ' '));
    d.appendChild(document.createTextNode(ev.args || ''));
    turn.insertBefore(d, box);
  } else if (ev.type === 'tool_result') {
    const d = ev.ok ? el('div', 'tool ok', '  ✓ ' + (ev.preview || ''))
                    : el('div', 'tool err', '  ✗ ' + (ev.preview || ''));
    turn.insertBefore(d, box);
  } else if (ev.type === 'image') {
    let box2 = turn.querySelector('.images');
    if (!box2) { box2 = el('div', 'images'); turn.insertBefore(box2, box); }
    const img = document.createElement('img');
    img.src = ev.data_url; img.title = ev.path || '';
    box2.appendChild(img);
  } else if (ev.type === 'info') {
    turn.insertBefore(el('div', 'note', ev.text), box);
  } else if (ev.type === 'warn') {
    turn.insertBefore(el('div', 'warn', '⚠ ' + ev.text), box);
  } else if (ev.type === 'error') {
    turn.insertBefore(el('div', 'errline', '✗ ' + ev.text), box);
  } else if (ev.type === 'parallel') {
    turn.insertBefore(el('div', 'note', '⚡ 并行执行 ' + ev.count + ' 个只读操作'), box);
  } else if (ev.type === 'subagent_start') {
    turn.insertBefore(el('div', 'note', '┌─ 子 agent d' + ev.depth + '：' + ev.description), box);
  } else if (ev.type === 'subagent_end') {
    turn.insertBefore(el('div', 'note', '└─ 子 agent 完成：' + ev.description), box);
  } else if (ev.type === 'usage') {
    statusEl.textContent = 'tokens: ' + ev.prompt + ' in / ' + ev.completion + ' out';
  } else if (ev.type === 'done') {
    if (!state.answer && ev.answer) { state.answer = ev.answer; box.textContent = state.answer; }
  }
}

sendBtn.addEventListener('click', send);
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
});
document.getElementById('resetBtn').addEventListener('click', async () => {
  if (busy) return;
  await fetch('/api/reset', {method: 'POST'});
  log.innerHTML = '';
  statusEl.textContent = '已开始新会话';
  loadInfo();
});
// ---------------- 模型设置 ----------------
const modal = document.getElementById('modal');
const mStatus = document.getElementById('mStatus');
function openModel() {
  modal.classList.remove('hidden');
  fetch('/api/info').then(r => r.json()).then(info => {
    document.getElementById('mUrl').value = info.base_url || '';
    document.getElementById('mModelText').value = info.model || '';
    document.getElementById('mKey').value = '';
    document.getElementById('mKey').placeholder =
      '留空=不修改（当前 ' + (info.key_masked || '') + '）';
    mStatus.textContent = '当前：' + info.model + ' @ ' + info.base_url;
  }).catch(() => {});
}
async function probeModels() {
  mStatus.textContent = '正在连接模型服务…';
  try {
    const r = await fetch('/api/model/probe', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        url: document.getElementById('mUrl').value,
        key: document.getElementById('mKey').value
      })
    });
    const d = await r.json();
    if (!d.ok) { mStatus.textContent = '✗ ' + d.error; return; }
    const sel = document.getElementById('mModelSel');
    sel.innerHTML = '';
    const models = d.models || [];
    models.forEach(m => { const o = document.createElement('option'); o.value = m; o.textContent = m; sel.appendChild(o); });
    if (!models.length) {
      const o = document.createElement('option'); o.value = ''; o.textContent = '（服务未返回列表，请手动输入）'; sel.appendChild(o);
    } else if (d.current && models.includes(d.current)) {
      sel.value = d.current;
    }
    mStatus.textContent = '✓ 可达（' + (d.intranet ? '内网' : '公网') + '）' +
      (models.length ? '，找到 ' + models.length + ' 个模型' : '');
  } catch (e) { mStatus.textContent = '✗ ' + e; }
}
async function applyModel() {
  const sel = document.getElementById('mModelSel').value;
  const manual = document.getElementById('mModelText').value.trim();
  const model = manual || sel;
  if (!model) { mStatus.textContent = '✗ 请先选择或填写模型名'; return; }
  mStatus.textContent = '测试并应用中…（会真的发一次对话）';
  try {
    const r = await fetch('/api/model/apply', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        url: document.getElementById('mUrl').value,
        key: document.getElementById('mKey').value,
        model: model,
        persist: document.getElementById('mPersist').checked
      })
    });
    const d = await r.json();
    if (!d.ok) { mStatus.textContent = '✗ ' + d.error; return; }
    mStatus.textContent = '✓ 已切换：' + d.model + ' @ ' + d.base_url +
      '\\n测试回复：' + (d.reply || '') + '\\n' + (d.persisted ? '已写入 .env' : '仅本次生效');
    loadInfo();
  } catch (e) { mStatus.textContent = '✗ ' + e; }
}
document.getElementById('modelBtn').addEventListener('click', openModel);
document.getElementById('mClose').addEventListener('click', () => modal.classList.add('hidden'));
document.getElementById('mProbe').addEventListener('click', probeModels);
document.getElementById('mApply').addEventListener('click', applyModel);

loadInfo();
setInterval(loadInfo, 15000);
</script>
</body>
</html>
"""




def _web_env(name: str, default: str = "") -> str:
    """优先环境变量，其次读项目根目录 .env（供 DSAGENT_WEB_* 使用）。"""
    value = (os.getenv(name) or "").strip()
    if value:
        return value
    try:
        env_file = Path.cwd() / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, raw = line.partition("=")
                if key.strip() == name:
                    return raw.strip().strip('"').strip("'")
    except OSError:
        pass
    return default

def main() -> int:
    import uvicorn

    # 先初始化一次，配置有问题时给友好提示，而不是等第一个请求再 500 + traceback
    try:
        get_state()
    except SystemExit as e:
        print("=" * 64)
        print("[x] 网页控制台无法启动：模型还没有配置")
        print("=" * 64)
        print(str(e))
        print()
        print("下一步：先运行一次  start-cli.cmd model")
        print("        按提示填模型 URL 和 token key（内网 vLLM/Ollama 的 key 填 EMPTY）")
        print("        配置完成后重新运行 run-web.cmd")
        print("=" * 64)
        return 1
    except Exception as e:  # 其他初始化问题也要友好，不要甩 traceback
        print("=" * 64)
        print("[x] 网页控制台启动失败")
        print(f"    {type(e).__name__}: {e}")
        print("=" * 64)
        print("请把上面的错误信息发给维护者，或运行 start-cli.cmd check 自检。")
        return 1

    port = int(_web_env("DSAGENT_WEB_PORT", "8765") or 8765)
    host = _web_env("DSAGENT_WEB_HOST", "127.0.0.1") or "127.0.0.1"
    token_on = bool(_web_env("DSAGENT_WEB_TOKEN"))
    print(f"dsagent 网页控制台启动中：http://127.0.0.1:{port}")
    if host not in ("127.0.0.1", "localhost"):
        try:
            import socket

            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(("8.8.8.8", 80))
            lan_ip = sock.getsockname()[0]
            sock.close()
        except OSError:
            lan_ip = "本机局域网IP"
        print(f"局域网访问：http://{lan_ip}:{port}/" + ("（需要访问口令）" if token_on else "（未设口令，任何人可访问！）"))
    print("（Ctrl+C 停止）")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# v2 页面（webui.py，原始字符串避免转义 bug）
INDEX_HTML = WEB_INDEX_HTML
