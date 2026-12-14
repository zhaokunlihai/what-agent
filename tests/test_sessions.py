"""会话持久化 / 恢复相关测试（不调模型）。

用法：python tests/test_sessions.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.images import strip_images_for_state  # noqa: E402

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


def sample_state(sid: str, title: str = "记住数字 7391") -> dict:
    return {
        "id": sid,
        "created_at": "2026-10-30T10:00:00",
        "model": "deepseek-flash",
        "workspace": str(ROOT),
        "turns": 1,
        "totals": {"prompt_tokens": 100, "completion_tokens": 20},
        "title": title,
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": title},
            {"role": "assistant", "content": "已记住"},
        ],
    }


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_sess_"))
    sess.set_sessions_dir(tmp)
    print(f"临时会话目录: {tmp}")

    print("\n== 1. 会话 ID ==")
    sid = sess.new_session_id()
    check("格式 yyyymmdd-hhmmss-xxxx", len(sid) >= 20 and sid.count("-") == 2, sid)
    check("两次生成不重复", sess.new_session_id() != sid)

    print("\n== 2. 保存 / 加载 ==")
    state = sample_state(sid)
    sess.save(state)
    check("状态文件存在", sess.state_path(sid).is_file())
    check("元信息文件存在", sess.meta_path(sid).is_file())
    loaded = sess.load(sid)
    check("能读回", loaded is not None and loaded["id"] == sid)
    check("消息完整", loaded["messages"][1]["content"] == "记住数字 7391")
    check("用量完整", loaded["totals"]["prompt_tokens"] == 100)
    check("更新时间已写入", bool(loaded.get("updated_at")))

    print("\n== 3. 最近会话 / 列表 ==")
    check("latest 能取到", sess.latest_id() == sid)
    check("load(None) 取最近", (sess.load(None) or {}).get("id") == sid)
    time.sleep(0.05)  # 保证第二个会话的更新时间更晚
    sid2 = sess.new_session_id()
    state2 = sample_state(sid2, "第二个会话")
    state2["turns"] = 2
    sess.save(state2)
    metas = sess.list_metas(10)
    check("列表有 2 个", len(metas) == 2, str([m["id"] for m in metas]))
    check("最新的排最前", metas[0]["id"] == sid2, metas[0]["id"])
    text = sess.format_metas(metas)
    check("列表文本可读", sid in text and "start-cli.cmd --resume" in text)
    check("找不到时返回 None", sess.load("20200101-000000-zzzz") is None)

    print("\n== 4. 消息修复（模拟中途崩溃） ==")
    good = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
            {"id": "c2", "type": "function", "function": {"name": "grep", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok1"},
        {"role": "tool", "tool_call_id": "c2", "content": "ok2"},
    ]
    check("完整的一轮保留", len(sess.repair_messages(good)) == 4)
    broken = good[:3]  # 只回灌了一个工具结果
    fixed = sess.repair_messages(broken)
    check("不完整的工具轮被丢弃", len(fixed) == 1 and fixed[0]["role"] == "user", str(fixed))
    orphan = [{"role": "user", "content": "hi"}, {"role": "tool", "tool_call_id": "c9", "content": "x"}]
    check("孤儿 tool 消息被丢弃", len(sess.repair_messages(orphan)) == 1)

    print("\n== 5. 标题与图片剥离 ==")
    check("标题取首条用户消息", sess.preview_title(good) == "hi")
    multi = [{"role": "user", "content": [
        {"type": "text", "text": "看图"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]}]
    stripped = strip_images_for_state(multi)
    check("图片 base64 被替换", "base64" not in json.dumps(stripped, ensure_ascii=False))
    check("文字部分保留", "看图" in json.dumps(stripped, ensure_ascii=False))
    check("标题能取到多模态文本", sess.preview_title(multi) == "看图")

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
