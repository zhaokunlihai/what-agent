"""v69 任务断点续跑（checkpoint/resume）。

和「自动接力」的区别：
- 自动接力（loop.py 里的 ``DSAGENT_AUTO_CONTINUE/AUTO_ADVANCE``）是**进程内**续跑：
  网络中断/步数用完/模型偷懒时自动接着干，进程一退出就没了；
- 本模块是**持久化存档**：每轮结束把目标、待办、结束原因、已完成步数、结论摘要
  写到 ``output/checkpoints/<session>.json``；Web 服务重启/进程被杀/隔天再打开时，
  可以点「继续」从断点恢复，不用重新描述任务。

设计原则：
- 只存"恢复所需的最小状态"，不重放工具调用（避免弱模型把已完成步骤再做一遍）；
- 完成的一轮自动删除该会话旧存档，避免列表越积越多；
- 存档写失败绝不影响主流程（loop 里 try/except 包住）。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

CHECKPOINT_DIRNAME = Path("output") / "checkpoints"
MAX_CHECKPOINTS = 50
ANSWER_EXCERPT_CHARS = 1500
GOAL_EXCERPT_CHARS = 500

#: 这些结束原因代表"任务没完成"，需要落盘存档（awaiting_user 除外：它在等用户回答）
UNFINISHED_REASONS = frozenset({
    "max_steps", "unfinished", "turn_timeout", "tool_budget_exhausted",
    "stalled_no_progress", "todo_pending",
    "length_truncated", "stream_error", "cancelled", "error", "timeout",
})

_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


def checkpoint_dir(workspace: Path | str) -> Path:
    return Path(workspace) / CHECKPOINT_DIRNAME


def _safe_id(value: str) -> str:
    text = str(value or "").strip()
    if not _SAFE_ID.match(text):
        raise ValueError(f"非法断点 id：{value!r}")
    return text


def _checkpoint_path(workspace: Path | str, checkpoint_id: str) -> Path:
    return checkpoint_dir(workspace) / f"{_safe_id(checkpoint_id)}.json"


def _todos_of(agent: Any) -> list[dict[str, str]]:
    context = getattr(agent, "ctx", None)
    todos = getattr(context, "todos", None) or getattr(agent, "todos", None) or []
    return [dict(item) for item in todos if isinstance(item, dict)]


def save_turn(agent: Any, answer: str = "") -> dict[str, Any] | None:
    """回合结束落盘断点；完成的任务会删掉旧存档并返回 None。"""
    stats = getattr(agent, "last_turn_stats", None) or {}
    end_reason = str(stats.get("end_reason") or getattr(agent, "_end_reason", "") or "")
    todos = _todos_of(agent)
    pending = [item for item in todos if item.get("status") != "completed"]
    unfinished = end_reason in UNFINISHED_REASONS and end_reason != "awaiting_user"
    workspace = getattr(getattr(agent, "cfg", None), "workspace", None)
    session_id = str(getattr(agent, "session_id", "") or "")
    if not workspace or not session_id:
        return None
    try:
        if not unfinished and not pending:
            delete_checkpoint(workspace, session_id)
            return None

        goal = str(getattr(agent, "_turn_user_text", "") or "").strip()
        if not goal:
            for message in reversed(getattr(agent, "messages", []) or []):
                if message.get("role") == "user":
                    content = message.get("content")
                    if isinstance(content, str):
                        goal = content
                        break
                    if isinstance(content, list):
                        goal = " ".join(
                            str(part.get("text", "")) for part in content
                            if isinstance(part, dict)
                        )
                        break
        goal = re.sub(r"\s+", " ", goal)[:GOAL_EXCERPT_CHARS].strip()
        record = {
            "id": session_id,
            "session_id": session_id,
            "title": goal[:60] or "未命名任务",
            "goal": goal,
            "end_reason": end_reason or ("todo_pending" if pending else "unfinished"),
            "end_label": stats.get("end_label") or end_reason or "未完成",
            "steps": int(stats.get("steps") or 0),
            "tool_calls": int(stats.get("tool_calls") or 0),
            "elapsed": stats.get("elapsed") or 0,
            "todos": todos,
            "pending_todos": [item.get("task", "") for item in pending],
            "answer_excerpt": str(answer or "")[:ANSWER_EXCERPT_CHARS],
            "messages_count": len(getattr(agent, "messages", []) or []),
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "updated_ts": time.time(),
            "resume_count": 0,
        }
        existing = load_checkpoint(workspace, session_id)
        if existing:
            record["resume_count"] = int(existing.get("resume_count") or 0)
        path = _checkpoint_path(workspace, session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        _trim(workspace)
        return record
    except Exception:  # noqa: BLE001 - 存档失败不影响主流程
        return None


def _trim(workspace: Path) -> None:
    try:
        items = list_checkpoints(workspace, limit=MAX_CHECKPOINTS + 10)
        for item in items[MAX_CHECKPOINTS:]:
            delete_checkpoint(workspace, item["id"])
    except Exception:  # noqa: BLE001
        pass


def load_checkpoint(workspace: Path | str, checkpoint_id: str) -> dict[str, Any] | None:
    try:
        path = _checkpoint_path(workspace, checkpoint_id)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def list_checkpoints(workspace: Path | str, limit: int = 30) -> list[dict[str, Any]]:
    folder = checkpoint_dir(workspace)
    if not folder.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in folder.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("id"):
            data.setdefault("updated_ts", 0.0)
            items.append(data)
    items.sort(key=lambda item: float(item.get("updated_ts") or 0.0), reverse=True)
    return items[: max(1, int(limit))]


def delete_checkpoint(workspace: Path | str, checkpoint_id: str) -> bool:
    try:
        path = _checkpoint_path(workspace, checkpoint_id)
    except ValueError:
        return False
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def resume_note(checkpoint: dict[str, Any]) -> str:
    """生成注入模型的「[断点续跑]」恢复摘要（不重放工具，只给状态与结论）。"""
    goal = str(checkpoint.get("goal") or "").strip() or "（未记录目标）"
    pending = [str(item) for item in (checkpoint.get("pending_todos") or []) if str(item).strip()]
    excerpt = str(checkpoint.get("answer_excerpt") or "").strip()
    steps = checkpoint.get("steps") or 0
    lines = [
        "[断点续跑] 上次任务没有完成，现在从中断处继续，不要从头重做。",
        f"任务目标：{goal}",
        f"上次结束：{checkpoint.get('end_label') or checkpoint.get('end_reason') or '未完成'}"
        f"（已完成 {steps} 步）",
    ]
    if pending:
        lines.append("未完成事项：")
        lines.extend(f"{index}. {item}" for index, item in enumerate(pending[:8], 1))
    if excerpt:
        lines.append("上次已得到的关键结论/进度（可复用，不要重复验证）：")
        lines.append(excerpt[:800])
    lines.append(
        "请直接继续执行未完成部分；已完成/已确认的内容不要重复；"
        "完成后给出明确结论和证据（做了什么、结果在哪）。"
    )
    return "\n".join(lines)
