"""审计日志（本地 JSONL，append-only，供内网合规追溯）。

设计要点：
- 只追加、不改历史；默认写到工作区 audit.jsonl（可用 DSAGENT_AUDIT_PATH 指定）；
- 内存缓冲，每 20 条或每轮结束时落盘；不 fsync，开销可忽略（约 0.1ms/条）；
- 所有字段先脱敏（API key / Bearer / URL 账号密码不会写进去）；
- 任何写日志异常都被吞掉，绝不影响主流程。
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .images import sanitize_for_log

AUDIT_FILE = "audit.jsonl"
MAX_PREVIEW = 600


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return sanitize_for_log(value)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    return value


class AuditLog:
    def __init__(self, workspace: Path, path: str | Path | None = None, enabled: bool = True):
        self.enabled = bool(enabled)
        self.path = Path(path) if path else Path(workspace) / AUDIT_FILE
        self._buffer: list[dict[str, Any]] = []
        self.count = 0

    def record(self, event: str, **fields: Any) -> None:
        if not self.enabled:
            return
        entry: dict[str, Any] = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "epoch": round(time.time(), 3),
            "event": event,
        }
        try:
            entry.update(_clean(fields))
        except Exception:
            entry.update({"fields_error": True})
        self._buffer.append(entry)
        self.count += 1
        if len(self._buffer) >= 20:
            self.flush()

    def flush(self) -> None:
        if not self._buffer or not self.enabled:
            return
        entries = self._buffer
        self._buffer = []
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                for entry in entries:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            # 审计失败不能影响主流程
            pass

    def preview(self, text: Any, limit: int = MAX_PREVIEW) -> str:
        value = str(text or "")
        return value if len(value) <= limit else value[:limit] + f"…（共 {len(value)} 字符）"
