"""任务清单（todo_write）+ 完成自检 测试。

用法：python tests/test_todo.py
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
from dsagent.prompt import build_system_prompt  # noqa: E402
from dsagent.tools import ToolContext, execute_tool  # noqa: E402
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
            "finish_reason": "tool_calls" if calls else "stop",
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "摘要"


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=6, auto_continue=1, auto_advance=2,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=ScriptLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_todo_"))
    sess.set_sessions_dir(tmp / ".sessions")
    ctx = ToolContext(Config(workspace=tmp, api_key="test"))

    print("\n== 1. todo_write 工具 ==")
    ok, out = execute_tool(ctx, "todo_write", {"todos": [
        {"task": "读文件", "status": "completed"},
        {"task": "写摘要", "status": "in_progress"},
        {"task": "核对", "status": "pending"},
    ]})
    check("正常写入清单", ok and "1/3 完成" in out, out[:80])
    check("状态已保存", len(ctx.todos) == 3 and ctx.todos[1]["status"] == "in_progress",
          str(ctx.todos))
    check("提示还有未完成", "还有 2 项未完成" in out, out[-40:])

    ok, out = execute_tool(ctx, "todo_write", {"todos": [{"task": "A", "status": "done"}]})
    check("done 归一化为 completed", ok and ctx.todos[0]["status"] == "completed", out[:60])

    ok, out = execute_tool(ctx, "todo_write", {"todos": [{"task": "A", "status": "乱写"}]})
    check("非法状态被拒绝", not ok and "status" in out, out[:80])

    ok, out = execute_tool(ctx, "todo_write", {"todos": []})
    check("空清单被拒绝", not ok and "非空" in out, out[:60])

    ok, out = execute_tool(ctx, "todo_write", {"todos": ["字符串任务"]})
    check("字符串任务默认 pending", ok and ctx.todos[0]["status"] == "pending", out[:60])
    check("全部完成提示自检", "验证关键结果" in execute_tool(
        ctx, "todo_write", {"todos": [{"task": "A", "status": "completed"}]})[1])

    print("\n== 2. 系统提示包含清单 ==")
    cfg = Config(workspace=tmp, api_key="test")
    prompt = build_system_prompt(cfg, todos=[
        {"task": "读文件", "status": "completed"},
        {"task": "写摘要", "status": "in_progress"},
    ])
    check("提示里列出清单", "当前任务清单" in prompt and "✓ 读文件" in prompt, "")
    check("提示里标未完成项", "未完成" in prompt and "写摘要" in prompt, "")

    print("\n== 3. 清单未完成 → 强制继续（不依赖措辞） ==")
    llm = ScriptLLM([
        {"tool_calls": [{"name": "todo_write", "arguments": {"todos": [
            {"task": "第一步：读文件", "status": "in_progress"},
            {"task": "第二步：写结果", "status": "pending"},
        ]}}], "content": "我先规划一下"},
        {"content": "我先规划好了"},  # 想结束，但清单未完成
        {"tool_calls": [{"name": "todo_write", "arguments": {"todos": [
            {"task": "第一步：读文件", "status": "completed"},
            {"task": "第二步：写结果", "status": "completed"},
        ]}}], "content": "两步都做完了"},
        {"content": "完成：已读取并写入结果"},
    ])
    agent = make_agent(tmp, [])
    agent.llm = llm
    answer = agent.run_turn("做两步任务")
    check("强制推进后拿到完成答案", "完成" in answer, answer)
    check("自动推进次数 ≥1", agent.last_turn_stats.get("auto_advance", 0) >= 1,
          str(agent.last_turn_stats.get("auto_advance")))
    check("清单全部完成", all(item["status"] == "completed" for item in agent.ctx.todos),
          str(agent.ctx.todos))
    check("结束原因 completed", agent.last_turn_stats.get("end_reason") == "completed",
          str(agent.last_turn_stats.get("end_reason")))
    reminders = [m for m in agent.messages
                 if m.get("role") == "user" and isinstance(m.get("content"), str)
                 and "任务清单还有未完成项" in m["content"]]
    check("注入了清单未完成提醒", len(reminders) == 1, str(len(reminders)))

    print("\n== 4. 推进次数用完 → todo_pending ==")
    llm2 = ScriptLLM([
        {"tool_calls": [{"name": "todo_write", "arguments": {"todos": [
            {"task": "永远做不完", "status": "pending"}]}}]},
        {"content": "我先这样"},
        {"content": "还是先这样"},
    ])
    agent2 = make_agent(tmp, [], auto_advance=1)
    agent2.llm = llm2
    agent2.run_turn("做个任务")
    check("结束原因为 todo_pending",
          agent2.last_turn_stats.get("end_reason") == "todo_pending",
          str(agent2.last_turn_stats.get("end_reason")))
    check("统计里记录未完成数", agent2.last_turn_stats.get("todos_pending") == 1,
          str(agent2.last_turn_stats.get("todos_pending")))

    print("\n== 5. 新回合清掉已完成的旧清单 ==")
    agent3 = make_agent(tmp, [{"content": "新任务完成"}])
    agent3.ctx.todos = [
        {"task": "旧1", "status": "completed"},
        {"task": "旧2", "status": "completed"},
    ]
    agent3.run_turn("新任务")
    check("旧清单已清空", agent3.ctx.todos == [], str(agent3.ctx.todos))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
