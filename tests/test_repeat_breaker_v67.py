"""v67.2 重复失败硬熔断测试：小模型"明明报错还反复重发同一条命令"时自动拦截并中止。

背景（用户实测反馈）：模型收到工具报错后，不按提示改参数，而是原样重发同一条调用；
v67 之前只有"软提醒"（每 2 步提醒一次），小模型经常无视，于是原地复读到步数上限，又慢又费 token。

v67.2 行为：
- 同一条调用（工具名 + 排序后的参数完全相同）累计失败达到阈值（默认 2）后，**不再执行**，直接回灌硬错误；
- 拦截两次后仍在重发 → **中止本轮**（end_reason=repeated_tool_failure），给用户一句可读的中止说明；
- 成功一次会清掉该调用的失败计数；
- 可用 `DSAGENT_TOOL_FAIL_LIMIT` 调阈值、`DSAGENT_NO_REPEAT_BREAKER=1` 关闭。

用法：python tests/test_repeat_breaker_v67.py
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
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        self.calls = 0

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本已用尽）"}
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
        yield {
            "type": "final",
            "content": content,
            "tool_calls": calls,
            "finish_reason": "tool_calls" if calls else "stop",
        }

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


def transcript_events(agent: Agent) -> list[dict]:
    path = pathlib.Path(agent.session_path)
    events = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def pairing_ok(agent: Agent) -> bool:
    """每条 assistant.tool_calls 都有对应 tool 消息。"""
    want = set()
    for msg in agent.messages:
        if msg.get("role") == "assistant":
            for call in msg.get("tool_calls") or []:
                want.add(call.get("id"))
    got = {m.get("tool_call_id") for m in agent.messages if m.get("role") == "tool"}
    return want == got


def repeated_failing_script(count: int) -> list[dict]:
    return [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "missing-file.txt"}}]}
        for _ in range(count)
    ]


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_repeat_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello world\n", encoding="utf-8")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 同一条失败调用反复重发 → 执行 2 次后拦截，再拦 1 次中止 ==")
    agent = make_agent(tmp, repeated_failing_script(8) + [{"content": "我放弃"}])
    answer = agent.run_turn("读一个不存在的文件")
    outputs = tool_messages(agent)
    real_errors = [item for item in outputs
                   if "找不到文件" in item and "本次不再执行" not in item]
    blocked = [item for item in outputs if "本次不再执行" in item]
    check("模型调用次数=4（执行2 + 拦截2），没有跑到脚本尽头",
          agent.llm.calls == 4, f"calls={agent.llm.calls}")
    check("真实执行失败 2 次", len(real_errors) == 2, f"real={len(real_errors)}")
    check("拦截消息 2 条", len(blocked) == 2, f"blocked={len(blocked)}")
    check("拦截消息包含错误处理指引",
          all("禁止再次发送完全相同的调用" in item for item in blocked))
    check("拦截消息带上次错误摘要", any("找不到文件" in item for item in blocked))
    check("本轮被中止（end_reason）", agent._end_reason == "repeated_tool_failure",
          str(agent._end_reason))
    check("给用户可读的中止说明", "任务中止" in answer and "missing-file.txt" in answer,
          answer[:80])
    check("历史配对完整（每个 tool_call 都有 tool 结果）", pairing_ok(agent))
    events = transcript_events(agent)
    check("有 blocked_repeat 事件", any(e.get("blocked_repeat") for e in events))
    check("有 turn_aborted_repeat 事件",
          any(e.get("type") == "turn_aborted_repeat" for e in events))
    check("脚本剩余内容没被消费（第 9 步没跑）", len(agent.llm.script) >= 1,
          f"剩余={len(agent.llm.script)}")

    print("\n== 2. 失败一次后改对参数 → 正常成功，不拦截 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "nope.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "读到了 hello world"},
    ])
    answer = agent.run_turn("读 a.txt")
    outputs = tool_messages(agent)
    check("失败后换参数能成功", "hello world" in outputs[-1], outputs[-1][:60])
    check("最终回答正常", "hello world" in answer, answer)
    check("没有被拦截", not any("本次不再执行" in item for item in outputs))
    check("end_reason 不是熔断", agent._end_reason != "repeated_tool_failure",
          str(agent._end_reason))

    print("\n== 3. 两条不同调用交替失败 → 各自累计，最终也会中止 ==")
    script = [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "x1.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "x2.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "x1.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "x1.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "x1.txt"}}]},
    ]
    agent = make_agent(tmp, script)
    agent.run_turn("交替读两个不存在的文件")
    outputs = tool_messages(agent)
    blocked = [item for item in outputs if "本次不再执行" in item]
    check("x1 失败 2 次后开始拦截", len(blocked) == 2, f"blocked={len(blocked)}")
    check("交替调用也不会无限重试", agent._end_reason == "repeated_tool_failure",
          str(agent._end_reason))

    print("\n== 4. 阈值可调：DSAGENT_TOOL_FAIL_LIMIT=3 → 执行 3 次后才拦截 ==")
    os.environ["DSAGENT_TOOL_FAIL_LIMIT"] = "3"
    try:
        agent = make_agent(tmp, repeated_failing_script(8))
        agent.run_turn("读不存在文件")
        outputs = tool_messages(agent)
        real_errors = [item for item in outputs
                       if "找不到文件" in item and "本次不再执行" not in item]
        blocked = [item for item in outputs if "本次不再执行" in item]
        check("执行失败 3 次", len(real_errors) == 3, f"real={len(real_errors)}")
        check("之后才开始拦截", len(blocked) == 2, f"blocked={len(blocked)}")
        check("仍然会中止", agent._end_reason == "repeated_tool_failure",
              str(agent._end_reason))
    finally:
        os.environ.pop("DSAGENT_TOOL_FAIL_LIMIT", None)

    print("\n== 5. 逃生开关：DSAGENT_NO_REPEAT_BREAKER=1 → 不硬拦截（保持旧行为） ==")
    os.environ["DSAGENT_NO_REPEAT_BREAKER"] = "1"
    try:
        agent = make_agent(tmp, repeated_failing_script(4) + [{"content": "还是不行"}])
        agent.run_turn("读不存在文件")
        outputs = tool_messages(agent)
        check("关闭后不做硬拦截", not any("本次不再执行" in item for item in outputs))
        check("4 次都真实执行", len([item for item in outputs if "找不到文件" in item]) == 4,
              f"exec={len([i for i in outputs if '找不到文件' in i])}")
        check("end_reason 不是熔断", agent._end_reason != "repeated_tool_failure",
              str(agent._end_reason))
    finally:
        os.environ.pop("DSAGENT_NO_REPEAT_BREAKER", None)

    print("\n== 6. 成功一次会清空该调用的失败计数 ==")
    os.environ["DSAGENT_TOOL_FAIL_LIMIT"] = "3"
    try:
        agent = make_agent(tmp, [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"content": "可以了"},
        ])
        flaky = {"n": 0, "ok": 0, "fail": 0}

        def fake_tool(name: str, raw_args: str):
            flaky["n"] += 1
            # 1、2 次失败；3 成功（清空计数）；4 再失败（重新从 1 计）；5 成功
            if flaky["n"] in (1, 2, 4):
                flaky["fail"] += 1
                return False, "错误：模拟失败"
            flaky["ok"] += 1
            return True, "成功读取"

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        agent.run_turn("失败两次→成功→再失败→再成功")
        outputs = tool_messages(agent)
        check("5 次调用全部真实执行（成功会清空失败计数，不被误拦）",
              all("本次不再执行" not in item for item in outputs) and flaky["n"] == 5,
              f"n={flaky['n']} fail={flaky['fail']} ok={flaky['ok']}")
        check("成功 2 次、失败 3 次", flaky["ok"] == 2 and flaky["fail"] == 3,
              f"ok={flaky['ok']} fail={flaky['fail']}")
        check("未被中止", agent._end_reason != "repeated_tool_failure",
              str(agent._end_reason))
    finally:
        os.environ.pop("DSAGENT_TOOL_FAIL_LIMIT", None)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
