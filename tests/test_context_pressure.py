"""上下文压力测试：接近 100k/120k tokens 时压缩/降级是否稳。

用法：python tests/test_context_pressure.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.compact import estimate_tokens  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.history import repair_tool_pairs  # noqa: E402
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


class PressureLLM:
    def __init__(self, fail_compact: bool = False) -> None:
        self.calls = 0
        self.compact_calls = 0
        self.fail_compact = fail_compact
        self.last_usage = {"prompt_tokens": 1000, "completion_tokens": 10, "total_tokens": 1010}
        self.last_messages: list = []

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        self.last_messages = messages
        yield {"type": "final", "content": "压缩后照常回答", "tool_calls": [],
               "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        self.compact_calls += 1
        if self.fail_compact:
            raise RuntimeError("模拟摘要失败")
        return "摘要：用户让 agent 处理一批报表，已完成前 10 个，剩余 2 个。"


def build_history(turns: int, chars_per_tool: int = 2000, big_user_chars: int = 0) -> list[dict]:
    messages: list[dict] = []
    for turn in range(turns):
        user_text = f"第 {turn} 轮任务：处理报表数据"
        if big_user_chars:
            # 把内容放在 user 消息里：裁剪旧工具输出救不了，必须真正做摘要压缩
            user_text += "要求：" + "需求" * (big_user_chars // 2)
        messages.append({"role": "user", "content": user_text})
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"c{turn}",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'},
                    }
                ],
            }
        )
        messages.append(
            {"role": "tool", "tool_call_id": f"c{turn}", "content": "数据" * (chars_per_tool // 2)}
        )
        messages.append({"role": "assistant", "content": "已处理完这一轮，继续。"})
    return messages


def compact_until(agent: Agent, attempts: int = 3) -> None:
    """压缩是分级触发的：先裁剪工具输出，下一轮才摘要；这里连跑几次。"""
    for _ in range(attempts):
        agent._maybe_compact()


def make_agent(tmp: pathlib.Path, llm, **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=True,
        compact_at=5000, compact_keep=4, parallel_reads=False,
        max_steps=4, auto_continue=1, auto_advance=0,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=llm)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_ctx_"))
    sess.set_sessions_dir(tmp / ".sessions")

    print("\n== 1. 上下文估算 ==")
    history = build_history(12, big_user_chars=3000)
    tokens = estimate_tokens([{"role": "system", "content": "sys"}] + history)
    check("12 轮后超过阈值", tokens > 5000, f"{tokens}")

    print("\n== 2. 超阈值自动压缩 ==")
    llm = PressureLLM()
    agent = make_agent(tmp, llm)
    agent.messages.extend(history)
    before_count = len(agent.messages)
    compact_until(agent)
    after_count = len(agent.messages)
    check("触发了摘要", llm.compact_calls >= 1, str(llm.compact_calls))
    check("消息数减少", after_count < before_count, f"{before_count} → {after_count}")
    check("保留了系统提示", agent.messages[0]["role"] == "system")
    check("有摘要内容", any("摘要" in str(m.get("content")) for m in agent.messages))
    check("压缩后估算变小", estimate_tokens(agent.messages) < tokens)
    fixed, changed = repair_tool_pairs(agent.messages)
    check("压缩后工具配对完整", not changed, f"changed={changed}")

    print("\n== 3. 压缩后还能正常对话 ==")
    answer = agent.run_turn("继续处理剩下的")
    check("压缩后正常回答", answer == "压缩后照常回答", answer)
    check("模型被调用", llm.calls >= 1, str(llm.calls))

    print("\n== 4. 接近 100k tokens 的压力 ==")
    llm2 = PressureLLM()
    agent2 = make_agent(tmp, llm2, compact_at=90000, compact_keep=6)
    big_history = build_history(60, big_user_chars=3000)
    agent2.messages.extend(big_history)
    pressure_before = estimate_tokens(agent2.messages)
    check("压力达到 9 万+", pressure_before > 90000, f"{pressure_before:,}")
    compact_until(agent2)
    pressure_after = estimate_tokens(agent2.messages)
    check("100k 级压缩触发", llm2.compact_calls >= 1, str(llm2.compact_calls))
    check("100k 级压缩有效", pressure_after < pressure_before, f"{pressure_before:,} → {pressure_after:,}")
    fixed2, changed2 = repair_tool_pairs(agent2.messages)
    check("100k 压缩后配对完整", not changed2)
    answer2 = agent2.run_turn("汇总一下")
    check("100k 压缩后仍可对话", answer2 == "压缩后照常回答", answer2)

    print("\n== 5. 单轮超长（无 user 边界）也不崩 ==")
    llm3 = PressureLLM()
    agent3 = make_agent(tmp, llm3)
    agent3.messages.append({"role": "user", "content": "读一个大文件"})
    agent3.messages.append(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "big1", "type": "function",
                 "function": {"name": "read_file", "arguments": '{"path": "big.txt"}'}}
            ],
        }
    )
    agent3.messages.append({"role": "tool", "tool_call_id": "big1", "content": "X" * 400000})
    compact_until(agent3)
    check("单轮超长不崩溃", agent3.messages[0]["role"] == "system")
    fixed3, changed3 = repair_tool_pairs(agent3.messages)
    check("单轮裁剪后配对完整", not changed3)
    answer3 = agent3.run_turn("继续")
    check("单轮超长后仍可对话", answer3 == "压缩后照常回答", answer3)

    print("\n== 6. 摘要失败要降级而不是崩 ==")
    llm4 = PressureLLM(fail_compact=True)
    agent4 = make_agent(tmp, llm4)
    agent4.messages.extend(build_history(12, big_user_chars=3000))
    try:
        compact_until(agent4)
        crashed = False
    except Exception:  # noqa: BLE001
        crashed = True
    check("摘要失败不抛异常", not crashed)
    answer4 = agent4.run_turn("继续")
    check("摘要失败后仍可对话", answer4 == "压缩后照常回答", answer4)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
