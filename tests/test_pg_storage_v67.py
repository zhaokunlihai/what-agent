"""v67.10 PG 存储后端测试：文件后端 ↔ PostgreSQL 后端语义一致性。

默认文件后端不变；这里临时启用嵌入式 PostgreSQL（pgserver，无需安装数据库服务），
验证 save/load/list/rename/pin/archive/delete/检索/流水 等行为与文件后端一致。

没装 pgserver 的机器会跳过（打印 SKIP，不影响全量测试）。

用法：python tests/test_pg_storage_v67.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def make_state(session_id: str, title: str, turns: int = 1, messages=None) -> dict:
    return {
        "id": session_id,
        "created_at": "2026-12-11T10:00:00.000",
        "updated_at": "2026-12-11T10:00:00.000",
        "model": "deepseek-test",
        "workspace": r"E:\tmp",
        "turns": turns,
        "title": title,
        "totals": {"prompt_tokens": 11, "completion_tokens": 22},
        "messages": messages or [{"role": "user", "content": title}],
    }


def main() -> int:
    try:
        import pgserver  # noqa: F401
    except Exception:  # noqa: BLE001
        print("SKIP：未安装 pgserver（pip install pgserver 后可跑本测试）")
        print("\n结果: PASS=0  FAIL=0")
        return 0

    import pgserver
    import psycopg

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pgstore_test_"))
    file_dir = tmp / "files"
    file_dir.mkdir()
    sess.set_sessions_dir(file_dir)
    srv = pgserver.get_server(tmp / "pgdata")
    uri = srv.get_uri()
    print(f"嵌入式 PG: {uri}")

    # ---------------- 文件后端基线 ----------------
    file_sessions = [
        ("20261211-100000-aaaa", "分析销售数据", 2,
         [{"role": "user", "content": "分析销售数据"}, {"role": "assistant", "content": "好的，先看表结构"}]),
        ("20261211-110000-bbbb", "写周报", 3,
         [{"role": "user", "content": "帮我写周报"}, {"role": "assistant", "content": "周报草稿如下"}]),
        ("20261211-120000-cccc", "整理发票", 1,
         [{"role": "user", "content": "整理发票 PDF"}]),
    ]
    for sid, title, turns, messages in file_sessions:
        sess.save(make_state(sid, title, turns, messages))
        sess.append_transcript(sid, {"role": "user", "content": title})
        sess.append_transcript(sid, {"type": "tool_call", "name": "read_file",
                                     "arguments": '{"path": "a.txt"}'})
        sess.append_transcript(sid, {"role": "assistant", "content": f"处理 {title} 完成"})
    sess.set_pinned("20261211-120000-cccc", True)
    file_metas = sess.list_metas(10)
    file_latest = sess.latest_id()
    file_load = sess.load("20261211-100000-aaaa")
    file_search = sess.search_sessions("周报")
    file_transcript = sess.load_transcript_messages("20261211-110000-bbbb")
    file_ts = sess.search_transcript("20261211-110000-bbbb", "read_file")

    # ---------------- 切到 PG 后端 ----------------
    os.environ["DSAGENT_STORAGE"] = "pg"
    os.environ["DSAGENT_PG_DSN"] = uri
    from what import storage_pg

    storage_pg.reset_backend()
    check("PG 后端已启用", sess.storage_mode() == "pg" and sess._pg_enabled())

    for sid, title, turns, messages in file_sessions:
        sess.save(make_state(sid, title, turns, messages))
        sess.append_transcript(sid, {"role": "user", "content": title})
        sess.append_transcript(sid, {"type": "tool_call", "name": "read_file",
                                     "arguments": '{"path": "a.txt"}'})
        sess.append_transcript(sid, {"role": "assistant", "content": f"处理 {title} 完成"})
    sess.set_pinned("20261211-120000-cccc", True)

    print("\n== 1. 保存/加载/列表一致 ==")
    pg_metas = sess.list_metas(10)
    pg_latest = sess.latest_id()
    pg_load = sess.load("20261211-100000-aaaa")
    check("会话数量一致", len(pg_metas) == len(file_metas) == 3, f"{len(pg_metas)}/{len(file_metas)}")
    check("置顶排第一一致", pg_metas[0]["id"] == file_metas[0]["id"] == "20261211-120000-cccc")
    check("latest_id 一致", pg_latest == file_latest, f"{pg_latest}/{file_latest}")
    _pg_cmp = {k: v for k, v in (pg_load or {}).items() if k != "updated_at"}
    _file_cmp = {k: v for k, v in (file_load or {}).items() if k != "updated_at"}
    check("load 内容一致（更新时间除外）",
          json.dumps(_pg_cmp, sort_keys=True, ensure_ascii=False)
          == json.dumps(_file_cmp, sort_keys=True, ensure_ascii=False))
    check("meta 字段齐全",
          all(key in pg_metas[0] for key in ("id", "title", "turns", "totals", "pinned")),
          str(sorted(pg_metas[0])))

    print("\n== 2. 检索一致 ==")
    pg_search = sess.search_sessions("周报")
    check("search_sessions 命中一致", len(pg_search) == len(file_search) == 1,
          f"{len(pg_search)}/{len(file_search)}")
    check("search 片段含关键词", "周报" in pg_search[0]["snippet"], pg_search[0]["snippet"][:50])
    pg_transcript = sess.load_transcript_messages("20261211-110000-bbbb")
    check("流水重建条数一致", len(pg_transcript) == len(file_transcript) == 3,
          f"{len(pg_transcript)}/{len(file_transcript)}")
    check("流水内容一致（忽略 role 包装细节）",
          [m.get("text") or m.get("name") for m in pg_transcript]
          == [m.get("text") or m.get("name") for m in file_transcript],
          str(pg_transcript)[:120])
    pg_ts = sess.search_transcript("20261211-110000-bbbb", "read_file")
    check("流水关键词检索一致", len(pg_ts) == len(file_ts) == 1, f"{len(pg_ts)}/{len(file_ts)}")

    print("\n== 3. 改名 / 置顶 / 归档 / 删除 ==")
    check("rename 成功", sess.rename_session("20261211-100000-aaaa", "销售分析（改）"))
    renamed = sess.load("20261211-100000-aaaa") or {}
    check("rename 写入 state/meta", renamed.get("title") == "销售分析（改）",
          str(renamed.get("title")))
    opened = sess.list_metas(10)
    check("改名后列表标题已更新",
          any(m["id"] == "20261211-100000-aaaa" and m.get("title") == "销售分析（改）" for m in opened))
    check("归档成功", sess.set_archived("20261211-100000-aaaa", True))
    visible = sess.list_metas(10)
    check("归档后默认列表不显示",
          all(m["id"] != "20261211-100000-aaaa" for m in visible))
    check("include_archived 可见",
          any(m["id"] == "20261211-100000-aaaa" for m in sess.list_metas(10, include_archived=True)))
    check("取消归档", sess.set_archived("20261211-100000-aaaa", False))
    check("取消置顶", sess.set_pinned("20261211-120000-cccc", False))
    _after_unpin = [m for m in sess.list_metas(10) if m["id"] == "20261211-120000-cccc"]
    check("取消置顶已生效", bool(_after_unpin) and not _after_unpin[0].get("pinned"),
          str(_after_unpin[:1]))
    check("删除成功", sess.delete_session("20261211-120000-cccc"))
    check("删除后列表少一个", len(sess.list_metas(10)) == 2, str(len(sess.list_metas(10))))
    check("删除后 load 返回 None", sess.load("20261211-120000-cccc") is None)
    check("删除后流水清空", sess.load_transcript_messages("20261211-120000-cccc") == [])

    print("\n== 4. 两种后端互不串数据 ==")
    check("PG 里有 2 个会话", len(sess.list_metas(10, include_archived=True)) == 2)
    os.environ["DSAGENT_STORAGE"] = "file"
    sess.set_sessions_dir(file_dir)
    file_ids = {m["id"] for m in sess.list_metas(10, include_archived=True)}
    check("切回文件后端看到原 4 个文件（3 会话）", len(file_ids) == 3, str(file_ids))
    os.environ["DSAGENT_STORAGE"] = "pg"
    pg_ids = {m["id"] for m in sess.list_metas(10, include_archived=True)}
    check("PG 与文件后端会话集合不同、互不覆盖", pg_ids != file_ids and len(pg_ids) == 2,
          f"{sorted(pg_ids)} vs {sorted(file_ids)}")

    print("\n== 5. 未配置 DSN 时给出清晰错误 ==")
    os.environ["DSAGENT_STORAGE"] = "pg"
    os.environ["DSAGENT_PG_DSN"] = ""
    storage_pg.reset_backend()
    try:
        sess.save(make_state("x", "x"))
        check("缺 DSN 应报错", False)
    except RuntimeError as exc:
        check("缺 DSN 报错含配置提示", "DSAGENT_PG_DSN" in str(exc), str(exc)[:60])
    finally:
        storage_pg.reset_backend()
        os.environ.pop("DSAGENT_STORAGE", None)
        os.environ.pop("DSAGENT_PG_DSN", None)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
