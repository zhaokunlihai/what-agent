"""v67.4 重复成功调用测试：同一条调用反复重发（且结果相同）时复用结果并中止。

背景（用户截图）：模型把同一个 `read_archive` 调用原样重发了 5、6 次，
每次结果都是同一份压缩包目录——不是失败，所以 v67.2 的"失败熔断"拦不住，白跑好几轮。

v67.4 行为：
- 同一调用（工具名 + 排序后参数）成功执行且**结果完全相同**，累计到阈值（默认 2）后，
  第 3 次不再执行，直接把上次结果连同"已复用"提示回灌（信息不丢）；
- "复用"两次后仍然重发 → 中止本轮（end_reason=repeated_duplicate_call）；
- 结果变了（如写文件后再读）会重新计数，不会误拦；
- 失败调用走 v67.2 的失败熔断，不在这里重复计数；
- 可用 `DSAGENT_DUP_CALL_LIMIT` 调阈值、`DSAGENT_NO_DUP_BREAKER=1` 关闭。

用法：python tests/test_duplicate_call_v67.py
"""

from __future__ import annotations

import json
import os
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


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(workspace=tmp, api_key="test", auto_approve=True,
                   compact_enabled=False, parallel_reads=False)
    options.update(overrides)
    cfg = Config(**options)
    return Agent(cfg, UI(color=False), llm=FakeLLM(script))


def tool_messages(agent: Agent) -> list[str]:
    return [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]


def pairing_ok(agent: Agent) -> bool:
    want = set()
    for msg in agent.messages:
        if msg.get("role") == "assistant":
            for call in msg.get("tool_calls") or []:
                want.add(call.get("id"))
    got = {m.get("tool_call_id") for m in agent.messages if m.get("role") == "tool"}
    return want == got


def events(agent: Agent) -> list[dict]:
    path = pathlib.Path(agent.session_path)
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def repeat_read_script(count: int) -> list[dict]:
    return [{"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
            for _ in range(count)]


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_dup_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello world\n", encoding="utf-8")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 同一条成功调用连发 5 次 → 执行 2 次后复用结果，再复用 1 次中止 ==")
    agent = make_agent(tmp, repeat_read_script(6) + [{"content": "我看到了"}])
    answer = agent.run_turn("读一下 a.txt")
    outputs = tool_messages(agent)
    real = [item for item in outputs
            if "hello world" in item and "本次没有重复执行" not in item]
    reused = [item for item in outputs if "本次没有重复执行" in item]
    check("模型调用次数=4（执行2 + 复用2），没有跑到脚本尽头",
          agent.llm.calls == 4, f"calls={agent.llm.calls}")
    check("真实执行 2 次", len(real) == 2, f"real={len(real)}")
    check("复用结果 2 次", len(reused) == 2, f"reused={len(reused)}")
    check("复用消息里带上次结果（信息不丢）",
          all("hello world" in item for item in reused))
    check("复用消息提示禁止重发", all("禁止再次发送同一条调用" in item for item in reused))
    check("本轮被中止（end_reason）", agent._end_reason == "repeated_duplicate_call",
          str(agent._end_reason))
    check("给用户可读的中止说明", "任务中止" in answer and "重复" in answer, answer[:80])
    check("历史配对完整", pairing_ok(agent))
    evs = events(agent)
    check("有 duplicate_reused 事件", any(e.get("duplicate_reused") for e in evs))
    check("有 turn_aborted_duplicate 事件",
          any(e.get("type") == "turn_aborted_duplicate" for e in evs))

    print("\n== 2. 只重复 2 次（未到阈值）→ 两次都真实执行，不误拦 ==")
    agent = make_agent(tmp, repeat_read_script(2) + [{"content": "是的，hello world"}])
    answer = agent.run_turn("读两遍 a.txt")
    outputs = tool_messages(agent)
    check("2 次都真实执行", len([i for i in outputs if "hello world" in i]) >= 2
          and not any("本次没有重复执行" in i for i in outputs), str(len(outputs)))
    check("没有被中止", agent._end_reason != "repeated_duplicate_call", str(agent._end_reason))
    check("最终回答正常", "hello world" in answer, answer)

    print("\n== 3. 结果变了会重新计数（写文件后再读不算重复）==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "b.txt"}}]},
        {"tool_calls": [{"name": "write_file", "arguments": {"path": "b.txt", "content": "新内容\n"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "b.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "b.txt"}}]},
        {"content": "读到新内容"},
    ])
    answer = agent.run_turn("先写再读 b.txt")
    outputs = tool_messages(agent)
    check("写后第一次读真实执行", any("新内容" in i for i in outputs))
    check("写后第二次读仍是真实执行（结果相同但还没到阈值）",
          len([i for i in outputs if "新内容" in i]) >= 2, str(len(outputs)))
    check("没有提前复用", not any("本次没有重复执行" in i for i in outputs))

    print("\n== 4. 阈值可调：DSAGENT_DUP_CALL_LIMIT=3 → 执行 3 次后才复用 ==")
    os.environ["DSAGENT_DUP_CALL_LIMIT"] = "3"
    try:
        agent = make_agent(tmp, repeat_read_script(7) + [{"content": "结束"}])
        agent.run_turn("反复读 a.txt")
        outputs = tool_messages(agent)
        real = [i for i in outputs if "hello world" in i and "本次没有重复执行" not in i]
        reused = [i for i in outputs if "本次没有重复执行" in i]
        check("执行 3 次", len(real) == 3, f"real={len(real)}")
        check("之后开始复用", len(reused) == 2, f"reused={len(reused)}")
        check("仍然会中止", agent._end_reason == "repeated_duplicate_call",
              str(agent._end_reason))
    finally:
        os.environ.pop("DSAGENT_DUP_CALL_LIMIT", None)

    print("\n== 5. 逃生开关：DSAGENT_NO_DUP_BREAKER=1 → 不拦（保持旧行为） ==")
    os.environ["DSAGENT_NO_DUP_BREAKER"] = "1"
    try:
        agent = make_agent(tmp, repeat_read_script(4) + [{"content": "还是那些内容"}])
        agent.run_turn("反复读 a.txt")
        outputs = tool_messages(agent)
        check("关闭后全部真实执行", len([i for i in outputs if "hello world" in i]) == 4,
              str(len(outputs)))
        check("没有复用消息", not any("本次没有重复执行" in i for i in outputs))
        check("没有被中止", agent._end_reason != "repeated_duplicate_call",
              str(agent._end_reason))
    finally:
        os.environ.pop("DSAGENT_NO_DUP_BREAKER", None)

    print("\n== 6. 合法的重复写不会被误伤（append 同样内容两次）==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "append_file", "arguments": {"path": "c.txt", "content": "一行\n"}}]},
        {"tool_calls": [{"name": "append_file", "arguments": {"path": "c.txt", "content": "一行\n"}}]},
        {"content": "追加了两次"},
    ])
    agent.run_turn("往 c.txt 追加两次同样内容")
    content = (tmp / "c.txt").read_text(encoding="utf-8") if (tmp / "c.txt").is_file() else ""
    outputs = tool_messages(agent)
    check("两次追加都执行", content.count("一行") == 2, repr(content))
    check("写操作没有被复用拦截", not any("本次没有重复执行" in i for i in outputs))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
