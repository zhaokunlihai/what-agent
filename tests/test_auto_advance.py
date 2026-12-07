"""未完成检测/自动推进 + 工具参数规范化与校验 测试。

用法：python tests/test_auto_advance.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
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


class ScriptLLM:
    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本已用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = []
        for index, call in enumerate(step.get("tool_calls") or []):
            calls.append(
                {
                    "id": f"call_{self.calls}_{index}",
                    "name": call["name"],
                    "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                }
            )
        yield {
            "type": "final",
            "content": content,
            "tool_calls": calls,
            "finish_reason": "tool_calls" if calls else "stop",
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=5, auto_continue=1, auto_advance=2,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=ScriptLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_advance_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")

    print("\n== 1. 未完成判定规则 ==")
    agent = make_agent(tmp, [])
    cases = [
        ("正在查 API 路径，稍等", True),
        ("让我先看看文件", True),
        ("还在查登录接口", True),
        ("已完成：结果如下，共 3 条", False),
        ("文件内容是 hello", False),
        ("接下来建议你补充字段口径", False),
        ("请提供接口文档", False),
        ("我先分析了一下，结论是 A 方案更好。", False),
        ("先 dump 原始握手包看真实布局，再精确修偏移：", True),
        ("已完成：修好了", False),
    ]
    for text, expected in cases:
        got = agent._looks_unfinished(text)
        check(f"{text[:16]}… → {expected}", got == expected, f"got={got}")

    print("\n== 2. “说了不做”自动推进 ==")
    llm = ScriptLLM([{"content": "正在查 API 路径，稍等"}, {"content": "已完成：登录成功，项目 3 个"}])
    agent = make_agent(tmp, [], )
    agent.llm = llm
    answer = agent.run_turn("帮我查项目和流水线")
    check("推进后得到完成结果", "已完成" in answer, answer)
    check("自动推进 1 次", agent.last_turn_stats.get("auto_advance") == 1,
          str(agent.last_turn_stats.get("auto_advance")))
    check("模型被调用 2 次", llm.calls == 2, str(llm.calls))
    reminders = [m for m in agent.messages
                 if m.get("role") == "user" and isinstance(m.get("content"), str)
                 and m["content"].startswith("[自动接力]")]
    check("注入了推进提醒", len(reminders) == 1, str(len(reminders)))

    print("\n== 2.5 结尾冒号（先…再…：）= 未说完 → 自动推进 ==")
    llm5 = ScriptLLM([{"content": "先 dump 原始握手包看真实布局，再精确修偏移："},
                      {"content": "已完成：修正了 3 字节偏移"}])
    agent5 = make_agent(tmp, [])
    agent5.llm = llm5
    answer5 = agent5.run_turn("修一下握手解析")
    check("冒号结尾被识别", "已完成" in answer5, answer5)
    check("冒号场景推进 1 次", agent5.last_turn_stats.get("auto_advance") == 1,
          str(agent5.last_turn_stats.get("auto_advance")))
    print("\n== 3. 正常完成不误触发 ==")
    llm2 = ScriptLLM([{"content": "已完成：文件里是 hello"}])
    agent2 = make_agent(tmp, [])
    agent2.llm = llm2
    agent2.run_turn("读一下 a.txt")
    check("没有自动推进", agent2.last_turn_stats.get("auto_advance") == 0,
          str(agent2.last_turn_stats.get("auto_advance")))
    check("模型只调用 1 次", llm2.calls == 1, str(llm2.calls))

    print("\n== 4. 参数别名与类型纠正 ==")
    ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=True))
    ok, out = execute_tool(ctx, "read_file", {"file_path": "a.txt"})
    check("file_path → path 别名生效", ok and "hello" in out, out[:40])

    ok, out = execute_tool(ctx, "find_files", {"pattern": "*.txt", "timeout": "15"})
    check("字符串数字自动转 int", ok and "a.txt" in out, out[:60])

    ok, out = execute_tool(ctx, "list_files", {"dir": "."})
    check("dir → path 别名生效", ok and "a.txt" in out, out[:40])

    print("\n== 5. schema 校验：缺字段/类型错给明确提示 ==")
    ok, out = execute_tool(ctx, "read_file", {})
    check("缺必填参数被拦下", (not ok) and "缺少必填参数" in out and "path" in out, out[:80])

    ok, out = execute_tool(ctx, "read_file", {"path": 123})
    check("类型错误被拦下", (not ok) and "不合法" in out, out[:80])

    ok, out = execute_tool(ctx, "run_shell", {"cmd": "echo hi"})
    check("cmd → command 别名生效", ok, out[:40])

    print("\n== 6. ck_query 已移除 ==")
    from dsagent.tools import VALID_TOOL_NAMES

    check("工具里没有 ck_query", "ck_query" not in VALID_TOOL_NAMES)
    ok, out = execute_tool(ctx, "ck_query", {"sql": "SELECT 1"})
    check("调用 ck_query 提示不存在", (not ok) and "不存在" in out, out[:60])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
