"""v68 模型目录 + 用量统计基础（借鉴 nengyong-bot `modelCatalog.ts` / usage 表）。

用途：
- 给 Web 控制台展示"当前可用模型 / 上下文窗口 / 价格 / 来源"，避免用户猜；
- 用量只统计 token（不折算成钱），口径以服务端返回为准；
- 内网默认**不联网探测**（``DSAGENT_MODEL_CATALOG_PROBE=1`` 才请求 ``/models``）。

已知模型表按"前缀匹配"给保守值；未知模型返回 ``pricing=unknown``、窗口来自配置或留空，
并明确标注来源（内置表 / /models 探测 / 配置），对齐参考项目"口径不可换算就不显示"的诚实做法。
"""

from __future__ import annotations

import os
from typing import Any

#: 已知模型前缀 → (上下文窗口, 价格说明)
KNOWN_MODELS: list[tuple[str, int, str]] = [
    ("deepseek-chat", 65536, "按 DeepSeek 官方价"),
    ("deepseek-reasoner", 65536, "按 DeepSeek 官方价（推理模型）"),
    ("deepseek-flash", 1048576, "按服务端模型卡"),
    ("deepseek-v4", 1048576, "按服务端模型卡"),
    ("qwen3", 131072, "按内网模型卡"),
    ("qwen2.5", 131072, "按内网模型卡"),
    ("qwq", 131072, "按内网模型卡"),
    ("claude", 200000, "按 Anthropic 官方价"),
    ("gpt-4", 128000, "按 OpenAI 官方价"),
    ("gpt-5", 400000, "按 OpenAI 官方价"),
    ("gemini", 1048576, "按 Google 官方价"),
    ("glm", 131072, "按智谱官方价"),
    ("kimi", 262144, "按 Moonshot 官方价"),
]


def _match_known(model_id: str) -> tuple[int, str, str] | None:
    name = (model_id or "").strip().lower()
    for prefix, window, pricing in KNOWN_MODELS:
        if name.startswith(prefix) or prefix in name:
            return window, pricing, "builtin"
    return None


def probe_remote_models(base_url: str, api_key: str, timeout: float = 6.0) -> list[str]:
    """请求 OpenAI 兼容的 ``GET /models``（只在 DSAGENT_MODEL_CATALOG_PROBE=1 时用）。"""
    if (os.getenv("DSAGENT_MODEL_CATALOG_PROBE") or "").strip().lower() not in (
        "1", "true", "yes", "on",
    ):
        return []
    try:
        import httpx

        url = (base_url or "").rstrip("/") + "/models"
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers={"Authorization": f"Bearer {api_key or 'EMPTY'}"})
            resp.raise_for_status()
            data = resp.json()
    except Exception:  # noqa: BLE001 - 探测失败不影响主流程
        return []
    items: list[str] = []
    for item in (data.get("data") if isinstance(data, dict) else data) or []:
        model_id = item.get("id") if isinstance(item, dict) else str(item)
        if model_id:
            items.append(str(model_id))
    return items


def build_catalog(
    current_model: str,
    *,
    base_url: str = "",
    api_key: str = "",
    extra_models: list[str] | None = None,
) -> dict[str, Any]:
    """构造给前端用的模型目录（去重、标注当前模型、给出窗口/价格/来源）。"""
    candidates: list[str] = []
    if current_model:
        candidates.append(current_model)
    for model_id in extra_models or []:
        if model_id and model_id not in candidates:
            candidates.append(model_id)
    for model_id in probe_remote_models(base_url, api_key):
        if model_id not in candidates:
            candidates.append(model_id)

    models: list[dict[str, Any]] = []
    for model_id in candidates:
        known = _match_known(model_id)
        if known:
            window, pricing, source = known
        else:
            window, pricing, source = 0, "unknown", "配置"
        models.append({
            "id": model_id,
            "current": model_id == current_model,
            "context_window": window,
            "pricing": pricing,
            "source": source,
        })
    return {
        "ok": True,
        "current": current_model,
        "count": len(models),
        "models": models,
        "probe_enabled": (os.getenv("DSAGENT_MODEL_CATALOG_PROBE") or "").strip().lower()
        in ("1", "true", "yes", "on"),
    }


def usage_snapshot(agent: Any) -> dict[str, Any]:
    """从 Agent 汇总用量（只给 token/轮数/上下文，不折算金额）。"""
    stats = getattr(agent, "last_turn_stats", None) or {}
    return {
        "ok": True,
        "turns": int(getattr(agent, "turns", 0) or 0),
        "prompt_tokens": int(getattr(agent, "total_prompt", 0) or 0),
        "completion_tokens": int(getattr(agent, "total_completion", 0) or 0),
        "context_pct": round(float(stats.get("context_pct") or 0.0), 2),
        "context_window": int(stats.get("context_window") or 0 or 0),
        "last_turn": {
            "steps": stats.get("steps"),
            "tool_calls": stats.get("tool_calls"),
            "elapsed": stats.get("elapsed"),
            "end_reason": stats.get("end_reason"),
            "end_label": stats.get("end_label"),
            "end_abnormal": stats.get("end_abnormal"),
            "hint": _hint_for(stats.get("end_reason")),
            "context_pct": stats.get("context_pct"),
        },
    }


def _hint_for(reason: Any) -> str:
    try:
        from .turn_end import continue_hint

        return continue_hint(reason)
    except Exception:  # noqa: BLE001
        return ""
