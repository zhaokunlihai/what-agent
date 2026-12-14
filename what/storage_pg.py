"""PostgreSQL 存储后端（实验，v67.10）。

默认不启用：文件后端（.sessions/*.json）保持原样。
启用方式：
    set DSAGENT_STORAGE=pg
    set DSAGENT_PG_DSN=postgresql://user:pass@127.0.0.1:5432/db
（依赖：pip install psycopg pgserver；生产环境用真实 PG 服务时不需要 pgserver）

表结构：
    dsagent_sessions   会话状态（messages 整体存 JSONB + 列表用元信息列）
    dsagent_transcript 会话流水（每行一条 jsonl 事件，用于检索/重建历史）

设计目标：与文件后端语义完全一致（同样的 dict 结构、排序、字段），
只是把"读写 JSON 文件"换成"读写 PG 行"，方便直接做性能对比。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

# 这些环境变量在调用时才读，测试可以在运行时切换
def storage_enabled() -> bool:
    return (os.getenv("DSAGENT_STORAGE") or "").strip().lower() == "pg"


def _dsn() -> str:
    dsn = (os.getenv("DSAGENT_PG_DSN") or "").strip()
    if not dsn:
        raise RuntimeError(
            "DSAGENT_STORAGE=pg 但没有配置 DSAGENT_PG_DSN。"
            "示例：postgresql://postgres:pass@127.0.0.1:5432/dsagent"
        )
    return dsn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS dsagent_sessions (
    id          TEXT PRIMARY KEY,
    created_at  TEXT,
    updated_at  TEXT,
    model       TEXT,
    workspace   TEXT,
    turns       INTEGER DEFAULT 0,
    title       TEXT,
    archived    BOOLEAN DEFAULT FALSE,
    pinned      BOOLEAN DEFAULT FALSE,
    totals      JSONB DEFAULT '{}'::jsonb,
    state       JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dsagent_sessions_updated
    ON dsagent_sessions (updated_at DESC);

CREATE TABLE IF NOT EXISTS dsagent_transcript (
    id          BIGSERIAL PRIMARY KEY,
    session_id  TEXT NOT NULL,
    payload     JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dsagent_transcript_sid
    ON dsagent_transcript (session_id, id);
"""


