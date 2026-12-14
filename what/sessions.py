"""会话持久化与恢复。

默认（文件后端）每个会话在 .sessions/ 下有三个文件：
  session-<id>.json       完整状态（messages + 用量 + 元信息），用于 --resume
  session-<id>.meta.json  轻量元信息，用于 /sessions 列表
  session-<id>.jsonl      人类可读的流水日志（原有行为）

v67.10 实验性 PostgreSQL 后端（默认关闭）：
  set DSAGENT_STORAGE=pg
  set DSAGENT_PG_DSN=postgresql://user:pass@127.0.0.1:5432/dsagent
  → 同样的 API 改为读写 PG（what/storage_pg.py），语义与文件后端保持一致。
"""

from __future__ import annotations

import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

SESSIONS_DIR = Path(__file__).resolve().parent.parent / ".sessions"
STATE_VERSION = 1
LATEST_ALIASES = {"latest", "last", ""}


def set_sessions_dir(path: Path) -> None:
    """测试用：改会话目录。"""
    global SESSIONS_DIR
    SESSIONS_DIR = Path(path)


def ensure_dir() -> Path:
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    return SESSIONS_DIR


def new_session_id() -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def summary_path(session_id: str) -> Path:
    return ensure_dir() / f"session-{session_id}.summary.md"


def state_path(session_id: str) -> Path:
    return ensure_dir() / f"session-{session_id}.json"


def meta_path(session_id: str) -> Path:
    return ensure_dir() / f"session-{session_id}.meta.json"


def transcript_path(session_id: str) -> Path:
    return ensure_dir() / f"session-{session_id}.jsonl"


# ---------------------------------------------------------------- 后端选择
def storage_mode() -> str:
    return (os.getenv("DSAGENT_STORAGE") or "file").strip().lower() or "file"


def _pg_enabled() -> bool:
    if storage_mode() != "pg":
        return False
    try:
        from . import storage_pg

        return storage_pg.storage_enabled()
    except Exception:  # noqa: BLE001
        return False


def _pg():
    from . import storage_pg

    return storage_pg.get_backend()


# ---------------------------------------------------------------- 流水
def append_transcript(session_id: str, item: dict[str, Any]) -> None:
    """追加一条会话流水（file: jsonl；pg: transcript 表）。"""
    if _pg_enabled():
        _pg().append_event(session_id, item)
        return
    try:
        with transcript_path(session_id).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


def _transcript_items(session_id: str) -> list[dict[str, Any]]:
    """读回某个会话的全部流水事件（两种后端统一返回 list[dict]）。"""
    if _pg_enabled():
        return _pg().transcript_items(session_id)
    path = transcript_path(session_id)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    items: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            items.append(obj)
    return items


# ---------------------------------------------------------------- 读写
def save(state: dict[str, Any]) -> None:
    session_id = state["id"]
    payload = dict(state)
    payload["version"] = STATE_VERSION
    payload["updated_at"] = datetime.now().isoformat(timespec="milliseconds")

    if _pg_enabled():
        _pg().save(payload)
        return

    target = state_path(session_id)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(target)

    meta = {key: payload.get(key) for key in
            ("id", "created_at", "updated_at", "model", "workspace", "turns", "title")}
    meta["totals"] = payload.get("totals")
    mtarget = meta_path(session_id)
    mtmp = mtarget.with_suffix(".json.tmp")
    mtmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    mtmp.replace(mtarget)


