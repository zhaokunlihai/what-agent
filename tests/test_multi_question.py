"""多个问题逐条回答的提醒测试。

用法：python tests/test_multi_question.py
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
from dsagent.loop import Agent, count_questions  # noqa: E402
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
        self.seen_messages: list = []

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        self.seen_messages = list(messages)
        step = self.script.pop(0) if self.script else {"content": "（脚本用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        yield {"type": "final", "content": content, "tool_calls": [], "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=5, auto_continue=1, auto_advance=0,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=ScriptLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_multi_"))
    sess.set_sessions_dir(tmp / ".sessions")

    print("\n== 1. 问题计数 ==")
    cases = [
        ("1. 定义是什么？ 2. 有口径吗？", 2),
        ("经纪营业收入是什么？", 1),
        ("请帮我读一下 README 并总结要点。", 0),
        ("1. 先说定义\n2. 再说口径\n3. 最后给例子", 3),
        ("（1）A？ （2）B？ （3）C？", 3),
        ("真的吗？确定？那然后呢？", 3),
    ]
    for text, expected in cases:
        got = count_questions(text)
        check(f"{text[:18]}… → {expected}", got == expected, f"got={got}")

    print("\n== 2. 多个问题时注入逐条回答提醒 ==")
    llm = ScriptLLM([{"content": "1) 定义…\n2) 口径…"}])
    agent = make_agent(tmp, [])
    agent.llm = llm
    agent.run_turn("1. 经纪营业收入的定义？ 2. 有口径吗？")
    first_user = agent.messages[1]["content"]
    check("用户消息里追加了提醒", "[系统提醒]" in first_user, first_user[-60:])
    check("提醒里说明问题数量", "2 个问题" in first_user, first_user[-60:])
    check("要求逐条回答", "逐条回答" in first_user)
    log_text = ""
    for path in (tmp / ".sessions").glob("session-*.jsonl"):
        log_text += path.read_text(encoding="utf-8")
    check("日志记录了提示", '"multi_question_hint"' in log_text)

    print("\n== 3. 单个问题不注入 ==")
    llm2 = ScriptLLM([{"content": "定义如下…"}])
    agent2 = make_agent(tmp, [])
    agent2.llm = llm2
    agent2.run_turn("经纪营业收入是什么？")
    check("单问题无提醒", "[系统提醒]" not in agent2.messages[1]["content"],
          agent2.messages[1]["content"][-40:])

    print("\n== 4. 可关闭 ==")
    llm3 = ScriptLLM([{"content": "回答…"}])
    agent3 = make_agent(tmp, [], multi_question_hint=False)
    agent3.llm = llm3
    agent3.run_turn("1. A？ 2. B？")
    check("关闭后无提醒", "[系统提醒]" not in agent3.messages[1]["content"],
          agent3.messages[1]["content"][-40:])
    check("关闭后 cfg 生效", agent3.cfg.multi_question_hint is False)

    print("\n== 5. 多模态消息（带图片）也能注入 ==")
    llm4 = ScriptLLM([{"content": "看图回答…"}])
    agent4 = make_agent(tmp, [])
    agent4.llm = llm4
    parts = [
        {"type": "text", "text": "图里是什么？第二问：数字是多少？"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]
    agent4.run_turn(parts)
    last = agent4.messages[1]["content"]
    check("多模态消息保留图片", isinstance(last, list) and len(last) == 3, str(len(last)))
    check("最后追加了文字提醒", last[-1].get("type") == "text" and "[系统提醒]" in last[-1].get("text", ""))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
