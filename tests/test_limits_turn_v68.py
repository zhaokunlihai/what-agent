"""v68 架构改动测试：集中限额（limits）+ 统一回合终态（turn_end）。

借鉴参考项目：
- nengyong-bot `shared/limits.ts`：一个 Bot 的全部限额集中成 schema + 默认值，调参只改一处；
- desktop-cc-gui：统一事件信封 + 终态可判定（"这轮为什么停"）。
对应实现：`what/limits.py`、`what/turn_end.py`，并接到 `loop.py` / `webapp.py`。

用法：python tests/test_limits_turn_v68.py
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
from what.config import Config  # noqa: E402
from what.loop import Agent, _dup_call_limit, _max_traversal_calls, _repeat_fail_limit  # noqa: E402
from what.limits import Limits, limits_summary, load_limits  # noqa: E402
from what.turn_end import END_REASON_LABELS, end_reason_label, is_abnormal, turn_end_event  # noqa: E402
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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_limits_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 集中限额：默认值 ==")
    limits = run_with_env(
        {key: "" for key in ("DSAGENT_MAX_STEPS", "DSAGENT_SAME_CALL_LIMIT",
                             "DSAGENT_NO_PROGRESS_STEPS", "DSAGENT_MAX_TOOL_CALLS")},
        load_limits,
    )
    # 环境变量为空字符串时视为未设置（_env_int 处理 "" → default）
    check("默认步数 60", limits.max_steps == 60, str(limits.max_steps))
    check("默认同一调用 3", limits.same_call_limit == 3, str(limits.same_call_limit))
    check("默认无进展 4/+2", limits.no_progress_steps == 4
          and limits.no_progress_abort_after == 2,
          f"{limits.no_progress_steps}/{limits.no_progress_abort_after}")
    check("默认预算 120", limits.max_tool_calls == 120, str(limits.max_tool_calls))
    check("默认单轮超时 15 分钟", limits.turn_timeout_minutes == 15.0,
          str(limits.turn_timeout_minutes))
    check("describe 可读摘要", "same_call=" in limits.describe() and "turn_timeout=" in limits.describe(),
          limits.describe()[:60])

    print("\n== 2. 集中限额：clamp 与开关 ==")

    def _limit_case():
        return load_limits()

    clamped = run_with_env(
        {"DSAGENT_SAME_CALL_LIMIT": "99", "DSAGENT_NO_PROGRESS_STEPS": "-3",
         "DSAGENT_MAX_TOOL_CALLS": "99999"},
        _limit_case,
    )
    check("上限 clamp：same_call 99→10", clamped.same_call_limit == 10, str(clamped.same_call_limit))
    check("负数 clamp：no_progress →0", clamped.no_progress_steps == 0,
          str(clamped.no_progress_steps))
    check("上限 clamp：tool_budget 99999→2000", clamped.max_tool_calls == 2000,
          str(clamped.max_tool_calls))

    disabled = run_with_env(
        {"DSAGENT_NO_REPEAT_BREAKER": "1", "DSAGENT_NO_DUP_BREAKER": "1",
         "DSAGENT_NO_SAME_CALL_BREAKER": "1", "DSAGENT_NO_PROGRESS_BREAKER": "1",
         "DSAGENT_NO_TOOL_BUDGET": "1", "DSAGENT_NO_TURN_TIMEOUT": "1"},
        lambda: (
            load_limits().effective_tool_fail_limit(),
            load_limits().effective_dup_call_limit(),
            load_limits().effective_same_call_limit(),
            load_limits().effective_no_progress_steps(),
            load_limits().effective_max_tool_calls(),
            load_limits().effective_turn_timeout_minutes(),
        ),
    )
    check("开关关闭后生效值全为 0", disabled == (0, 0, 0, 0, 0, 0.0), str(disabled))
    check("loop 侧旧入口走 limits（关闭后为 0）",
          run_with_env({"DSAGENT_NO_REPEAT_BREAKER": "1"}, _repeat_fail_limit) == 0)
    check("loop 侧 dup 入口走 limits", run_with_env({"DSAGENT_NO_DUP_BREAKER": "1"},
                                                _dup_call_limit) == 0)
    check("loop 侧 traversal 入口走 limits",
          run_with_env({"DSAGENT_MAX_TRAVERSAL_CALLS": "0"}, _max_traversal_calls) == 0)

    print("\n== 3. cfg 覆盖（CLI 参数优先）==")
    cfg = Config(workspace=tmp, api_key="t", auto_approve=True, compact_enabled=False,
                 parallel_reads=False, max_steps=7, auto_continue=1, auto_advance=2)
    merged = load_limits(cfg)
    check("cfg.max_steps 覆盖环境默认", merged.max_steps == 7, str(merged.max_steps))
    check("cfg.auto_continue 覆盖", merged.auto_continue == 1, str(merged.auto_continue))
    check("cfg 未提供的字段仍用 env 默认", merged.same_call_limit == 3)
    check("limits_summary 返回字符串", limits_summary(cfg).startswith("steps="))

    print("\n== 4. 统一回合终态：正常完成 ==")
    agent = make_agent(tmp, [{"content": "你好"}])
    answer = agent.run_turn("打招呼")
    stats = agent.last_turn_stats
    check("last_turn_stats 带 end_reason=completed", stats.get("end_reason") == "completed",
          str(stats.get("end_reason")))
    check("last_turn_stats 带中文 end_label", stats.get("end_label") == END_REASON_LABELS["completed"],
          str(stats.get("end_label")))
    check("正常完成不算异常", stats.get("end_abnormal") is False)
    events = transcript_events(agent)
    turn_ends = [e for e in events if e.get("type") == "turn_end"]
    check("会话里有 turn_end 事件", len(turn_ends) == 1, f"n={len(turn_ends)}")
    event = turn_ends[0] if turn_ends else {}
    check("turn_end 有 reason/label/stats/ts",
          event.get("reason") == "completed" and event.get("label") == "正常完成"
          and isinstance(event.get("stats"), dict) and isinstance(event.get("ts"), (int, float)),
          str(event)[:120])
    check("turn_end.stats 含步数/耗时", "steps" in event.get("stats", {})
          and "elapsed" in event.get("stats", {}))
    check("正常完成不带 continue_hint", "hint" not in event or not event.get("hint"))
    check("回答正常", "你好" in answer, answer[:40])

    print("\n== 5. 统一回合终态：系统收口（同一调用熔断）==")

    def case_abort():
        script = [{"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
                  for _ in range(6)] + [{"content": "算了"}]
        agent = make_agent(tmp, script)
        counter = {"n": 0}

        def fake_tool(name: str, raw_args: str):
            counter["n"] += 1
            return True, f"第 {counter['n']} 次"

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        agent.run_turn("重复读")
        return agent

    agent = run_with_env({"DSAGENT_NO_DUP_BREAKER": "1"}, case_abort)
    stats = agent.last_turn_stats
    check("中止后 end_reason=repeated_same_call",
          stats.get("end_reason") == "repeated_same_call", str(stats.get("end_reason")))
    check("中止后 end_label 是中文可读标签",
          stats.get("end_label") == "同一调用在工作区无变化时反复执行，已熔断",
          str(stats.get("end_label")))
    check("中止标记为异常回合", stats.get("end_abnormal") is True)
    events = transcript_events(agent)
    turn_ends = [e for e in events if e.get("type") == "turn_end"]
    check("有且只有一条 turn_end", len(turn_ends) == 1, f"n={len(turn_ends)}")
    event = turn_ends[0] if turn_ends else {}
    check("turn_end 带 abnormal=True 与 continue_hint",
          event.get("abnormal") is True and "hint" in event, str(event)[:140])
    check("hint 告诉用户下一步怎么继续", "换" in str(event.get("hint", "")), str(event.get("hint")))

    print("\n== 6. 统一回合终态：预算收口 ==")

    def case_budget():
        script = [{"tool_calls": [{"name": "read_file", "arguments": {"path": f"z{i}.txt"}}]}
                  for i in range(8)] + [{"content": "收口"}]
        agent = make_agent(tmp, script)
        agent.run_turn("读很多")
        return agent

    agent = run_with_env({"DSAGENT_MAX_TOOL_CALLS": "3"}, case_budget)
    check("预算收口 end_reason", agent.last_turn_stats.get("end_reason") == "tool_budget_exhausted",
          str(agent.last_turn_stats.get("end_reason")))
    check("预算收口标签可读", agent.last_turn_stats.get("end_label") == "单轮工具调用预算用完",
          str(agent.last_turn_stats.get("end_label")))
    events = transcript_events(agent)
    check("turn_end 的 reason 与 stats 一致",
          any(e.get("type") == "turn_end" and e.get("reason") == "tool_budget_exhausted"
              for e in events))

    print("\n== 7. turn_end 事件构造器 ==")
    payload = turn_end_event({"end_reason": "turn_timeout", "steps": 9, "tool_calls": 4,
                              "elapsed": 901.2, "auto_continue": 1, "auto_advance": 0})
    check("构造器 reason/label/abnormal/hint",
          payload["reason"] == "turn_timeout" and payload["label"] == "单轮运行超时"
          and payload["abnormal"] is True and "hint" in payload, str(payload)[:120])
    check("未知 reason 标签退化为原值", end_reason_label("something_new") == "something_new")
    check("is_abnormal 区分正常/异常",
          is_abnormal("completed") is False and is_abnormal("max_steps") is True)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
