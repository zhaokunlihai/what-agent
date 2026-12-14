"""v69 测试：任务断点续跑（checkpoint/resume）。

覆盖：
- save_turn 未完成落盘、完成任务自动删除、非法 id 安全；
- resume_note 内容包含目标/待办/结论；
- 真实 Agent + 假模型：跑到 max_steps 自动生成断点 → 恢复会话后继续跑到完成 → 断点被清除。

用法：python tests/test_checkpoint_v69.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import checkpoint  # noqa: E402
from what import sessions as sess  # noqa: E402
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
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        step = self.script.pop(0) if self.script else {"content": "（脚本用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = [
            {"id": f"call_{index}", "name": call["name"],
             "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False)}
            for index, call in enumerate(step.get("tool_calls") or [])
        ]
        yield {"type": "final", "content": content, "tool_calls": calls,
               "finish_reason": "tool_calls" if calls else "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "- 已完成：部分"


def fake_agent(tmp: pathlib.Path, end_reason: str = "max_steps",
               todos: list[dict] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        cfg=SimpleNamespace(workspace=tmp),
        session_id="20261214-120000-abcd",
        last_turn_stats={"steps": 5, "tool_calls": 3, "elapsed": 2.5,
                         "end_reason": end_reason, "end_label": "达到最大步数"},
        ctx=SimpleNamespace(todos=todos if todos is not None else [
            {"task": "读 10 个文件", "status": "completed"},
            {"task": "汇总成表格", "status": "pending"},
        ]),
        messages=[{"role": "user", "content": "把 output 里的文件汇总成表格"}],
        _turn_user_text="把 output 里的文件汇总成表格",
    )


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(workspace=tmp, api_key="test", auto_approve=True,
                   compact_enabled=False, parallel_reads=False)
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=FakeLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_cp_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")
    print(f"临时工作区: {tmp}")

    print("\n== 1. save_turn / list / load ==")
    agent = fake_agent(tmp)
    record = checkpoint.save_turn(agent, "已完成 3 个文件，剩下 7 个待汇总")
    check("未完成回合生成断点", record is not None and record["id"] == agent.session_id)
    path = tmp / "output" / "checkpoints" / f"{agent.session_id}.json"
    check("断点落盘到 output/checkpoints", path.is_file(), str(path))
    items = checkpoint.list_checkpoints(tmp)
    check("列表能读到断点", len(items) == 1 and items[0]["id"] == agent.session_id)
    loaded = checkpoint.load_checkpoint(tmp, agent.session_id)
    check("断点字段完整（目标/结束原因/待办/结论）",
          loaded["goal"] == "把 output 里的文件汇总成表格"
          and loaded["end_reason"] == "max_steps"
          and loaded["pending_todos"] == ["汇总成表格"]
          and "已完成 3 个文件" in loaded["answer_excerpt"], str(loaded)[:120])
    note = checkpoint.resume_note(loaded)
    check("恢复摘要包含目标与待办",
          "[断点续跑]" in note and "汇总成表格" in note and "任务目标" in note, note[:80])

    print("\n== 2. 完成后自动清除 ==")
    done_agent = fake_agent(tmp, end_reason="completed", todos=[
        {"task": "读 10 个文件", "status": "completed"},
    ])
    result = checkpoint.save_turn(done_agent, "全部完成")
    check("完成回合不写断点并删除旧存档", result is None and not path.is_file())

    print("\n== 3. 非法 id 安全 ==")
    check("delete 非法 id 返回 False", checkpoint.delete_checkpoint(tmp, "../etc/passwd") is False)
    check("load 非法 id 返回 None", checkpoint.load_checkpoint(tmp, "../../x") is None)

    print("\n== 4. 真实 Agent：跑飞 → 断点 → 恢复续跑 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "先读到了文件内容。"},
    ], max_steps=1, auto_continue=0, auto_advance=0)
    answer = agent.run_turn("读 a.txt 然后汇报")
    session_id = agent.session_id
    cp_path = tmp / "output" / "checkpoints" / f"{session_id}.json"
    check("步数用完 end_reason=max_steps", agent.last_turn_stats["end_reason"] == "max_steps",
          str(agent.last_turn_stats["end_reason"]))
    check("真实主循环自动生成断点", cp_path.is_file(), str(cp_path))
    saved = checkpoint.load_checkpoint(tmp, session_id)
    check("断点记录了目标", "读 a.txt" in (saved or {}).get("goal", ""), str(saved.get("goal"))[:60])
    check("回答里带续跑步提示", "自动接力" in answer or "最大步数" in answer)

    # 模拟服务重启：从磁盘恢复会话，用断点摘要继续
    data = sess.load(session_id)
    agent2 = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "已按断点继续完成：文件内容是 hello。"},
    ], max_steps=5)
    agent2.load_state(data)
    resume_answer = agent2.run_turn(checkpoint.resume_note(saved))
    check("恢复后能继续执行并完成", "hello" in resume_answer, resume_answer[:60])
    check("完成后断点被清除", not cp_path.is_file())
    check("新会话仍是同一会话", agent2.session_id == session_id)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
