"""会话搜索 + AGENTS.md 记忆管理测试。

用法：python tests/test_search_memory.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.context import (  # noqa: E402
    MAX_MEMORY_CHARS,
    MEMORY_ARCHIVE,
    compact_memory,
    memory_path,
)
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_search_"))
    sess.set_sessions_dir(tmp / ".sessions")
    cfg = Config(workspace=tmp, api_key="test")
    ctx = ToolContext(cfg)

    print("\n== 1. 会话搜索 ==")
    for sid, content in [
        ("20261127-100000-aaaa", "用户问：舆情设计的锚点怎么定？"),
        ("20261127-110000-bbbb", "用户问：数据底座分层怎么分？"),
        ("20261127-120000-cccc", "聊了别的内容，没有关键词"),
    ]:
        path = sess.transcript_path(sid)
        path.write_text(
            "\n".join([
                '{"role": "user", "content": "' + content + '"}',
                '{"role": "assistant", "content": "回答"}',
            ]) + "\n",
            encoding="utf-8",
        )

    results = sess.search_sessions("数据底座", limit=5)
    check("搜到会话", len(results) == 1 and results[0]["id"] == "20261127-110000-bbbb",
          str(results))
    check("含匹配次数", results and results[0]["count"] >= 1, str(results[:1]))
    check("含摘要片段", results and "数据底座" in results[0]["snippet"], str(results[:1]))

    results2 = sess.search_sessions("舆情", limit=5)
    check("另一关键词", len(results2) == 1 and "舆情" in results2[0]["snippet"])

    results3 = sess.search_sessions("不存在的词zzz", limit=5)
    check("无匹配返回空", results3 == [], str(results3))

    results4 = sess.search_sessions("数据底座", limit=1)
    check("limit 生效", len(results4) == 1)

    check("空关键词返回空", sess.search_sessions("") == [])

    print("\n== 2. 记忆写入与去重 ==")
    ok, out = execute_tool(ctx, "remember", {"note": "用户偏好：结论先行"})
    check("写入成功", ok and "已写入" in out, out[:80])
    ok, out = execute_tool(ctx, "remember", {"note": "用户偏好：结论先行"})
    check("重复条目不重复写", "已经在长期记忆里" in out, out[:80])
    text = memory_path(cfg).read_text(encoding="utf-8")
    check("文件里只出现一次", text.count("结论先行") == 1, str(text.count("结论先行")))

    print("\n== 3. 超长记忆自动归档 ==")
    for index in range(40):
        execute_tool(ctx, "remember",
                     {"note": f"约定 {index}：" + "很长的说明文字" * 20})
    final_text = memory_path(cfg).read_text(encoding="utf-8")
    archive = tmp / MEMORY_ARCHIVE
    check("记忆文件不超过上限", len(final_text) <= MAX_MEMORY_CHARS,
          f"{len(final_text)} 字符")
    check("超长条目已归档", archive.is_file(), str(archive))
    check("归档文件有内容", archive.is_file() and archive.stat().st_size > 0,
          str(archive.stat().st_size if archive.is_file() else 0))
    ok, out = execute_tool(ctx, "remember", {"note": "新约定：输出放 output"})
    check("加新条目仍不超限（按字符数）",
          len(memory_path(cfg).read_text(encoding="utf-8")) <= MAX_MEMORY_CHARS + 200,
          str(len(memory_path(cfg).read_text(encoding="utf-8"))))

    print("\n== 4. compact_memory 去重 ==")
    p = memory_path(cfg)
    text = p.read_text(encoding="utf-8")
    kept_entries = [line for line in p.read_text(encoding="utf-8").splitlines()
                    if line.strip().startswith("- ")]
    duplicate = kept_entries[0] if kept_entries else "- [2026-11-27] 重复条目"
    with p.open("a", encoding="utf-8") as handle:
        handle.write(duplicate + "\n")  # 重复当前存在的条目
    result = compact_memory(cfg)
    check("去重生效", result["removed_dup"] >= 1, str(result))
    check("去重后字符数达标", result["chars"] <= MAX_MEMORY_CHARS, str(result))
    final_entries = [line for line in p.read_text(encoding="utf-8").splitlines()
                     if line.strip().startswith("- ")]
    check("去重后条目唯一", len(final_entries) == len(set(final_entries)))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
