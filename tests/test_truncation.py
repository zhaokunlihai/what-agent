"""输出被 max_tokens 截断（finish_reason=length）的自动续写测试。

用法：python tests/test_truncation.py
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


class TruncLLM:
    """回放带 finish_reason 的脚本。"""

    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本用尽）"}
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
            "finish_reason": step.get("finish_reason") or ("tool_calls" if calls else "stop"),
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=6, auto_continue=1, auto_advance=2,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=TruncLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_trunc_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")

    print("\n== 1. 输出被截断（无工具调用）→ 自动续写 ==")
    llm = TruncLLM(
        [
            {"content": "前面说到一半", "finish_reason": "length"},
            {"content": "后面说完了，结论如下。", "finish_reason": "stop"},
        ]
    )
    agent = make_agent(tmp, [])
    agent.llm = llm
    answer = agent.run_turn("写个长解释")
    check("续写后拿到完整答案", answer == "后面说完了，结论如下。", answer)
    check("自动推进 1 次", agent.last_turn_stats.get("auto_advance") == 1,
          str(agent.last_turn_stats.get("auto_advance")))
    check("模型调用 2 次", llm.calls == 2, str(llm.calls))
    reminders = [m for m in agent.messages
                 if m.get("role") == "user" and isinstance(m.get("content"), str)
                 and m["content"].startswith("[自动接力]")]
    check("注入截断续写提醒", len(reminders) == 1, str(len(reminders)))
    check("提醒里说明是长度截断", "长度上限" in reminders[0]["content"])

    print("\n== 2. 连续截断且次数用完 → 停下并提示 ==")
    llm2 = TruncLLM(
        [
            {"content": "第一段", "finish_reason": "length"},
            {"content": "第二段", "finish_reason": "length"},
        ]
    )
    agent2 = make_agent(tmp, [], auto_advance=1)
    agent2.llm = llm2
    answer = agent2.run_turn("再写")
    check("次数用完返回最后内容", answer == "第二段", answer)
    check("推进次数=1", agent2.last_turn_stats.get("auto_advance") == 1,
          str(agent2.last_turn_stats.get("auto_advance")))
    check("模型调用 2 次", llm2.calls == 2, str(llm2.calls))

    print("\n== 3. 正常结束不续写 ==")
    llm3 = TruncLLM([{"content": "完整回答。", "finish_reason": "stop"}])
    agent3 = make_agent(tmp, [])
    agent3.llm = llm3
    answer = agent3.run_turn("问一句")
    check("不触发续写", agent3.last_turn_stats.get("auto_advance") == 0,
          str(agent3.last_turn_stats.get("auto_advance")))
    check("正常返回", answer == "完整回答。", answer)

    print("\n== 4. 带工具调用的截断：工具照执行 + 提醒重输完整参数 ==")
    llm4 = TruncLLM(
        [
            {
                "content": "我先读一下文件",
                "finish_reason": "length",
                "tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}],
            },
            {"content": "读到了 hello。", "finish_reason": "stop"},
        ]
    )
    agent4 = make_agent(tmp, [])
    agent4.llm = llm4
    answer = agent4.run_turn("读文件")
    check("工具仍被执行并完成", answer == "读到了 hello。", answer)
    tool_msgs = [m for m in agent4.messages if m.get("role") == "tool"]
    check("工具结果正常", any("hello" in str(m.get("content")) for m in tool_msgs))
    notes = [m.get("content") for m in agent4.messages
             if m.get("role") == "user" and isinstance(m.get("content"), str)]
    check("有截断提醒", any("长度上限处被截断" in str(item) for item in notes), str(notes[-1])[:60])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
