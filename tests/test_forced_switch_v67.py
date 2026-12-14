"""v67.5 强制换做法测试：重复调用被拦/复用后，不只"停"，还要命令模型换用别的工具。

背景（用户要求）：光说"不要再发"不够，要明确命令它换别的命令/做法。
v67.5 行为：
- 拦截/复用消息带【系统强制】，并给出该工具的具体备选做法（如 read_file → read_pdf/read_office/read_archive/ocr/grep/find_files）；
- 本步结束后额外注入一条 `[系统强制指令]` 用户消息：列出被禁调用 + 备选 + "必须改用其他做法"；
- 系统提示里加硬规则：收到强制指令必须照做，原样重发会中止本轮。

用法：python tests/test_forced_switch_v67.py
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
from what.loop import Agent, _alternatives_for, _DEFAULT_ALTERNATIVES  # noqa: E402
from what.ui import UI  # noqa: E402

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


def make_agent(tmp: pathlib.Path, script: list[dict]) -> Agent:
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True,
                 compact_enabled=False, parallel_reads=False)
    return Agent(cfg, UI(color=False), llm=FakeLLM(script))


def repeat_call(tool: str, args: dict, count: int) -> list[dict]:
    return [{"tool_calls": [{"name": tool, "arguments": args}]} for _ in range(count)]


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_forced_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello world\n", encoding="utf-8")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 备选做法表 ==")
    alts = _alternatives_for("read_file")
    check("read_file 有具体备选", len(alts) >= 3, str(alts[:3]))
    check("备选包含 read_pdf/read_office/read_archive",
          any("read_pdf" in a for a in alts) and any("read_office" in a for a in alts)
          and any("read_archive" in a for a in alts))
    check("备选不包含它自己", not any((" " + "read_file") in (" " + a) for a in alts))
    check("未知工具有兜底备选", _alternatives_for("no_such_tool") == _DEFAULT_ALTERNATIVES)
    check("run_shell 备选指出用专门工具",
          any("write_file" in a for a in _alternatives_for("run_shell")))

    print("\n== 2. 失败重复：拦截消息=命令式 + 具体备选 ==")
    agent = make_agent(tmp, repeat_call("read_file", {"path": "no-such.txt"}, 8))
    agent.run_turn("读不存在的文件")
    tools = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]
    blocked = [t for t in tools if "本次不再执行" in t]
    check("有拦截消息", len(blocked) == 2, str(len(blocked)))
    check("拦截消息是命令式（【系统强制】）", all("【系统强制】" in t for t in blocked))
    check("拦截消息给具体备选工具", all("推荐备选" in t and "read_pdf" in t for t in blocked))
    check("拦截消息保留禁止重发字样",
          all("禁止再次发送完全相同的调用" in t for t in blocked))

    print("\n== 3. 每步之后注入 [系统强制指令] ==")
    user_msgs = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "user"]
    forced = [u for u in user_msgs if "[系统强制指令]" in u]
    check("至少注入一条强制指令", len(forced) >= 1, str(len(forced)))
    if forced:
        text = forced[0]
        check("强制指令里点名被禁工具", "read_file" in text, text[:80])
        check("强制指令要求换做法", "必须改用其他做法" in text, text[:80])
        check("强制指令给备选", "read_pdf" in text, text[:80])
        check("强制指令警告再发会中止", "中止本轮" in text, text[:80])

    print("\n== 4. 成功重复：复用消息也是命令式 + 备选 ==")
    agent = make_agent(tmp, repeat_call("read_file", {"path": "a.txt"}, 6))
    agent.run_turn("反复读 a.txt")
    tools = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]
    reused = [t for t in tools if "本次没有重复执行" in t]
    check("有复用消息", len(reused) == 2, str(len(reused)))
    check("复用消息是命令式（【系统强制】）", all("【系统强制】" in t for t in reused))
    check("复用消息给备选", all("read_pdf" in t for t in reused))
    check("复用消息禁止重发", all("禁止再次发送同一条调用" in t for t in reused))
    user_msgs = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "user"]
    check("复用路径也会注入强制指令",
          any("[系统强制指令]" in u for u in user_msgs))

    print("\n== 5. 系统提示里的硬规则 ==")
    from what.prompt import static_prefix
    prefix = static_prefix()
    check("提示词要求照做强制指令", "[系统强制指令]" in prefix and "必须照做" in prefix)
    check("提示词写明原样重发会中止", "中止本轮" in prefix)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
