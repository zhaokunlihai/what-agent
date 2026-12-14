"""v69 对外服务接口：让别的智能体（如千问 PAW）直接调用 dsagent。

三种接法（都给）：
1. **REST 同步**：``POST /api/service/chat`` -> 最终答案（适合"一问一答"型 agent 编排）；
2. **REST 异步**：``POST /api/service/run`` + ``GET /api/service/task/<id>``（长任务不阻塞）；
3. **OpenAI 兼容**：``POST /v1/chat/completions``（+ ``/v1/models``），只要把 base_url 指过来、
   api_key 填 ``DSAGENT_SERVICE_KEY``，任何 OpenAI SDK / 支持 OpenAI 协议的 agent 都能把
   dsagent 当"模型"用。

安全（按用户要求：默认**不需要鉴权**）：
- 服务接口默认开放，外部 agent 直接调用即可；
- 可选加固：设 ``DSAGENT_SERVICE_REQUIRE_KEY=1`` 且配 ``DSAGENT_SERVICE_KEY=xxx`` 后，
  远程调用需带 ``Authorization: Bearer xxx``；
- ``DSAGENT_SERVICE_DISABLED=1`` 可整体关闭；
- 不给外部暴露配置/密钥/文件内容，capabilities 只列工具名与能力。
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

from . import sessions as sess
from .loop import Agent
from .turn_end import end_reason_label
from .ui import UI

SERVICE_VERSION = "v69"
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient", ""}


def service_disabled() -> bool:
    return (os.getenv("DSAGENT_SERVICE_DISABLED") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def service_key() -> str:
    return (os.getenv("DSAGENT_SERVICE_KEY") or "").strip()


def auth_required() -> bool:
    """默认不需要鉴权；显式 REQUIRE_KEY=1 且配置了 key 时才校验。"""
    flag = (os.getenv("DSAGENT_SERVICE_REQUIRE_KEY") or "").strip().lower()
    if flag not in ("1", "true", "yes", "on"):
        return False
    return bool(service_key())


def service_timeout(default: float = 300.0) -> float:
    try:
        value = float(os.getenv("DSAGENT_SERVICE_TIMEOUT") or default)
    except (TypeError, ValueError):
        value = default
    return max(5.0, min(3600.0, value))


def _client_host(request: Any) -> str:
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "")


def auth_ok(request: Any) -> tuple[bool, str]:
    """返回 (是否允许, 失败原因)；默认放行，只有开启 REQUIRE_KEY 才校验。"""
    if service_disabled():
        return False, "服务接口已关闭（DSAGENT_SERVICE_DISABLED=1）"
    if not auth_required():
        return True, ""
    key = service_key()
    header = str(request.headers.get("authorization") or "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not token:
        token = str(request.headers.get("x-dsagent-key") or "").strip()
    if token and token == key:
        return True, ""
    return False, "鉴权失败：请带 Authorization: Bearer <DSAGENT_SERVICE_KEY>"


def capabilities(cfg: Any) -> dict[str, Any]:
    """能力清单：让外部 agent 知道我能干什么、怎么调。"""
    from .tools import TOOL_SCHEMAS

    tool_names: list[str] = []
    for schema in TOOL_SCHEMAS:
        function = schema.get("function") if isinstance(schema, dict) else None
        name = (function or {}).get("name") if isinstance(function, dict) else None
        if name:
            tool_names.append(str(name))
    return {
        "ok": True,
        "service": "dsagent",
        "version": SERVICE_VERSION,
        "model": getattr(cfg, "model", ""),
        "features": [
            "chat", "async_task", "checkpoint_resume", "multi_task",
            "tier0_plugins", "openai_compatible",
        ],
        "tools": tool_names,
        "limits": {
            "max_steps": getattr(cfg, "max_steps", 0),
            "max_tokens": getattr(cfg, "max_tokens", 0),
            "timeout_seconds": service_timeout(),
        },
        "endpoints": {
            "chat": "POST /api/service/chat",
            "run": "POST /api/service/run",
            "task_status": "GET /api/service/task/{id}",
            "openai": "POST /v1/chat/completions",
        },
        "auth": "默认无需鉴权；如需加固：DSAGENT_SERVICE_REQUIRE_KEY=1 + DSAGENT_SERVICE_KEY=xxx",
    }


def run_agent_sync(
    cfg: Any,
    message: str,
    *,
    session_id: str = "",
    auto_approve: bool | None = None,
) -> dict[str, Any]:
    """同步跑一轮，返回答案/会话/stats（供 REST 与 OpenAI 兼容接口共用）。"""
    agent = Agent(cfg, UI(color=False))
    if session_id:
        data = sess.load(session_id)
        if data:
            try:
                agent.load_state(data)
            except Exception:  # noqa: BLE001 - 旧会话加载失败则开新会话
                pass
    previous = getattr(cfg, "auto_approve", True)
    if auto_approve is not None:
        cfg.auto_approve = bool(auto_approve)
    started = time.monotonic()
    try:
        answer = agent.run_turn(str(message or "").strip())
    finally:
        cfg.auto_approve = previous
    stats = dict(agent.last_turn_stats or {})
    stats["end_label"] = stats.get("end_label") or end_reason_label(
        stats.get("end_reason") or ""
    )
    return {
        "answer": str(answer or ""),
        "session_id": agent.session_id,
        "stats": stats,
        "elapsed": round(time.monotonic() - started, 2),
    }


def openai_models(cfg: Any) -> dict[str, Any]:
    return {
        "object": "list",
        "data": [{
            "id": getattr(cfg, "model", "dsagent"),
            "object": "model",
            "created": 0,
            "owned_by": "dsagent",
        }],
    }


def openai_completion(answer: str, model: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex[:16],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": str(answer or "")},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def openai_stream_chunks(answer: str, model: str, chunk_size: int = 40):
    """把最终答案切成 OpenAI SSE 流（先算完再分块发，兼容流式客户端）。"""
    completion_id = "chatcmpl-" + uuid.uuid4().hex[:16]
    created = int(time.time())

    def chunk(delta: dict[str, Any], finish: str | None = None) -> bytes:
        payload = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        import json as _json

        return b"data: " + _json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n\n"

    text = str(answer or "")
    yield chunk({"role": "assistant", "content": ""})
    for start in range(0, len(text), max(1, chunk_size)):
        yield chunk({"content": text[start:start + chunk_size]})
    yield chunk({}, finish="stop")
    yield b"data: [DONE]\n\n"


def message_of(body: dict[str, Any]) -> str:
    """从 REST/OpenAI 请求体里取最后一条用户消息文本。"""
    if not isinstance(body, dict):
        return ""
    for key in ("message", "query", "input", "prompt"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    messages = body.get("messages")
    if isinstance(messages, list):
        for item in reversed(messages):
            if not isinstance(item, dict) or item.get("role") != "user":
                continue
            content = item.get("content")
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                text = " ".join(
                    str(part.get("text", "")) for part in content if isinstance(part, dict)
                ).strip()
                if text:
                    return text
    return ""