class PgBackend:
    """线程安全的最小 PG 后端（单连接 + 锁，适合单机单用户/本地实验）。"""

    def __init__(self, dsn: str) -> None:
        import psycopg

        self._psycopg = psycopg
        self.dsn = dsn
        self._lock = threading.Lock()
        self._conn = psycopg.connect(dsn, autocommit=True)
        with self._conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        self._jsonb = __import__("psycopg.types.json", fromlist=["Jsonb"]).Jsonb

    # ---------------------------------------------------------- 会话状态
    def save(self, payload: dict[str, Any]) -> None:
        session_id = str(payload["id"])
        totals = payload.get("totals") or {}
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO dsagent_sessions
                    (id, created_at, updated_at, model, workspace, turns, title,
                     archived, pinned, totals, state)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    created_at = EXCLUDED.created_at,
                    updated_at = EXCLUDED.updated_at,
                    model = EXCLUDED.model,
                    workspace = EXCLUDED.workspace,
                    turns = EXCLUDED.turns,
                    title = EXCLUDED.title,
                    totals = EXCLUDED.totals,
                    state = EXCLUDED.state
                """,
                (
                    session_id,
                    payload.get("created_at"),
                    payload.get("updated_at"),
                    payload.get("model"),
                    payload.get("workspace"),
                    int(payload.get("turns") or 0),
                    payload.get("title"),
                    bool(payload.get("archived")),
                    bool(payload.get("pinned")),
                    self._jsonb(totals),
                    self._jsonb(payload),
                ),
            )

    def load(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("SELECT state FROM dsagent_sessions WHERE id = %s", (session_id,))
            row = cur.fetchone()
        return row[0] if row else None

    def delete(self, session_id: str) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("DELETE FROM dsagent_transcript WHERE session_id = %s", (session_id,))
            cur.execute("DELETE FROM dsagent_sessions WHERE id = %s", (session_id,))
            return cur.rowcount > 0

    def _meta_row(self, row: tuple) -> dict[str, Any]:
        return {
            "id": row[0], "created_at": row[1], "updated_at": row[2],
            "model": row[3], "workspace": row[4], "turns": row[5],
            "title": row[6], "totals": row[7] or {},
            "archived": bool(row[8]), "pinned": bool(row[9]),
        }

    def list_metas(self, limit: int = 15, include_archived: bool = False) -> list[dict[str, Any]]:
        sql = ("SELECT id, created_at, updated_at, model, workspace, turns, title,"
               " totals, archived, pinned FROM dsagent_sessions")
        params: list[Any] = []
        if not include_archived:
            sql += " WHERE archived = FALSE"
        sql += " ORDER BY pinned DESC, updated_at DESC LIMIT %s"
        params.append(max(1, int(limit)))
        with self._lock, self._conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        return [self._meta_row(row) for row in rows]

    def latest_id(self) -> str | None:
        metas = self.list_metas(1)
        return str(metas[0]["id"]) if metas else None

    def set_archived(self, session_id: str, archived: bool) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE dsagent_sessions SET archived = %s WHERE id = %s",
                (bool(archived), session_id),
            )
            return cur.rowcount > 0

    def set_pinned(self, session_id: str, pinned: bool) -> bool:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE dsagent_sessions SET pinned = %s WHERE id = %s",
                (bool(pinned), session_id),
            )
            return cur.rowcount > 0

    def rename(self, session_id: str, title: str) -> bool:
        new_title = str(title or "").strip()[:80]
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE dsagent_sessions SET title = %s,"
                " state = jsonb_set(state, '{title}', to_jsonb(%s::text))"
                " WHERE id = %s",
                (new_title, new_title, session_id),
            )
            return cur.rowcount > 0

    # ---------------------------------------------------------- 流水
    def append_event(self, session_id: str, item: dict[str, Any]) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO dsagent_transcript (session_id, payload) VALUES (%s, %s)",
                (session_id, self._jsonb(item)),
            )

    def transcript_items(self, session_id: str, max_items: int = 100000) -> list[dict[str, Any]]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT payload FROM dsagent_transcript WHERE session_id = %s"
                " ORDER BY id LIMIT %s",
                (session_id, max(1, int(max_items))),
            )
            rows = cur.fetchall()
        return [row[0] for row in rows]

    def transcript_text(self, session_id: str) -> str:
        return "\n".join(
            json.dumps(item, ensure_ascii=False, default=str)
            for item in self.transcript_items(session_id)
        )

    def session_text(self, session_id: str) -> str:
        state = self.load(session_id) or {}
        messages = state.get("messages") or []
        return " ".join(
            str(message.get("content") or "")
            for message in messages
            if isinstance(message, dict) and isinstance(message.get("content"), str)
        )

    def state_digest(self) -> dict[str, Any]:
        """给基准测试用：库大小、行数。"""
        with self._lock, self._conn.cursor() as cur:
            cur.execute("SELECT pg_database_size(current_database())")
            size = int(cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM dsagent_sessions")
            sessions = int(cur.fetchone()[0])
            cur.execute("SELECT count(*) FROM dsagent_transcript")
            events = int(cur.fetchone()[0])
        return {"db_bytes": size, "sessions": sessions, "events": events}

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass


_BACKEND: PgBackend | None = None
_BACKEND_LOCK = threading.Lock()


def get_backend() -> PgBackend:
    global _BACKEND
    with _BACKEND_LOCK:
        if _BACKEND is None:
            _BACKEND = PgBackend(_dsn())
        return _BACKEND


def reset_backend() -> None:
    global _BACKEND
    with _BACKEND_LOCK:
        if _BACKEND is not None:
            _BACKEND.close()
        _BACKEND = None