def search_transcript(session_id: str, keyword: str, limit: int = 8,
                      context_chars: int = 80) -> list[dict[str, Any]]:
    """在历史流水里按关键词检索（供模型按需翻更早的细节）。"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    kwl = kw.lower()
    out: list[dict[str, Any]] = []
    turn = 0
    for obj in _transcript_items(session_id):
        role = obj.get("role")
        kind = obj.get("type")
        if role == "user":
            turn += 1
        text = ""
        if role in ("user", "assistant", "tool") and isinstance(obj.get("content"), str):
            text = obj["content"]
        elif kind == "tool_call":
            text = f"{obj.get('name')} {obj.get('arguments')}"
        if kwl not in text.lower():
            continue
        index = text.lower().find(kwl)
        start = max(0, index - context_chars)
        end = min(len(text), index + len(kw) + context_chars)
        snippet = ("…" if start > 0 else "") + text[start:end].replace("\n", " ") + ("…" if end < len(text) else "")
        out.append({"turn": turn, "role": role or kind or "?", "snippet": snippet})
        if len(out) >= max(1, int(limit)):
            break
    return out


def _items_to_messages(items: list[dict[str, Any]], max_messages: int = 2000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for obj in items:
        role = obj.get("role")
        kind = obj.get("type")
        if role == "user":
            text = obj.get("content")
            if isinstance(text, str) and text.strip() and not text.startswith(("[自动接力]", "[系统提醒]")):
                out.append({"role": "user", "text": text[:4000], "images": 0})
        elif role == "assistant":
            text = obj.get("content")
            if isinstance(text, str) and text.strip():
                out.append({"role": "assistant", "text": text[:8000], "tools": []})
        elif kind == "tool_call":
            out.append({"role": "tool_call", "name": str(obj.get("name") or ""),
                        "args": str(obj.get("arguments") or "")[:300]})
        elif role == "tool":
            content = obj.get("content")
            text = content if isinstance(content, str) else str(content)
            ok = obj.get("ok")
            ok = bool(ok) if ok is not None else not text.startswith("错误：")
            out.append({"role": "tool", "ok": ok, "preview": text[:500]})
    return out[-max_messages:]


def load_transcript_messages(session_id: str, max_messages: int = 2000) -> list[dict[str, Any]]:
    """从流水重建完整历史（json 状态可能因压缩而不全）。"""
    return _items_to_messages(_transcript_items(session_id), max_messages)


def load(session_id: str | None = None) -> dict[str, Any] | None:
    if not session_id or session_id in LATEST_ALIASES:
        session_id = latest_id()
        if not session_id:
            return None
    if _pg_enabled():
        data = _pg().load(session_id)
        return data if isinstance(data, dict) and data.get("id") else None
    p = state_path(session_id)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    return data


def set_archived(session_id: str, archived: bool) -> bool:
    """标记会话归档（列表默认不显示）。"""
    if _pg_enabled():
        return _pg().set_archived(session_id, archived)
    meta_file = meta_path(session_id)
    if not meta_file.is_file():
        return False
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    meta["archived"] = bool(archived)
    meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def rename_session(session_id: str, title: str) -> bool:
    """改会话标题（写入 meta；状态文件里有 title 也同步）。"""
    if _pg_enabled():
        return _pg().rename(session_id, title)
    meta_file = meta_path(session_id)
    if not meta_file.is_file():
        return False
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    meta["title"] = str(title or "").strip()[:80] or meta.get("title", "")
    meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    state_file = state_path(session_id)
    if state_file.is_file():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            state["title"] = meta["title"]
            state_file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass
    return True


def delete_session(session_id: str) -> bool:
    """删除一个会话的所有数据。"""
    if _pg_enabled():
        return _pg().delete(session_id)
    removed = False
    for path in (state_path(session_id), meta_path(session_id), transcript_path(session_id)):
        try:
            if path.is_file():
                path.unlink()
                removed = True
        except OSError:
            continue
    return removed


def set_pinned(session_id: str, pinned: bool) -> bool:
    if _pg_enabled():
        return _pg().set_pinned(session_id, pinned)
    meta_file = meta_path(session_id)
    if not meta_file.is_file():
        return False
    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    meta["pinned"] = bool(pinned)
    meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def search_sessions(
    keyword: str,
    limit: int = 10,
    max_sessions: int = 500,
) -> list[dict[str, Any]]:
    """在所有会话里搜关键词（标题 + 流水；老会话回退到 state json）。"""
    word = str(keyword or "").strip()
    if not word:
        return []
    lowered = word.lower()

    if _pg_enabled():
        backend = _pg()
        metas = backend.list_metas(max(1, int(max_sessions)), include_archived=True)
        results: list[dict[str, Any]] = []
        for meta in metas:
            session_id = str(meta.get("id") or "").strip()
            if not session_id:
                continue
            title = str(meta.get("title") or "")
            count = 0
            snippet = ""
            text = backend.transcript_text(session_id)
            if text:
                low = text.lower()
                count = low.count(lowered)
                if count:
                    index = low.find(lowered)
                    snippet = text[max(0, index - 60): index + 100].replace("\n", " ").strip()
            if not count:
                text = backend.session_text(session_id)
                low = text.lower()
                count = low.count(lowered)
                if count:
                    index = low.find(lowered)
                    snippet = text[max(0, index - 60): index + 100].replace("\n", " ").strip()
            title_hit = lowered in title.lower()
            if not count and not title_hit:
                continue
            results.append({
                "id": session_id,
                "title": title or session_id,
                "path": f"pg://{session_id}",
                "count": count,
                "title_hit": title_hit,
                "snippet": snippet or title,
                "updated_at": str(meta.get("updated_at") or "")[:16].replace("T", " "),
            })
            if len(results) >= max(1, int(limit)):
                break
        return results

    try:
        metas = list_metas(max(1, int(max_sessions)))
    except OSError:
        metas = []
    meta_by_id: dict[str, dict[str, Any]] = {}
    ordered: list[str] = []
    for meta in metas:
        sid = str(meta.get("id") or "").strip()
        if sid and sid not in meta_by_id:
            meta_by_id[sid] = meta
            ordered.append(sid)
    # 兼容只有 .jsonl、没有 meta 的老会话（测试/历史数据）
    try:
        jsonl_files = sorted(
            SESSIONS_DIR.glob("session-*.jsonl"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )[: max(1, int(max_sessions))]
    except OSError:
        jsonl_files = []
    for path in jsonl_files:
        sid = path.stem.replace("session-", "")
        if sid and sid not in meta_by_id:
            meta_by_id[sid] = {"id": sid}
            ordered.append(sid)
    results: list[dict[str, Any]] = []
    for session_id in ordered[: max(1, int(max_sessions))]:
        meta = meta_by_id.get(session_id, {})
        title = str(meta.get("title") or "")
        count = 0
        snippet = ""
        path = transcript_path(session_id)
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if text:
                low = text.lower()
                count = low.count(lowered)
                if count:
                    index = low.find(lowered)
                    snippet = text[max(0, index - 60): index + 100].replace("\n", " ").strip()
        if not count:
            state = load(session_id) or {}
            messages = state.get("messages") or []
            text = " ".join(
                str(m.get("content") or "") for m in messages
                if isinstance(m, dict) and isinstance(m.get("content"), str)
            )
            low = text.lower()
            count = low.count(lowered)
            if count:
                index = low.find(lowered)
                snippet = text[max(0, index - 60): index + 100].replace("\n", " ").strip()
        title_hit = lowered in title.lower()
        if not count and not title_hit:
            continue
        results.append({
            "id": session_id,
            "title": title or session_id,
            "path": str(path),
            "count": count,
            "title_hit": title_hit,
            "snippet": snippet or title,
            "updated_at": str(meta.get("updated_at") or "")[:16].replace("T", " "),
        })
        if len(results) >= max(1, int(limit)):
            break
    return results


def list_metas(limit: int = 15, include_archived: bool = False) -> list[dict[str, Any]]:
    if _pg_enabled():
        return _pg().list_metas(limit, include_archived)
    ensure_dir()
    metas: list[dict[str, Any]] = []
    for p in SESSIONS_DIR.glob("session-*.meta.json"):
        try:
            meta = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not include_archived and meta.get("archived"):
            continue
        metas.append(meta)
    metas.sort(key=lambda m: (bool(m.get("pinned")), m.get("updated_at") or ""), reverse=True)
    return metas[:limit]


def latest_id() -> str | None:
    metas = list_metas(1)
    return metas[0]["id"] if metas else None


# ---------------------------------------------------------------- 辅助
def preview_title(messages: list[dict[str, Any]], limit: int = 60) -> str:
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = " ".join(
                str(p.get("text", ""))
                for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            )
        else:
            continue
        text = " ".join(text.split())
        if text:
            return text[:limit]
    return "（空会话）"


def repair_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """修复中途崩溃留下的不完整工具调用，保证历史能重新发给模型。"""
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(messages):
        message = messages[i]
        if message.get("role") == "assistant" and message.get("tool_calls"):
            ids = [c.get("id") for c in message["tool_calls"]]
            found: dict[str, dict[str, Any]] = {}
            j = i + 1
            while j < len(messages) and messages[j].get("role") == "tool":
                found[messages[j].get("tool_call_id")] = messages[j]
                j += 1
            if all(call_id in found for call_id in ids):
                out.append(message)
                out.extend(found[call_id] for call_id in ids)
            # 不完整的这一轮整体丢弃
            i = j
            continue
        if message.get("role") == "tool":
            # 孤儿 tool 消息，丢掉
            i += 1
            continue
        out.append(message)
        i += 1
    return out


def format_metas(metas: list[dict[str, Any]]) -> str:
    if not metas:
        return "还没有任何会话记录。"
    lines = ["最近会话：", ""]
    for meta in metas:
        totals = meta.get("totals") or {}
        lines.append(
            f"  {meta.get('id')}  "
            f"{meta.get('updated_at', '')}  "
            f"{meta.get('model', '?')}  "
            f"{meta.get('turns', 0)} 轮  "
            f"{totals.get('prompt_tokens', 0)}/{totals.get('completion_tokens', 0)} tok"
        )
        lines.append(f"      {meta.get('title', '')}")
    lines.append("")
    lines.append("恢复：start-cli.cmd --resume <会话ID>    （或 --resume latest 恢复最近一次）")
    return "\n".join(lines)
