"""流式断流修复测试：重试 / 部分输出续写 / append_file。

用法：python tests/test_stream_fix.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile
from types import SimpleNamespace as NS

import httpx

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dsagent.llm as llm_mod  # noqa: E402
from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.llm import LLM, LLMStreamError  # noqa: E402
from dsagent.loop import Agent  # noqa: E402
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


def make_chunk(text: str | None = None, finish: str | None = None) -> NS:
    delta = NS(content=text, reasoning_content=None, tool_calls=None, model_extra=None)
    return NS(usage=None, choices=[NS(delta=delta, finish_reason=finish)])


class FakeCompletions:
    def __init__(self, actions: list[str]) -> None:
        self.actions = list(actions)
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        action = self.actions.pop(0) if self.actions else "ok"

        def gen():
            if action == "raise_before":
                raise httpx.RemoteProtocolError("peer closed connection")
            yield make_chunk("你好")
            if action == "raise_after":
                raise httpx.RemoteProtocolError("peer closed connection")
            yield make_chunk(finish="stop")

        return gen()


def make_llm(actions: list[str]) -> tuple[LLM, FakeCompletions]:
    cfg = Config(api_key="test", max_steps=5, auto_continue=2)
    llm = LLM(cfg)
    fake = FakeCompletions(actions)
    llm.client = NS(chat=NS(completions=fake))
    return llm, fake


class InterruptLLM:
    """第一次调用抛流式中断（已输出部分），第二次正常返回。"""

    def __init__(self) -> None:
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        if self.calls == 1:
            raise LLMStreamError("模拟断流", partial=True)
        yield {"type": "final", "content": "续写完成", "tool_calls": [], "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_stream_"))
    sess.set_sessions_dir(tmp / ".sessions")
    old_sleep = llm_mod.time.sleep
    llm_mod.time.sleep = lambda seconds: None  # 测试里不要真等
    try:
        print("\n== 1. 未输出任何内容时断流 → 自动重试 ==")
        llm, fake = make_llm(["raise_before", "ok"])
        events = list(llm.stream([{"role": "user", "content": "hi"}], None))
        retries = [e for e in events if e.get("type") == "retry"]
        final = [e for e in events if e.get("type") == "final"]
        check("发生了重试", len(retries) == 1 and "流式连接被中断" in retries[0]["message"],
              str(retries[:1]))
        check("重试后拿到结果", bool(final) and final[0]["content"] == "你好")
        check("共享同一个连接调用次数=2", fake.calls == 2, str(fake.calls))

        print("\n== 2. 已输出后断流 → 抛 LLMStreamError(partial) ==")
        llm, fake = make_llm(["raise_after"])
        got: list[dict] = []
        try:
            for event in llm.stream([{"role": "user", "content": "hi"}], None):
                got.append(event)
            check("应该抛异常", False)
        except LLMStreamError as exc:
            check("异常标记 partial", exc.partial is True, str(exc.partial))
            check("异常信息含中断", "中断" in str(exc), str(exc)[:60])
            check("已输出的 token 保留", any(e.get("type") == "text" for e in got))
            check("不重复请求", fake.calls == 1, str(fake.calls))

        print("\n== 3. 连续 4 次未输出即断流 → 放弃并给非 partial 错误 ==")
        llm, fake = make_llm(["raise_before"] * 4)
        try:
            list(llm.stream([{"role": "user", "content": "hi"}], None))
            check("应该抛异常", False)
        except LLMStreamError as exc:
            check("非 partial", exc.partial is False, str(exc.partial))
            check("尝试次数=4", fake.calls == 4, str(fake.calls))

        print("\n== 4. Agent 层：断流后自动续写 ==")
        cfg = Config(
            workspace=tmp, api_key="t", auto_approve=True, compact_enabled=False,
            parallel_reads=False, max_steps=5, auto_continue=2,
        )
        fake_llm = InterruptLLM()
        agent = Agent(cfg, UI(color=False), llm=fake_llm)
        answer = agent.run_turn("写个长文档")
        check("续写后拿到答案", answer == "续写完成", answer)
        check("自动续写 1 次", agent.last_turn_stats.get("auto_continue") == 1,
              str(agent.last_turn_stats.get("auto_continue")))
        reminders = [m for m in agent.messages
                     if m.get("role") == "user" and isinstance(m.get("content"), str)
                     and m["content"].startswith("[自动接力]")]
        check("注入续写提醒", len(reminders) == 1, str(len(reminders)))
        check("模型被调用 2 次", fake_llm.calls == 2, str(fake_llm.calls))

        print("\n== 5. append_file 追加（长文档分块写） ==")
        ctx = ToolContext(Config(workspace=tmp, api_key="t", allow_outside=True))
        ok, out = execute_tool(ctx, "write_file", {"path": "doc.md", "content": "# 标题\n第一块"})
        check("首块写入", ok and "doc.md" in out, out[:60])
        ok, out = execute_tool(ctx, "append_file", {"path": "doc.md", "content": "第二块"})
        check("追加成功", ok and "追加" in out, out[:60])
        content = (tmp / "doc.md").read_text(encoding="utf-8")
        check("内容顺序正确", content == "# 标题\n第一块\n第二块", repr(content))
        check("自动补换行", "\n第二块" in content)
        ok, out = execute_tool(ctx, "append_file", {"path": "new.md", "content": "从头开始"})
        check("不存在则新建", ok and (tmp / "new.md").read_text(encoding="utf-8") == "从头开始")
        check("append_file 在审批清单里", "append_file" in __import__(
            "dsagent.tools", fromlist=["NEEDS_APPROVAL"]).NEEDS_APPROVAL)
    finally:
        llm_mod.time.sleep = old_sleep

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
