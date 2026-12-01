"""history_search 工具 / 历史检索测试。"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess
from dsagent.config import Config
from dsagent.tools import ToolContext, tool_history_search

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_hist_"))
    sess.set_sessions_dir(tmp / ".sessions")
    sid = "20261201-000000-hs"
    lines = [
        {"type": "session_start", "model": "m"},
        {"role": "user", "content": "帮我读交付清单.xlsx，重点看第 3 行"},
        {"role": "assistant", "content": "第 3 行是“客户适当性材料”，共 12 项"},
        {"type": "tool_call", "name": "read_office", "arguments": {"path": "交付清单.xlsx"}},
        {"role": "tool", "name": "read_office", "ok": True, "content": "工作表 交付清单，第3行：客户适当性材料，12项"},
        {"role": "user", "content": "结论是什么"},
        {"role": "assistant", "content": "结论：材料齐全，缺双录文件 2 份"},
    ]
    path = sess.transcript_path(sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")

    hits = sess.search_transcript(sid, "双录")
    check("按关键词找到历史", len(hits) == 1, str(hits)[:80])
    check("命中回合号", hits and hits[0]["turn"] == 2, str(hits[0] if hits else ""))
    check("片段含关键词", hits and "双录" in hits[0]["snippet"])
    check("无匹配返回空", sess.search_transcript(sid, "不存在的词") == [])
    check("limit 生效", len(sess.search_transcript(sid, "清单", limit=1)) == 1)

    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)
    ctx.session_id = sid
    text = tool_history_search(ctx, "交付清单")
    check("工具返回检索结果", "历史检索" in text and "交付清单" in text, text[:80])
    ctx.session_id = ""
    check("无会话时提示", "没有会话历史" in tool_history_search(ctx, "x"))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
