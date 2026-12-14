"""会话/长期记忆/脱敏 边界测试。

用法：python tests/test_session_memory.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.context import load_memory, memory_path  # noqa: E402
from what.images import sanitize_for_log  # noqa: E402
from what.tools import ToolContext, execute_tool  # noqa: E402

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


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_sm_"))
    sess.set_sessions_dir(tmp / ".sessions")
    cfg = Config(workspace=tmp, api_key="test")
    ctx = ToolContext(cfg)

    print("\n== 1. 会话存储边界 ==")
    sid = sess.new_session_id()
    state = {
        "id": sid,
        "created_at": "2026-11-27T00:00:00",
        "turns": 3,
        "totals": {"prompt_tokens": 100, "completion_tokens": 40},
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "你好"}],
    }
    sess.save(state)
    loaded = sess.load(sid)
    check("保存/加载会话", loaded and loaded.get("id") == sid, str(loaded and loaded.get("id")))

    latest = sess.load("latest")
    check("latest 可恢复", latest is not None and latest.get("id") == sid)

    missing = sess.load("no-such-id")
    check("不存在的会话返回 None", missing is None, str(missing))

    # 半行/坏行 jsonl 不影响恢复
    transcript = sess.transcript_path(sid)
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write('{"type": "turn_stats"\n')  # 故意半行
        handle.write('{"type": "ok"}\n')
    metas = sess.list_metas(10)
    check("坏 transcript 不影响会话列表", any(meta.get("id") == sid for meta in metas),
          str(len(metas)))

    # 状态文件被写坏
    bad = sess.state_path(sid)
    bad.write_text("{坏掉的 JSON", encoding="utf-8")
    check("状态文件坏了不崩溃", sess.load(sid) is None, str(sess.load(sid)))

    print("\n== 2. 长期记忆（AGENTS.md） ==")
    ok, out = execute_tool(ctx, "remember", {"note": "用户偏好：结论先行，再给依据"})
    check("remember 写入成功", ok and "AGENTS.md" in out, out[:60])
    memory_file = memory_path(cfg)
    check("AGENTS.md 存在", memory_file.is_file(), str(memory_file))
    text = memory_file.read_text(encoding="utf-8")
    check("记忆内容已保存", "结论先行" in text, text[-60:])

    ok, out = execute_tool(ctx, "remember", {"note": "用户偏好：输出放 output/ 目录"})
    text2 = memory_file.read_text(encoding="utf-8")
    check("多条记忆累加", "结论先行" in text2 and "output/" in text2)

    loaded_memory = load_memory(cfg)
    check("记忆可被加载", "结论先行" in loaded_memory, loaded_memory[:60])

    # 超长记忆要截断，不能把上下文撑爆
    for index in range(8):
        execute_tool(ctx, "remember", {"note": f"超长记忆{index}：" + "很长的说明" * 500})
    loaded_long = load_memory(cfg)
    check("记忆加载有长度上限", len(loaded_long) <= 3200, f"{len(loaded_long)} 字符")

    print("\n== 3. 日志脱敏 ==")
    secret = "sk-test-1234567890abcdefSECRET"
    cfg2 = Config(workspace=tmp, api_key=secret, base_url="http://user:pass@host/v1")
    sanitized = sanitize_for_log(f"调用失败 key={secret} url={cfg2.base_url} 密码=abc123")
    check("日志不出现 api key", secret not in sanitized, sanitized[:80])
    check("日志保留普通内容", "调用失败" in sanitized, sanitized[:80])

    print("\n== 4. 会话列表格式 ==")
    text_list = sess.format_metas(metas[:3])
    check("会话列表可读", "最近会话" in text_list or "会话" in text_list, text_list[:40])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
