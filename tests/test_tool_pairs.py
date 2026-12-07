"""工具调用历史配对修复测试。

场景：服务端 400 "An assistant message with 'tool_calls' must be followed by
tool messages responding to each 'tool_call_id'"。

用法：python tests/test_tool_pairs.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

import httpx
import openai

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.history import MISSING_TOOL_CONTENT, repair_tool_pairs  # noqa: E402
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


def assistant_with_calls(*call_ids: str) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'},
            }
            for call_id in call_ids
        ],
    }


def tool_msg(call_id: str, content: str = "ok") -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": content}


class RaisingLLM:
    """第一次抛 400（tool_calls 配对错误），之后正常返回。"""

    def __init__(self) -> None:
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        if self.calls == 1:
            response = httpx.Response(400, request=httpx.Request("POST", "http://example/v1"))
            raise openai.BadRequestError(
                "An assistant message with 'tool_calls' must be followed by tool messages "
                "responding to each 'tool_call_id'. (insufficient tool messages following "
                "tool_calls message)",
                response=response,
                body=None,
            )
        yield {"type": "final", "content": "修复后继续", "tool_calls": [], "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def main() -> int:
    print("\n== 1. repair_tool_pairs 纯函数 ==")
    # 缺一个 tool 回复
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
        assistant_with_calls("c1", "c2"),
        tool_msg("c1"),
    ]
    fixed, changed = repair_tool_pairs(messages)
    check("识别出改动", changed)
    check("补齐缺失的工具结果", len(fixed) == 5 and fixed[4]["tool_call_id"] == "c2",
          str([m.get("role") for m in fixed]))
    check("缺失结果有中文说明", MISSING_TOOL_CONTENT in fixed[4]["content"])
    check("原有结果保留", fixed[3]["tool_call_id"] == "c1")

    # 孤儿工具结果（前面没有对应调用）
    messages = [
        {"role": "user", "content": "hi"},
        tool_msg("orphan"),
        {"role": "assistant", "content": "done"},
    ]
    fixed, changed = repair_tool_pairs(messages)
    check("孤儿工具结果被丢弃", changed and all(m.get("role") != "tool" for m in fixed),
          str([m.get("role") for m in fixed]))

    # 配对完整：不应改动
    messages = [
        {"role": "user", "content": "hi"},
        assistant_with_calls("c1"),
        tool_msg("c1"),
        {"role": "assistant", "content": "done"},
    ]
    fixed, changed = repair_tool_pairs(messages)
    check("完整历史不改动", not changed and fixed == messages)

    # 缺 id 的调用自动补 id
    messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
    ]
    fixed, changed = repair_tool_pairs(messages)
    check("缺 id 自动补", changed and fixed[1]["tool_calls"][0]["id"], str(fixed[1]["tool_calls"][0]))

    print("\n== 2. Agent 遇到 400 自动修复并重试 ==")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_pairs_"))
    sess.set_sessions_dir(tmp / ".sessions")
    cfg = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=5, auto_continue=1, auto_advance=0,
    )
    llm = RaisingLLM()
    agent = Agent(cfg, UI(color=False), llm=llm)
    # 人为塞残缺历史：assistant 有 tool_calls，只给了一半 tool 结果
    agent.messages.extend([
        {"role": "user", "content": "读两个文件"},
        assistant_with_calls("c1", "c2"),
        tool_msg("c1", "a.txt 内容"),
    ])
    final, _usage = agent._call_model()
    check("400 后自动修复并成功", final.get("content") == "修复后继续", str(final)[:60])
    check("模型被调用 2 次（400 后重试）", llm.calls == 2, str(llm.calls))
    tool_ids = [m.get("tool_call_id") for m in agent.messages if m.get("role") == "tool"]
    check("两个调用都有结果", "c1" in tool_ids and "c2" in tool_ids, str(tool_ids))

    print("\n== 3. 新回合开始时自动修复上次中断的残缺历史 ==")
    llm2 = RaisingLLM()
    llm2.calls = 1  # 让第一次 stream 直接成功
    cfg2 = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=5, auto_continue=1, auto_advance=0,
    )
    agent2 = Agent(cfg2, UI(color=False), llm=llm2)
    agent2.messages.extend([
        {"role": "user", "content": "上次中断"},
        assistant_with_calls("x1"),
    ])
    answer = agent2.run_turn("继续")
    check("开回合先修复历史", answer == "修复后继续", answer)
    check("缺失结果被补齐", any(
        m.get("tool_call_id") == "x1" and MISSING_TOOL_CONTENT in str(m.get("content"))
        for m in agent2.messages
    ))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
