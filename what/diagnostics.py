"""v68 工具失败诊断包（借鉴 desktop-cc-gui 的 issue #749 教训）。

背景：参考项目里用户报障最痛的一条是"失败了但没有任何 stdout/stderr 诊断"，
只能贴一句"报错了"。dsagent 的失败回灌目前也只有工具自己那句话。

本模块在**工具执行失败**时生成一份结构化诊断（同时进会话日志事件 + 追加到回灌文本）：
工具/参数、耗时、退出码（run_shell）、stderr 尾部、运行环境（Python/平台/工作区）、
以及按错误特征给出的"下一步建议"。失败回灌文本里带「诊断（可直接复制反馈）」，
用户把这段贴出来就能定位，模型也能据此改做法。

环境变量：``DSAGENT_NO_FAIL_DIAGNOSTICS=1`` 关闭（默认开）。
"""

from __future__ import annotations

import os
import platform
import re
import sys
import time
from typing import Any

_EXIT_CODE_RE = re.compile(r"exit code:\s*(-?\d+)")
_STDERR_RE = re.compile(r"\[stderr\]\n(.*)", re.DOTALL)

#: 失败特征 → (分类, 建议)
_FAILURE_HINTS: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("找不到文件", "filenotfounderror", "no such file", "does not exist",
         "cannot find path", "路径不存在"),
        "file_not_found",
        "路径不对：先用 find_files/list_files 定位真实路径，或按错误里给的候选路径重试。",
    ),
    (
        ("超过", "timed out", "timeout", "time out"),
        "timeout",
        "命令/任务超时：缩小命令范围（别全盘递归）、调大 timeout，或拆成几步。",
    ),
    (
        ("拒绝访问", "access is denied", "permission denied", "permissionerror",
         "errno 13", "权限"),
        "permission",
        "权限不足：确认文件是否被占用/只读，或换有权限的目录；不要反复重试同一条。",
    ),
    (
        ("不是内部或外部命令", "commandnotfound", "not recognized", "找不到命令",
         "no such command"),
        "command_not_found",
        "命令不存在：确认工具/命令名（Windows 是 PowerShell），或改用内置工具完成。",
    ),
    (
        ("jsondecodeerror", "expecting value", "invalid json", "参数不合法",
         "expecing property name"),
        "bad_arguments",
        "参数格式不对：按工具 schema 重发；长内容分块写，别拼坏 JSON。",
    ),
    (
        ("encoding", "codec", "unicode", "gbk", "乱码"),
        "encoding",
        "编码问题：文本按 UTF-8 读写；命令行输出在 Windows 需要 chcp 65001。",
    ),
    (
        ("connection", "econn", "network", "ssl", "连接", "断流"),
        "network",
        "网络/连接问题：检查模型或目标服务是否可达，稍后重试；内网先换 longpoll 通道。",
    ),
]


def _short(text: Any, limit: int = 300) -> str:
    one = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
    return one if len(one) <= limit else one[:limit] + "…"


def extract_exit_code(result: Any) -> int | None:
    """从 run_shell 输出里提取退出码（没有则 None）。"""
    match = _EXIT_CODE_RE.search(str(result or ""))
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def extract_stderr_tail(result: Any, lines: int = 15, limit: int = 1200) -> str:
    """从 run_shell 输出里提取 [stderr] 段尾部。"""
    text = str(result or "")
    match = _STDERR_RE.search(text)
    if not match:
        return ""
    rows = [row.rstrip() for row in match.group(1).splitlines() if row.strip()]
    tail = "\n".join(rows[-max(1, int(lines)):])
    return tail[:limit]


def classify_failure(result: Any, error: Any = None) -> tuple[str, str]:
    """按错误特征分类，返回 (分类, 建议)。"""
    haystack = (str(error or "") + "\n" + str(result or "")).lower()
    for needles, kind, hint in _FAILURE_HINTS:
        if any(needle in haystack for needle in needles):
            return kind, hint
    return "unknown", "先看错误原文；换参数/换工具，或把这段诊断贴给维护者。"


def env_snapshot(workspace: Any = None) -> dict[str, str]:
    """运行环境摘要（不包含任何密钥）。"""
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cwd": os.getcwd(),
        "workspace": str(workspace or ""),
        "transport": (os.getenv("DSAGENT_TRANSPORT") or "auto").strip() or "auto",
        "model": (os.getenv("DEEPSEEK_MODEL") or "").strip(),
    }


def build_diagnostic(
    *,
    tool: str,
    arguments: Any,
    ok: bool,
    result: Any = "",
    error: Any = None,
    elapsed: float | None = None,
    workspace: Any = None,
) -> dict[str, Any]:
    """构造一份工具失败诊断（可直接 JSON 落盘 / 转成可读文本）。"""
    kind, hint = classify_failure(result, error)
    diag: dict[str, Any] = {
        "ts": round(time.time(), 3),
        "tool": str(tool),
        "ok": bool(ok),
        "kind": kind,
        "hint": hint,
        "arguments": _short(arguments, 400),
        "elapsed": round(float(elapsed), 3) if elapsed is not None else None,
        "exit_code": extract_exit_code(result),
        "stderr_tail": extract_stderr_tail(result),
        "result_head": _short(result, 300),
        "env": env_snapshot(workspace),
    }
    return diag


def format_diagnostic(diag: dict[str, Any], limit: int = 1000) -> str:
    """把诊断转成可读文本（追加到失败回灌里，用户可直接复制反馈）。"""
    lines = ["", "--- 诊断（可直接复制反馈）---"]
    lines.append(f"工具：{diag.get('tool')}")
    if diag.get("arguments"):
        lines.append(f"参数：{diag['arguments']}")
    if diag.get("elapsed") is not None:
        lines.append(f"耗时：{diag['elapsed']}s")
    if diag.get("exit_code") is not None:
        lines.append(f"退出码：{diag['exit_code']}")
    if diag.get("kind"):
        lines.append(f"分类：{diag.get('kind')}")
    if diag.get("stderr_tail"):
        lines.append("stderr 尾部：")
        lines.append(str(diag["stderr_tail"])[-900:])
    env = diag.get("env") or {}
    if env:
        lines.append(
            "环境：Python {0} / {1} / workspace={2} / transport={3}".format(
                env.get("python", "?"), env.get("platform", "?"),
                env.get("workspace", ""), env.get("transport", "?"),
            )
        )
    if diag.get("hint"):
        lines.append(f"建议：{diag.get('hint')}")
    text = "\n".join(lines)
    return text[:limit]


def diagnostics_enabled() -> bool:
    return (os.getenv("DSAGENT_NO_FAIL_DIAGNOSTICS") or "").strip().lower() not in (
        "1", "true", "yes", "on",
    )
