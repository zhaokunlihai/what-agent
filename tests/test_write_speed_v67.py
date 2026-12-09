# -*- coding: utf-8 -*-
"""v67.3 写文件提速测试：大文件不再全量读/逐行 diff；多块写完一次往返。

覆盖：
1) append_file 大文件（>512KB）不再整文件读取，输出带"文件现约 X KB"；
2) append 的写前预览/写后 diff 不再做全文 difflib（大文件下明显更快）；
3) write_file 覆盖大文件给大小摘要而非逐行 diff；
4) 同一条模型回复里连续多个 write_file/append_file 会按顺序执行（减少往返次数）；
5) jsonschema 校验器缓存（首次写文件不再因 import/构建卡 100ms+）；
6) 小文件行为保持不变（预览 diff、追加结果格式）。

用法：python tests/test_write_speed_v67.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent import tools as tools_mod  # noqa: E402
from dsagent import undo  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.loop import Agent  # noqa: E402
from dsagent.tools import ToolContext, execute_tool  # noqa: E402
from dsagent.ui import UI  # noqa: E402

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


class FakeLLM:
    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}
        self.calls = 0

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（结束）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = []
        for index, call in enumerate(step.get("tool_calls") or []):
            calls.append({
                "id": f"call_{self.calls}_{index}",
                "name": call["name"],
                "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
            })
        yield {"type": "final", "content": content, "tool_calls": calls,
               "finish_reason": "tool_calls" if calls else "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "摘要"


def elapsed_ms(fn) -> tuple[float, object]:
    started = time.perf_counter()
    result = fn()
    return (time.perf_counter() - started) * 1000, result


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_writefast_"))
    sess.set_sessions_dir(tmp / ".sessions")
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False)
    ctx = ToolContext(cfg)
    (tmp / "big").mkdir()
    chunk = "一段用于测试追加的中文内容。" * 10  # ~140 字

    # 造一个 ~6MB 的文件
    big = tmp / "big" / "huge.md"
    line = "这是一行用来把文件撑大的普通中文内容，共 40 字左右。" * 2 + "\n"
    big.write_text(line * 120000, encoding="utf-8")
    size_mb = big.stat().st_size / 1024 / 1024
    print(f"大文件: {size_mb:.1f} MB")

    print("\n== 1. 大文件追加：不整文件读取，耗时可接受 ==")
    ms, (ok, out) = elapsed_ms(lambda: execute_tool(ctx, "append_file", {"path": "big/huge.md", "content": chunk}))
    check("追加成功", ok and out.startswith("追加到"), out[:60])
    check("大文件走快速路径（不报总行数，报文件大小）", "文件现约" in out, out[:80])
    check("大文件单次追加 < 150ms", ms < 150, f"{ms:.1f}ms")

    print("\n== 2. 大文件写前预览 / 写后 diff 不做全文 difflib ==")
    ms1, preview = elapsed_ms(
        lambda: undo.preview_diff(tmp, "append_file", {"path": "big/huge.md", "content": chunk}))
    check("append 预览是增量摘要（不再是逐行 diff）",
          "追加到" in preview and "修改前" not in preview, preview[:80])
    check("append 预览长度受控（< 600 字）", len(preview) < 600, f"len={len(preview)}")
    check("append 预览 < 60ms", ms1 < 60, f"{ms1:.1f}ms")

    snap = undo.snapshot(tmp, "big/huge.md")
    big.write_text(big.read_text(encoding="utf-8")[:100] + "覆盖后内容", encoding="utf-8")
    ms2, after = elapsed_ms(lambda: undo.diff_after(tmp, "big/huge.md", snap))
    check("大文件写后 diff 给大小摘要", "大文件整体写入" in after, after[:80])
    check("大文件写后 diff < 60ms", ms2 < 60, f"{ms2:.1f}ms")

    big.write_text(line * 120000, encoding="utf-8")
    ms3, wprev = elapsed_ms(
        lambda: undo.preview_diff(tmp, "write_file", {"path": "big/huge.md", "content": "小内容"}))
    check("write_file 覆盖大文件给摘要", "整体覆盖" in wprev and "大文件不展示逐行 diff" in wprev,
          wprev[:80])
    check("write_file 大文件预览 < 60ms", ms3 < 60, f"{ms3:.1f}ms")

    print("\n== 3. 小文件行为保持（预览是 diff，追加结果是总数）==")
    small = tmp / "small.md"
    small.write_text("第一行\n", encoding="utf-8")
    preview_small = undo.preview_diff(tmp, "write_file", {"path": "small.md", "content": "第一行\n第二行\n"})
    check("小文件仍给逐行 diff", "修改前" in preview_small and "修改后" in preview_small,
          preview_small[:80])
    ms4, (ok4, out_small) = elapsed_ms(
        lambda: execute_tool(ctx, "append_file", {"path": "small.md", "content": "追加一行"}))
    check("小文件追加仍报总字符/行数", ok4 and "共 " in out_small and "行" in out_small, out_small[:80])
    check("小文件追加 < 30ms", ms4 < 30, f"{ms4:.1f}ms")

    print("\n== 4. 同一条回复里连续多个写调用 → 按顺序执行，只花一次模型往返 ==")
    doc = tmp / "multi.md"
    script = [
        {"tool_calls": [
            {"name": "write_file", "arguments": {"path": "multi.md", "content": "块1\n"}},
            {"name": "append_file", "arguments": {"path": "multi.md", "content": "块2\n"}},
            {"name": "append_file", "arguments": {"path": "multi.md", "content": "块3\n"}},
            {"name": "append_file", "arguments": {"path": "multi.md", "content": "块4\n"}},
        ]},
        {"content": "写完了 4 块"},
    ]
    agent = Agent(cfg, UI(color=False), llm=FakeLLM(script))
    answer = agent.run_turn("把文档分 4 块写出来")
    content = doc.read_text(encoding="utf-8") if doc.is_file() else ""
    check("4 块内容按顺序写入", content == "块1\n块2\n块3\n块4\n", repr(content))
    check("只用了 2 次模型调用（工具步 + 收尾），没有每块一次往返",
          agent.llm.calls == 2, f"calls={agent.llm.calls}")
    check("最终回答正常", "写完了" in answer, answer)
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    check("append 工具结果不再带整文件 diff", all("[本次改动]" not in str(m.get("content"))
                                                 for m in tool_msgs), str(tool_msgs[-1].get("content"))[:80])

    print("\n== 5. 校验器缓存：连续 200 次参数校验 < 80ms ==")
    from dsagent.tools import validate_arguments

    def _validate_many():
        for _ in range(200):
            validate_arguments("read_file", {"path": "a.txt", "offset": 1})

    ms5, _ = elapsed_ms(_validate_many)
    check("200 次参数校验 < 80ms（校验器已缓存）", ms5 < 80, f"{ms5:.1f}ms")
    check("校验器已缓存", len(tools_mod._VALIDATOR_CACHE) >= 1, str(len(tools_mod._VALIDATOR_CACHE)))
    # 真实失败读取（含模糊路径建议）不受上面阈值约束，只测可用
    ms6, (ok_fail, _out) = elapsed_ms(lambda: execute_tool(ctx, "read_file", {"path": "no-such.txt"}))
    check("失败读取仍返回可读错误", (not ok_fail) and ms6 < 2000, f"{ms6:.1f}ms")

    print("\n== 6. 单块字数可配置（DSAGENT_WRITE_CHUNK_CHARS）==")
    check("默认提示含 2000 字", "2000" in tools_mod.CHUNK_WRITE_HINT, tools_mod.CHUNK_WRITE_HINT[:60])
    check("提示包含'可连续发多个 append_file'", "连续发多个" in tools_mod.CHUNK_WRITE_HINT)
    os.environ["DSAGENT_WRITE_CHUNK_CHARS"] = "4000"
    try:
        check("env 可调单块字数", tools_mod._env_chunk_chars() == 4000,
              str(tools_mod._env_chunk_chars()))
    finally:
        os.environ.pop("DSAGENT_WRITE_CHUNK_CHARS", None)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
