"""写文件快照与撤销（只对 write/edit/append 生效，shell 不处理）。"""

from __future__ import annotations

import json
import hashlib
import shutil
import time
from pathlib import Path

MAX_SNAPSHOTS = 50
MAX_FILE_BYTES = 20 * 1024 * 1024


def _dir(workspace: Path) -> Path:
    return Path(workspace) / "output" / "snapshots"


def _index(workspace: Path) -> Path:
    return _dir(workspace) / "index.json"


def _load(workspace: Path) -> list[dict]:
    path = _index(workspace)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(workspace: Path, items: list[dict]) -> None:
    path = _index(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-MAX_SNAPSHOTS:], ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def snapshot(workspace: Path, raw_path: str) -> str | None:
    """覆盖前把旧文件拷到 output/snapshots/；返回快照 id，失败不影响原操作。"""
    try:
        target = Path(raw_path)
        if not target.is_absolute():
            target = Path(workspace) / target
        target = target.resolve()
        if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
            return None
        folder = _dir(workspace)
        folder.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(str(target).encode("utf-8")).hexdigest()[:8]
        item_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{digest}"
        backup = folder / (item_id + "-" + target.name)
        shutil.copy2(target, backup)
        items = _load(workspace)
        items.append({"id": item_id, "path": str(target), "backup": backup.name,
                      "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "size": backup.stat().st_size})
        _save(workspace, items)
        return item_id
    except Exception:  # noqa: BLE001
        return None


def last(workspace: Path) -> dict | None:
    items = _load(workspace)
    return items[-1] if items else None


def restore_last(workspace: Path) -> dict | None:
    items = _load(workspace)
    if not items:
        return None
    entry = items.pop()
    try:
        backup = _dir(workspace) / entry["backup"]
        shutil.copy2(backup, entry["path"])
    except OSError:
        items.append(entry)
        return None
    _save(workspace, items)
    return entry


def _unified(old: str, new: str, name: str, limit: int = 2000) -> str:
    import difflib

    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                     fromfile="修改前", tofile="修改后", lineterm="", n=2))
    text = "\n".join(diff)
    return text[:limit] + ("\n…（已截断）" if len(text) > limit else "")


def _new_content(tool: str, args: dict) -> str | None:
    if tool == "write_file":
        return str(args.get("content") or "")
    if tool == "append_file":
        return str(args.get("content") or "")
    if tool == "edit_file":
        return str(args.get("new_text") or "")
    return None


def preview_diff(workspace: Path, tool: str, args: dict) -> str:
    """写操作前：旧文件 vs 新内容的 unified diff（最多 2000 字）。"""
    try:
        path = Path(str(args.get("path") or ""))
        if not path.is_absolute():
            path = Path(workspace) / path
        if tool == "edit_file":
            old = str(args.get("old_text") or "")
            new = str(args.get("new_text") or "")
        else:
            old = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            new = _new_content(tool, args) or ""
            if tool == "append_file":
                new = old + new
        if not new:
            return ""
        diff = _unified(old, new, tool)
        return "[写入预览]\n" + diff if diff else ""
    except Exception:  # noqa: BLE001
        return ""


def diff_after(workspace: Path, path: str, snapshot_id: str | None) -> str:
    """写完后对比快照，返回差异（用于工具结果里展示）。"""
    try:
        if not snapshot_id:
            return ""
        items = _load(workspace)
        entry = next((x for x in items if x["id"] == snapshot_id), None)
        if not entry:
            return ""
        backup = _dir(workspace) / entry["backup"]
        old = backup.read_text(encoding="utf-8", errors="replace")
        new = Path(entry["path"]).read_text(encoding="utf-8", errors="replace")
        diff = _unified(old, new, path)
        return "\n[本次改动]\n" + diff if diff else ""
    except Exception:  # noqa: BLE001
        return ""
