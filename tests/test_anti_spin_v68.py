"""v68 弱模型防打转测试：参数归一化判重 + 步内去重 + 无信息增量检测 + 每轮调用预算。

背景（用户实测）：内网模型能力弱，会一直重复同一条命令；而且会**换写法**绕过 v67 的
"工具+原始参数完全相同"熔断（`./a.txt` / `a.txt` / `"a.txt"` / `A.TXT` 在 Windows 上是同一个文件）。

v68 借鉴参考项目（desktop-cc-gui 的状态规范化 / nengyong-bot 的卡住检测与任务限额 /
dsh-ccgui 的清晰边界与备选指引），加四层防线：
1. 参数归一化签名：路径、大小写、引号、空白、数字/布尔字符串差异都算同一条调用；
2. 同一步内重复调用：只执行第一次，其余直接拦截（省一次执行）；
3. 同一条调用（归一化后）在"工作区没有变化"时执行到阈值（默认 3）→ 拦截，拦两次 → 中止
   （end_reason=repeated_same_call）；
4. 无信息增量检测：连续多步工具结果与之前完全相同 → 先强制提醒，再中止
   （end_reason=stalled_no_progress），并给用户可读的卡点说明；
5. 每轮工具调用总预算（默认 120）→ 超了直接收口（end_reason=tool_budget_exhausted）。

用法：python tests/test_anti_spin_v68.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.anti_spin import (  # noqa: E402
    call_signature,
    no_progress_abort_after,
    no_progress_steps,
    same_call_limit,
    tool_budget,
)
from what.config import Config  # noqa: E402
from what.loop import Agent  # noqa: E402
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


def pairing_ok(agent: Agent) -> bool:
    want = set()
    for msg in agent.messages:
        if msg.get("role") == "assistant":
            for call in msg.get("tool_calls") or []:
                want.add(call.get("id"))
    got = {m.get("tool_call_id") for m in agent.messages if m.get("role") == "tool"}
    return want == got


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


def run_with_env(env: dict[str, str], fn):
    old = {key: os.environ.get(key) for key in env}
    try:
        for key, value in env.items():
            os.environ[key] = value
        return fn()
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_antispin_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello world\n", encoding="utf-8")
    (tmp / "b.txt").write_text("hello world\n", encoding="utf-8")  # 同内容，不同文件
    print(f"临时工作区: {tmp}")

    print("\n== 1. 参数归一化：换写法算同一条调用 ==")
    ws = str(tmp)
    variants = [
        {"path": "a.txt"},
        {"path": "./a.txt"},
        {"path": ".\\a.txt"},
        {"path": '"a.txt"'},
        {"path": " A.TXT "},
        {"path": f"{ws}\\a.txt"},
    ]
    sigs = {call_signature("read_file", json.dumps(v, ensure_ascii=False), ws) for v in variants}
    check("6 种写法归一为 1 个签名", len(sigs) == 1, f"sigs={len(sigs)}")
    sub = call_signature("read_file", '{"path":"sub/../a.txt"}', ws)
    check("子目录回退路径等价", sub in sigs)
    check("不同文件签名不同",
          call_signature("read_file", '{"path":"a.txt"}', ws)
          != call_signature("read_file", '{"path":"b.txt"}', ws))
    check("数字/字符串参数等价",
          call_signature("read_file", '{"path":"a.txt","offset":5}', ws)
          == call_signature("read_file", '{"path":"a.txt","offset":"5"}', ws))
    check("布尔/字符串等价",
          call_signature("read_file", '{"path":"a.txt","head":true}', ws)
          == call_signature("read_file", '{"path":"a.txt","head":"true"}', ws))
    check("列表顺序无关（read_many）",
          call_signature("read_many", '{"paths":["a.txt","b.txt"]}', ws)
          == call_signature("read_many", '{"paths":["b.txt","./a.txt"]}', ws))
    check("run_shell 空白归一",
          call_signature("run_shell", '{"command":"Get-ChildItem   ."}', ws)
          == call_signature("run_shell", '{"command":"Get-ChildItem ."}', ws))
    check("不同命令仍不同",
          call_signature("run_shell", '{"command":"Get-ChildItem ."}', ws)
          != call_signature("run_shell", '{"command":"Get-Date"}', ws))
    check("阈值读取默认值", same_call_limit() == 3 and no_progress_steps() == 4
          and no_progress_abort_after() == 2 and tool_budget() == 120,
          f"{same_call_limit()}/{no_progress_steps()}/{no_progress_abort_after()}/{tool_budget()}")

    print("\n== 2. 失败调用换写法重发 → 归一化后仍算同一条失败调用，2 次后拦截并中止 ==")

    def case_fail_variants():
        script = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "missing.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "./missing.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": ".\\missing.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": '"missing.txt"'}}]},
            {"content": "我放弃"},
        ]
        agent = make_agent(tmp, script)
        answer = agent.run_turn("读不存在的文件")
        return agent, answer

    agent, answer = case_fail_variants()
    outputs = tool_messages(agent)
    real_errors = [i for i in outputs if "找不到文件" in i and "本次不再执行" not in i]
    blocked = [i for i in outputs if "本次不再执行" in i]
    check("真实失败只有 2 次（换写法没有绕过）", len(real_errors) == 2, f"real={len(real_errors)}")
    check("拦截 2 条", len(blocked) == 2, f"blocked={len(blocked)}")
    check("中止原因 repeated_tool_failure", agent._end_reason == "repeated_tool_failure",
          str(agent._end_reason))
    check("中止说明给用户可读原因", "任务中止" in answer and "missing.txt" in answer, answer[:80])
    check("历史配对完整", pairing_ok(agent))

    print("\n== 3. 成功调用换写法重发 → 走复用逻辑，不重复执行，复用两次后中止 ==")

    def case_dup_variants():
        script = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "./a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": '".\\A.TXT"'}}]},
            {"content": "够了"},
        ]
        agent = make_agent(tmp, script)
        answer = agent.run_turn("读 a.txt")
        return agent, answer

    agent, answer = case_dup_variants()
    outputs = tool_messages(agent)
    reused = [i for i in outputs if "已重复" in i or "复用" in i]
    real_reads = [i for i in outputs if "hello world" in i and "已重复" not in i]
    check("真实执行 2 次", len(real_reads) == 2, f"real={len(real_reads)}")
    check("复用消息 2 条（换写法也被识别）", len(reused) == 2, f"reused={len(reused)}")
    check("中止原因 repeated_duplicate_call", agent._end_reason == "repeated_duplicate_call",
          str(agent._end_reason))

    print("\n== 4. 同一条只读调用结果一直变（换写法）→ 执行 3 次后拦截，拦 2 次中止 ==")

    def case_same_call():
        script = [{"tool_calls": [{"name": "run_shell", "arguments": {"command": "Get-ChildItem ."}}]}
                  for _ in range(6)] + [{"content": "算了"}]
        agent = make_agent(tmp, script)
        counter = {"n": 0}

        def fake_tool(name: str, raw_args: str):
            counter["n"] += 1
            return True, f"输出第 {counter['n']} 次，内容每次不同"

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        answer = agent.run_turn("列目录")
        return agent, answer, counter

    agent, answer, counter = case_same_call()
    outputs = tool_messages(agent)
    blocked = [i for i in outputs if "已经执行过" in i or "本次不再执行" in i]
    check("真实执行 3 次（结果不同也受同一调用限制）", counter["n"] == 3, f"n={counter['n']}")
    check("拦截 2 次", len(blocked) == 2, f"blocked={len(blocked)}")
    check("中止原因 repeated_same_call", agent._end_reason == "repeated_same_call",
          str(agent._end_reason))
    check("中止说明提到换一个做法", "换" in answer or "中止" in answer, answer[:80])
    events = transcript_events(agent)
    check("有 blocked_same_call 事件", any(e.get("blocked_same_call") for e in events))
    check("有 turn_aborted_same_call 事件",
          any(e.get("type") == "turn_aborted_same_call" for e in events))

    print("\n== 5. 中间有写操作 → 计数重置，不误拦 ==")

    def case_mutation_resets():
        script = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "write_file", "arguments": {"path": "c.txt", "content": "x"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"content": "读完了"},
        ]
        agent = make_agent(tmp, script)
        agent.run_turn("读文件、写文件、再读")
        return agent

    agent = run_with_env({"DSAGENT_NO_DUP_BREAKER": "1"}, case_mutation_resets)
    outputs = tool_messages(agent)
    check("写操作后重复读不被误拦", not any("已经执行过" in i for i in outputs),
          f"blocked={[i[:40] for i in outputs if '已经执行过' in i]}")
    check("end_reason 不是 same_call", agent._end_reason != "repeated_same_call",
          str(agent._end_reason))
    check("写文件真实生效", (tmp / "c.txt").read_text(encoding="utf-8") == "x")

    print("\n== 6. 同一步里同一调用重复出现 → 只执行第一次，其余复用结果、不中止 ==")

    def case_in_step():
        script = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}},
                            {"name": "read_file", "arguments": {"path": "./a.txt"}},
                            {"name": "read_file", "arguments": {"path": '"./A.TXT"'}}]},
            {"content": "读到了 hello world"},
        ]
        agent = make_agent(tmp, script)
        counter = {"n": 0}
        original = agent._run_one_tool

        def counting_tool(name: str, raw_args: str):
            counter["n"] += 1
            return original(name, raw_args)

        agent._run_one_tool = counting_tool  # type: ignore[assignment]
        answer = agent.run_turn("读 a.txt")
        return agent, answer, counter

    agent, answer, counter = case_in_step()
    outputs = tool_messages(agent)
    real = [i for i in outputs if "hello world" in i]
    check("同一步只真实执行 1 次", counter["n"] == 1, f"exec={counter['n']}")
    check("3 条工具消息都有结果（重复调用复用第一次结果）", len(real) == 3, f"got={len(real)}")
    check("不因此中止整轮", agent._end_reason in (None, "") or "abort" not in str(agent._end_reason),
          str(agent._end_reason))
    check("最终回答正常", "hello world" in answer, answer[:60])
    check("历史配对完整", pairing_ok(agent))
    events = transcript_events(agent)
    check("有 blocked_duplicate_in_step 事件",
          any(e.get("blocked_duplicate_in_step") for e in events))

    print("\n== 7. 无信息增量：不同调用一直返回相同内容 → 先提醒，再中止 ==")

    def case_no_progress():
        script = [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "b.txt"}}]},
            {"tool_calls": [{"name": "grep", "arguments": {"pattern": "hello", "path": "a.txt"}}]},
            {"tool_calls": [{"name": "grep", "arguments": {"pattern": "hello", "path": "b.txt"}}]},
            {"tool_calls": [{"name": "list_files", "arguments": {"path": "."}}]},
            {"content": "（不该走到这里）"},
        ]
        agent = make_agent(tmp, script)

        def fake_tool(name: str, raw_args: str):
            return True, "完全一样的内容"  # 无论哪个调用，结果都相同

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        answer = agent.run_turn("到处查但没有新信息")
        return agent, answer

    agent, answer = run_with_env(
        {"DSAGENT_NO_PROGRESS_STEPS": "2", "DSAGENT_NO_PROGRESS_ABORT_AFTER": "1"},
        case_no_progress,
    )
    all_text = "\n".join(str(m.get("content", "")) for m in agent.messages)
    nudges = "没有获得新信息" in all_text or "没有新信息" in all_text
    check("先给出无进展提醒", nudges, f"len={len(all_text)}")
    check("最终中止 stalled_no_progress", agent._end_reason == "stalled_no_progress",
          str(agent._end_reason))
    check("给用户卡点说明与已获得信息", "任务中止" in answer and "没有" in answer, answer[:80])
    events = transcript_events(agent)
    check("有 no_progress 相关事件",
          any("no_progress" in str(e.get("type", "")) or e.get("no_progress_nudge")
              for e in events))

    print("\n== 8. 结果一直在变 → 不算无进展 ==")

    def case_progress():
        script = [{"tool_calls": [{"name": "read_file", "arguments": {"path": f"f{i}.txt"}}]}
                  for i in range(6)] + [{"content": "有进展"}]
        agent = make_agent(tmp, script)
        counter = {"n": 0}

        def fake_tool(name: str, raw_args: str):
            counter["n"] += 1
            return True, f"新内容 {counter['n']}"

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        answer = agent.run_turn("每次读到不同内容")
        return agent, answer

    agent, answer = run_with_env(
        {"DSAGENT_NO_PROGRESS_STEPS": "2", "DSAGENT_NO_PROGRESS_ABORT_AFTER": "1"},
        case_progress,
    )
    check("有进展不被判 stalled", agent._end_reason != "stalled_no_progress",
          str(agent._end_reason))
    check("正常给出回答", "有进展" in answer, answer[:40])

    print("\n== 9. 逃生开关 ==")

    def case_no_same_off():
        script = [{"tool_calls": [{"name": "run_shell", "arguments": {"command": "Get-Date"}}]}
                  for _ in range(5)] + [{"content": "好了"}]
        agent = make_agent(tmp, script)
        counter = {"n": 0}

        def fake_tool(name: str, raw_args: str):
            counter["n"] += 1
            return True, f"第 {counter['n']} 次"

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        agent.run_turn("重复命令")
        return agent, counter

    _, counter = run_with_env(
        {"DSAGENT_NO_SAME_CALL_BREAKER": "1", "DSAGENT_NO_DUP_BREAKER": "1"}, case_no_same_off
    )
    check("关闭后 5 次都真实执行", counter["n"] == 5, f"n={counter['n']}")

    print("\n== 10. 每轮工具调用预算 → 超限收口 ==")

    def case_budget():
        script = [{"tool_calls": [{"name": "read_file", "arguments": {"path": f"x{i}.txt"}}]}
                  for i in range(10)] + [{"content": "收口"}]
        agent = make_agent(tmp, script)
        agent.run_turn("一直读")
        return agent

    agent = run_with_env({"DSAGENT_MAX_TOOL_CALLS": "4"}, case_budget)
    check("预算超限中止", agent._end_reason == "tool_budget_exhausted", str(agent._end_reason))
    events = transcript_events(agent)
    check("有 tool_budget_exhausted 事件",
          any(e.get("type") == "turn_aborted_budget" for e in events))

    print("\n== 11. 普通问答不受影响 ==")
    agent = make_agent(tmp, [{"content": "你好，直接回答"}])
    answer = agent.run_turn("打个招呼")
    check("普通回答正常", "你好" in answer)
    check("没有误触发熔断/中止",
          agent._end_reason not in ("repeated_same_call", "stalled_no_progress",
                                    "tool_budget_exhausted", "repeated_tool_failure"),
          str(agent._end_reason))

    print("\n== 12. 单轮超时（对齐 nengyong-bot taskTimeoutMinutes）==")

    def case_timeout():
        import time as _time

        script = [{"tool_calls": [{"name": "read_file", "arguments": {"path": f"t{i}.txt"}}]}
                  for i in range(6)] + [{"content": "收口"}]
        agent = make_agent(tmp, script)

        def slow_tool(name: str, raw_args: str):
            _time.sleep(1.2)
            return True, f"新内容 {raw_args}"

        agent._run_one_tool = slow_tool  # type: ignore[assignment]
        agent.run_turn("连续读文件（每次很慢）")
        return agent

    agent = run_with_env({"DSAGENT_TURN_TIMEOUT_MINUTES": "0.05"}, case_timeout)
    check("超时中止 turn_timeout", agent._end_reason == "turn_timeout", str(agent._end_reason))
    events = transcript_events(agent)
    check("有 turn_aborted_timeout 事件",
          any(e.get("type") == "turn_aborted_timeout" for e in events))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
