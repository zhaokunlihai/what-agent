"""v68 统一回合终态（借鉴 desktop-cc-gui 的"统一事件信封 + 终态可判定"）。

v67 的结束原因只写在 ``Agent._end_reason`` 与 ``turn_stats`` 里，前端/排障要自己猜：
"为什么这轮停了？是完成、步数用尽、还是被系统中止？"。

这里把"回合为什么结束"收敛成一套稳定的 reason → 中文标签映射，并在每轮结束时
单独记一条 ``turn_end`` 事件（附带步骤/工具次数/耗时/自动接力次数），
Web 控制台 ``/api/tab/status`` 也会暴露最近一轮的结果。形态参考参考项目的
``{reason, label, stats, ts}`` 事件信封，后续加字段不破坏旧消费方。
"""

from __future__ import annotations

import time
from typing import Any

#: end_reason → 用户/日志可读标签
END_REASON_LABELS: dict[str, str] = {
    "completed": "正常完成",
    "max_steps": "达到最大步数",
    "unfinished": "任务可能未完成",
    "todo_pending": "任务清单还有未完成项",
    "stream_error": "模型输出中断（网络/流式）",
    "cancelled": "用户中断",
    "awaiting_user": "等待用户回答（决策卡）",
    "length_truncated": "输出被长度上限截断",
    "repeated_tool_failure": "同一条调用反复失败，已熔断",
    "repeated_duplicate_call": "同一调用结果重复，已熔断",
    "repeated_same_call": "同一调用在工作区无变化时反复执行，已熔断",
    "too_many_traversal_calls": "目录/检索绕圈，已熔断",
    "stalled_no_progress": "连续多步没有新信息，已收口",
    "tool_budget_exhausted": "单轮工具调用预算用完",
    "turn_timeout": "单轮运行超时",
}

#: 这些终态说明"任务被系统主动收口"，前端可以提示用户下一步怎么继续
ABNORMAL_REASONS = frozenset({
    "max_steps",
    "unfinished",
    "stream_error",
    "length_truncated",
    "repeated_tool_failure",
    "repeated_duplicate_call",
    "repeated_same_call",
    "too_many_traversal_calls",
    "stalled_no_progress",
    "tool_budget_exhausted",
    "turn_timeout",
})


def normalize_reason(reason: Any) -> str:
    text = str(reason or "").strip()
    return text or "completed"


def end_reason_label(reason: Any) -> str:
    key = normalize_reason(reason)
    return END_REASON_LABELS.get(key, key)


def is_abnormal(reason: Any) -> bool:
    return normalize_reason(reason) in ABNORMAL_REASONS


def continue_hint(reason: Any) -> str:
    """给出"下一轮怎么继续"的简短建议（对齐 nengyong-bot 的可读收口）。"""
    key = normalize_reason(reason)
    hints = {
        "max_steps": "再发一句「继续」即可接着做；或把任务拆小、调大 DSAGENT_MAX_STEPS。",
        "unfinished": "再发一句「继续」，或告诉我先做哪一步。",
        "repeated_tool_failure": "告诉我正确的路径/参数，或换个工具思路。",
        "repeated_duplicate_call": "告诉我下一步方向即可，不必重复查同一份数据。",
        "repeated_same_call": "需要新信息就换个文件/工具；也可以直接问我。",
        "too_many_traversal_calls": "告诉我具体目录/文件，我用概览+批量读一次读完。",
        "stalled_no_progress": "补充具体目标或方向，我再继续。",
        "tool_budget_exhausted": "把目标拆小，或告诉我优先做哪一步。",
        "turn_timeout": "把任务拆小，或告诉我优先做哪一步。",
        "stream_error": "网络/模型通道中断，重发一句即可自动续写。",
        "length_truncated": "长内容分块写；或让我先给结论。",
    }
    return hints.get(key, "")


def turn_end_event(stats: dict[str, Any], *, ts: float | None = None) -> dict[str, Any]:
    """构造统一的 turn_end 事件（可直接交给 Agent._log 落盘）。"""
    reason = normalize_reason(stats.get("end_reason"))
    event: dict[str, Any] = {
        "type": "turn_end",
        "reason": reason,
        "label": end_reason_label(reason),
        "abnormal": is_abnormal(reason),
        "ts": time.time() if ts is None else ts,
        "stats": {
            "steps": stats.get("steps"),
            "tool_calls": stats.get("tool_calls"),
            "elapsed": stats.get("elapsed"),
            "auto_continue": stats.get("auto_continue"),
            "auto_advance": stats.get("auto_advance"),
            "context_pct": stats.get("context_pct"),
            "prompt_tokens": stats.get("prompt_tokens"),
        },
    }
    hint = continue_hint(reason)
    if hint:
        event["hint"] = hint
    return event
