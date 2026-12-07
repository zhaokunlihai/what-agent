"""Agent 主循环测试：用假模型脚本驱动，不联网、不花钱。

覆盖：纯文本回合、工具调用往返、只读缓存、失败熔断、写操作、子 agent、
     手动压缩、会话恢复、非法工具参数。
用法：python tests/test_loop.py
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
    """按脚本回放模型行为。每个脚本项：{"content": str, "tool_calls": [{name, arguments}]}"""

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
        return "- 目标：测试\n- 已完成：若干步骤"


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp,
        api_key="test",
        auto_approve=True,
        compact_enabled=False,
        parallel_reads=False,  # 单测里串行，便于断言顺序
    )
    options.update(overrides)
    cfg = Config(**options)
    return Agent(cfg, UI(color=False), llm=FakeLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_loop_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello world\n", encoding="utf-8")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 纯文本回合 ==")
    agent = make_agent(tmp, [{"content": "你好，我是 dsagent。"}])
    answer = agent.run_turn("打个招呼")
    check("返回最终回答", answer == "你好，我是 dsagent。", answer)
    roles = [m["role"] for m in agent.messages]
    check("消息结构正确", roles == ["system", "user", "assistant"], str(roles))
    check("会话已落盘", sess.load(agent.session_id) is not None)
    check("token 已累计", agent.total_prompt == 100 and agent.total_completion == 10)

    print("\n== 2. 工具调用往返 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "文件里写的是 hello world。"},
    ])
    answer = agent.run_turn("看看 a.txt")
    check("模型拿到工具结果", "hello world" in answer, answer)
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    check("工具结果已回灌", len(tool_msgs) == 1 and "hello world" in tool_msgs[0]["content"])
    check("两轮模型调用", agent.llm.calls == 2, str(agent.llm.calls))

    print("\n== 3. 只读工具缓存 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [
            {"name": "read_file", "arguments": {"path": "a.txt"}},
            {"name": "read_file", "arguments": {"path": "a.txt"}},
        ]},
        {"content": "读了两遍，内容一样。"},
    ])
    agent.run_turn("重复读同一个文件")
    check("缓存只存一条", len(agent._tool_cache) == 1, str(list(agent._tool_cache)))
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    check("两次结果一致", len(tool_msgs) == 2 and tool_msgs[0]["content"] == tool_msgs[1]["content"])

    print("\n== 4. 失败熔断提醒 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "nope1.txt"}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "nope2.txt"}}]},
        {"content": "文件不存在，我做不了。"},
    ])
    agent.run_turn("读两个不存在的文件")
    reminders = [
        m for m in agent.messages
        if m.get("role") == "user" and str(m.get("content", "")).startswith("[系统提醒]")
    ]
    check("注入了熔断提醒", len(reminders) == 1, str(len(reminders)))
    check("提醒内容是换策略", "换" in str(reminders[0]["content"]) if reminders else False)

    print("\n== 5. 写操作（自动批准） ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "write_file",
                         "arguments": {"path": "out.txt", "content": "中文内容 123"}}]},
        {"content": "写好了。"},
    ])
    agent.run_turn("创建 out.txt")
    check("文件真的写出来了", (tmp / "out.txt").is_file())
    check("内容正确", (tmp / "out.txt").read_text(encoding="utf-8") == "中文内容 123")
    check("写操作后缓存清空", len(agent._tool_cache) == 0)

    print("\n== 6. 非法工具参数 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "read_file", "arguments": {"path": 123}}]},
        {"content": "参数有误，已修正。"},
    ])
    answer = agent.run_turn("用错误参数读文件")
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    check("参数错误变成工具结果回灌", bool(tool_msgs) and "错误" in tool_msgs[0]["content"], tool_msgs[0]["content"][:60])
    check("主循环没有崩", "已修正" in answer)

    print("\n== 7. 子 agent 派发 ==")
    agent = make_agent(tmp, [
        {"tool_calls": [{"name": "task",
                         "arguments": {"description": "统计文件", "prompt": "数一下目录里有几个文件"}}]},
        {"content": "子 agent 结论：目录里有 3 个文件"},
        {"content": "已收到子 agent 的结论。"},
    ])
    answer = agent.run_turn("派个 agent 统计文件")
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    check("子 agent 调用了", bool(tool_msgs) and "子任务" in tool_msgs[0]["content"])
    check("父 agent 收到结论", "3 个文件" in tool_msgs[0]["content"], tool_msgs[0]["content"][:60])
    check("父 agent 没有递归派发", agent.depth == 0)

    print("\n== 8. 手动压缩 ==")
    script = [{"content": f"收到第 {i} 条" } for i in range(1, 7)]
    agent = make_agent(tmp, script, compact_keep=4)  # 显式小保留，验证压缩逻辑（默认 12 时 6 轮不触发）
    for i in range(1, 7):
        agent.run_turn(f"第 {i} 条消息：记住 {i}")
    before = len(agent.messages)
    ok = agent.compact_now()
    after = len(agent.messages)
    check("压缩成功", ok is True)
    check("消息变少", after < before, f"{before} -> {after}")
    check("保留摘要消息", any("历史对话摘要" in str(m.get("content", "")) for m in agent.messages))
    check("系统提示还在最前", agent.messages[0]["role"] == "system")

    print("\n== 9. 会话恢复 ==")
    agent = make_agent(tmp, [{"content": "已记住：项目叫 Apollo"}])
    agent.run_turn("记住项目名")
    state = sess.load(agent.session_id)
    check("状态已保存", state is not None)
    resumed = Agent(
        Config(workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False),
        UI(color=False),
        session_state=state,
        llm=FakeLLM([{"content": "项目叫 Apollo。"}]),
    )
    check("恢复后历史还在", len(resumed.messages) >= 3, str(len(resumed.messages)))
    check("恢复后会话 ID 一致", resumed.session_id == agent.session_id)
    answer = resumed.run_turn("项目叫什么？")
    check("恢复后能继续对话", "Apollo" in answer, answer)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
