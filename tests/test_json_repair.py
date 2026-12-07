"""非法工具参数修复测试：控制字符 / 模板标签 / 历史清洗重试。

用法：python tests/test_json_repair.py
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
from dsagent.loop import Agent  # noqa: E402
from dsagent.tools import (  # noqa: E402
    ToolContext,
    ToolError,
    coerce_arguments,
    execute_tool,
    parse_arguments,
)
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
    """按脚本返回；脚本项带 raise_400 时抛 BadRequestError。"""

    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本已用尽）"}
        if step.get("raise_400"):
            response = httpx.Response(400, request=httpx.Request("POST", "http://example/v1"))
            raise openai.BadRequestError(
                "Invalid control character at: line 1 column 60 (char 59)",
                response=response,
                body=None,
            )
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = []
        for index, call in enumerate(step.get("tool_calls") or []):
            calls.append(
                {
                    "id": f"call_{self.calls}_{index}",
                    "name": call["name"],
                    "arguments": call["arguments"],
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


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_json_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")

    print("\n== 1. parse_arguments 修复能力 ==")
    raw_newline = '{"path": "a.txt\n第二行"}'
    data = parse_arguments(raw_newline)
    check("字符串内原始换行被转义", data.get("path") == "a.txt\n第二行", repr(data.get("path")))

    raw_marker = '{"pattern": "abc", "</parameter>": "", "path": "output"}'
    data = parse_arguments(raw_marker)
    check("模板标签键被清理", "</parameter>" not in data and data.get("pattern") == "abc", str(data))

    raw_mixed = '{"path": "a.txt", "limit": 3, "note": "第一行\n第二行"}'
    data = parse_arguments(raw_mixed)
    check("混合控制字符修复", data.get("note") == "第一行\n第二行" and data.get("limit") == 3, str(data))

    try:
        parse_arguments("{这不是json")
        check("完全不可修复时报错", False)
    except ToolError as exc:
        check("完全不可修复时报错", "JSON" in str(exc), str(exc)[:50])

    print("\n== 2. coerce_arguments：历史里一定存合法 JSON ==")
    canonical, err = coerce_arguments('{"path": "a.txt\n二"}')
    check("修复成功无错误", err == "" and json.loads(canonical)["path"] == "a.txt\n二",
          canonical[:60])
    canonical, err = coerce_arguments("{坏掉的")
    check("修不好时退化为 {}", canonical == "{}" and err != "", canonical)
    canonical, err = coerce_arguments('{"ok": 1}')
    check("正常参数保持不变", json.loads(canonical) == {"ok": 1})

    print("\n== 3. Agent 收到带换行的参数：不崩溃、历史合法 ==")
    cfg = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=4, auto_continue=1,
    )
    llm = ScriptLLM(
        [
            {"tool_calls": [{"name": "read_file", "arguments": '{"path": "a.txt\n"}'}]},
            {"content": "读完了"},
        ]
    )
    agent = Agent(cfg, UI(color=False), llm=llm)
    answer = agent.run_turn("读 a.txt")
    check("回合正常结束", answer == "读完了", answer)
    assistant = [m for m in agent.messages if m.get("role") == "assistant" and m.get("tool_calls")]
    valid_history = True
    for message in assistant:
        for call in message["tool_calls"]:
            try:
                json.loads(call["function"]["arguments"])
            except json.JSONDecodeError:
                valid_history = False
    check("历史里的参数全部是合法 JSON", valid_history)

    print("\n== 4. 服务端 400：自动清洗历史并重试 ==")
    cfg2 = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=4, auto_continue=1,
    )
    llm2 = ScriptLLM([{"raise_400": True}, {"content": "修好继续"}])
    agent2 = Agent(cfg2, UI(color=False), llm=llm2)
    # 人为塞一段非法历史
    agent2.messages.append(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_x",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "a.txt\n"}'},
                }
            ],
        }
    )
    agent2.messages.append({"role": "tool", "tool_call_id": "call_x", "content": "旧结果"})
    answer = agent2.run_turn("继续")
    check("重试后成功", answer == "修好继续", answer)
    check("模型被调用 2 次（400 后重试）", llm2.calls == 2, str(llm2.calls))
    repaired_assistants = [
        m for m in agent2.messages if m.get("role") == "assistant" and m.get("tool_calls")
    ]
    broken = repaired_assistants[0]["tool_calls"][0]["function"]["arguments"]
    check("历史参数已被清洗", json.loads(broken) == {"path": "a.txt\n"}, broken)

    print("\n== 5. 参数彻底修不好：跳过执行但历史合法 ==")
    cfg3 = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=4, auto_continue=1,
    )
    llm3 = ScriptLLM(
        [
            {"tool_calls": [{"name": "read_file", "arguments": "{彻底坏了"}]},
            {"content": "跳过完成"},
        ]
    )
    agent3 = Agent(cfg3, UI(color=False), llm=llm3)
    answer = agent3.run_turn("读文件")
    check("跳过坏参数后继续", answer == "跳过完成", answer)
    tool_msgs = [m for m in agent3.messages if m.get("role") == "tool"]
    check("工具结果提示已跳过", any("跳过" in str(m.get("content")) for m in tool_msgs),
          str(tool_msgs[-1].get("content"))[:60] if tool_msgs else "")
    assistant3 = [m for m in agent3.messages if m.get("role") == "assistant" and m.get("tool_calls")]
    ok = True
    for message in assistant3:
        for call in message["tool_calls"]:
            try:
                json.loads(call["function"]["arguments"])
            except json.JSONDecodeError:
                ok = False
    check("历史参数仍合法", ok)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
