"""v67 提速项 × loop.py 接线验收测试（task-4，先红后绿）。

覆盖 Lead 指定的 5 个接线点（task-4 实现后本文件必须全绿）：
1) 每轮软裁剪旧工具输出：>24 条时旧结果转占位、最近 6 条全文、仅换内容不删消息、
   tool_calls 与 tool_call_id 配对完整；
2) 写操作成功后快照缓存失效：write_file 成功 → invalidate_workspace_snapshot 被调用，
   且下一轮 system prompt 立即反映新文件（不靠等 5s TTL）；
3) 工具 schema 按需暴露：首步只给 8 个核心工具（+task/MCP），step>=2 全量；
   TASK_TOOL 与 MCP 工具始终保留；
4) 普通问答 max_tokens 预算：首步纯问答请求带 max_tokens=plain_answer_budget(cfg)，
   DSAGENT_NO_PLAIN_BUDGET=1 时还原 cfg.max_tokens，工具步恢复全量；
   （依赖 llm.stream 支持 max_tokens 透传，llm.py 由 params 负责）
5) DSAGENT_SNAPSHOT_TTL=0 时禁用快照缓存：每轮重新扫描，下一轮立即看到新文件。

本文件由 tests/test_loop.py 的 FakeLLM 模式驱动，不联网、不花钱。
当前（task-4 接线前）预期为红；接线完成后应为 PASS=N FAIL=0。

用法：python tests/test_speed_loop_v67.py
"""

from __future__ import annotations

import inspect
import json
import os
import pathlib
import sys
import tempfile
from contextlib import contextmanager

# Windows 控制台默认 GBK，打印 ✓/中文断言名会崩；统一成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import context as context_mod  # noqa: E402
from what import loop as loop_mod  # noqa: E402
from what import tools as tools_mod  # noqa: E402
from what.config import Config  # noqa: E402
from what.context import reset_snapshot_cache, snapshot_cache_stats  # noqa: E402
from what.llm import LLM  # noqa: E402
from what.loop import Agent  # noqa: E402
from what.speed import CORE_TOOL_NAMES, plain_answer_budget  # noqa: E402
from what.ui import UI  # noqa: E402

PASS = 0
FAIL = 0
_SENTINEL = object()


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


@contextmanager
def env_vars(**values):
    saved = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


# ---------------------------------------------------------------- Fake 模型
class FakeLLM:
    """按脚本回放模型行为，并记录每次请求的 messages/tools/额外参数。

    脚本项：{"content": str, "tool_calls": [{"name": ..., "arguments": {...}}]}
    """

    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        self.calls = 0
        self.requests: list[dict] = []

    def stream(self, messages, tools=None, **kwargs):
        self.calls += 1
        self.requests.append(
            {
                "messages": [dict(message) for message in messages],
                "tools": list(tools or []),
                "kwargs": dict(kwargs),
            }
        )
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
        parallel_reads=False,   # 单测里串行，便于断言顺序
        auto_advance=0,         # 不要自动推进，脚本回放要确定
        auto_continue=0,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=FakeLLM(script))


def schema_names(schemas: list[dict]) -> list[str]:
    names = []
    for schema in schemas or []:
        function = schema.get("function") or {}
        name = function.get("name") or schema.get("name") or ""
        if name:
            names.append(name)
    return names


def tool_messages(messages: list[dict]) -> list[dict]:
    return [message for message in messages if message.get("role") == "tool"]


def placeholder_count(messages: list[dict]) -> int:
    return sum(
        1
        for message in tool_messages(messages)
        if isinstance(message.get("content"), str)
        and message["content"].startswith("[早期工具输出已裁剪")
    )


def pairing_ok(messages: list[dict]) -> bool:
    call_ids = sorted(
        str(call.get("id"))
        for message in messages
        if message.get("role") == "assistant"
        for call in (message.get("tool_calls") or [])
    )
    tool_ids = sorted(
        str(message.get("tool_call_id"))
        for message in messages
        if message.get("role") == "tool"
    )
    return call_ids == tool_ids and all(
        message.get("tool_call_id") for message in messages if message.get("role") == "tool"
    )


def make_tool_history(tool_count: int = 30, content_size: int = 400) -> list[dict]:
    """每 3 条 tool 结果对应 1 个带 3 个 tool_calls 的 assistant 消息。"""
    messages: list[dict] = []
    made = 0
    batch = 0
    while made < tool_count:
        ids = [f"h_{batch}_{index}" for index in range(3)]
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": "read_file", "arguments": "{}"},
                    }
                    for call_id in ids
                ],
            }
        )
        for call_id in ids:
            body = "X" * max(1, content_size - len(call_id) - 1) + "#" + call_id
            messages.append({"role": "tool", "tool_call_id": call_id, "content": body})
            made += 1
            if made >= tool_count:
                break
        batch += 1
    return messages


class FakeMCP:
    """最小 MCP 桩：只提供 schemas()/servers/connected，供 _build_tool_schemas 用。"""

    MCP_TOOL = {
        "type": "function",
        "function": {
            "name": "mcp__fake__ping",
            "description": "fake mcp tool",
            "parameters": {"type": "object", "properties": {}},
        },
    }

    def __init__(self) -> None:
        self.servers = ["fake"]
        self.connected = {"fake": True}

    def schemas(self) -> list[dict]:
        return [dict(self.MCP_TOOL)]


# ================================================================ 1. 软裁剪
def section_trim(tmp: pathlib.Path) -> None:
    print("\n== 1. 每轮软裁剪旧工具输出（loop 接线） ==")
    ws = tmp / "trim_ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\n", encoding="utf-8")
    agent = make_agent(ws, [{"content": "好的，继续处理。"}])
    agent.messages.extend(make_tool_history(tool_count=30, content_size=400))

    agent.run_turn("继续")
    sent = agent.llm.requests[0]["messages"]
    sent_tools = tool_messages(sent)
    history_tools = tool_messages(agent.messages)
    check("发给模型的消息里旧工具结果已转占位", placeholder_count(sent) == 24,
          f"placeholders={placeholder_count(sent)}")
    check("发给模型时最近 6 条工具结果保留全文",
          sum(1 for message in sent_tools if len(message.get("content") or "") == 400) == 6,
          f"full={sum(1 for m in sent_tools if len(m.get('content') or '') == 400)}")
    check("会话历史里旧工具结果同样被占位", placeholder_count(agent.messages) == 24,
          f"placeholders={placeholder_count(agent.messages)}")
    check("只换内容不删消息（30 条工具结果仍在）", len(history_tools) == 30,
          f"tool_messages={len(history_tools)}")
    check("tool_calls 与 tool_call_id 配对完整", pairing_ok(agent.messages))
    check("占位文案包含原文长度",
          any("原 400 字" in (message.get("content") or "") for message in history_tools))


# ================================================================ 2. 快照失效
def section_snapshot_invalidate(tmp: pathlib.Path) -> None:
    print("\n== 2. 写操作成功后快照失效 + 下一轮 prompt 立即刷新 ==")
    real_invalidate = context_mod.invalidate_workspace_snapshot
    loop_orig = getattr(loop_mod, "invalidate_workspace_snapshot", _SENTINEL)
    tools_orig = getattr(tools_mod, "invalidate_workspace_snapshot", _SENTINEL)
    calls: list[str] = []

    def counting_invalidate(workspace=None):
        calls.append(str(workspace))
        return real_invalidate(workspace)

    try:
        # 无论 task-4 把失效调用接在 loop.py 还是 tools.py，这两种写法都能被计数：
        #   from .context import invalidate_workspace_snapshot  → 替换模块属性
        #   from . import context; context.invalidate_...      → 替换 context 模块属性
        context_mod.invalidate_workspace_snapshot = counting_invalidate
        setattr(loop_mod, "invalidate_workspace_snapshot", counting_invalidate)
        setattr(tools_mod, "invalidate_workspace_snapshot", counting_invalidate)

        ws = tmp / "invalidate_ws"
        ws.mkdir()
        (ws / "readme.txt").write_text("demo\n", encoding="utf-8")
        reset_snapshot_cache()
        agent = make_agent(
            ws,
            [
                {"tool_calls": [{"name": "write_file", "arguments": {
                    "path": "new_note_v67.txt", "content": "v67 写入\n"}}]},
                {"content": "写好了。"},
                {"content": "第二轮回答。"},
            ],
        )
        agent.run_turn("帮我建一个文件")
        check("write_file 成功后调用了 invalidate_workspace_snapshot", len(calls) >= 1,
              f"calls={calls}")
        check("文件确实写出来了", (ws / "new_note_v67.txt").is_file())
        check("写操作后快照缓存被清空", snapshot_cache_stats()["size"] == 0,
              str(snapshot_cache_stats()))

        agent.run_turn("随便聊两句")
        prompt = agent.messages[0]["content"]
        check("下一轮 system prompt 立即反映新文件（不等 5s TTL）",
              "new_note_v67.txt" in prompt, prompt[prompt.find("工作区快照"):][:200])
        check("快照刷新后缓存重新建立", snapshot_cache_stats()["size"] >= 1,
              str(snapshot_cache_stats()))
    finally:
        context_mod.invalidate_workspace_snapshot = real_invalidate
        for module, original in ((loop_mod, loop_orig), (tools_mod, tools_orig)):
            if original is _SENTINEL:
                try:
                    delattr(module, "invalidate_workspace_snapshot")
                except AttributeError:
                    pass
            else:
                setattr(module, "invalidate_workspace_snapshot", original)


# ================================================================ 3. schema 按需
def section_schema_select(tmp: pathlib.Path) -> None:
    print("\n== 3. 工具 schema 按需暴露（首步核心 / step>=2 全量 / task+MCP 保留） ==")
    ws = tmp / "schema_ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\n", encoding="utf-8")
    agent = Agent(
        Config(
            workspace=ws, api_key="test", auto_approve=True, compact_enabled=False,
            parallel_reads=False, auto_advance=0, auto_continue=0,
        ),
        UI(color=False),
        mcp=FakeMCP(),
        llm=FakeLLM([
            {"tool_calls": [{"name": "list_files", "arguments": {"path": "."}}]},
            {"content": "目录看完了。"},
        ]),
    )
    agent.run_turn("帮我看看目录结构")

    first_names = schema_names(agent.llm.requests[0]["tools"])
    second_names = schema_names(agent.llm.requests[1]["tools"]) if len(agent.llm.requests) > 1 else []

    check("首步只给核心工具（8 核心 + task + MCP = 10）", len(first_names) == 10,
          f"{len(first_names)}: {first_names}")
    in_first = set(first_names)
    core_in_first = [name for name in CORE_TOOL_NAMES[:8] if name in in_first]
    check("首步核心集齐全（8/8）", len(core_in_first) == 8, str(core_in_first))
    check("首步保留 TASK_TOOL", "task" in in_first)
    check("首步保留 MCP 工具", "mcp__fake__ping" in in_first)
    check("首步不暴露 PDF/Office 等按需工具",
          "read_pdf" not in in_first and "read_office" not in in_first)
    check("未明确要求并行时首步不暴露 task_parallel", "task_parallel" not in in_first)

    all_names = schema_names(agent._all_tool_schemas)
    expected_full = set(all_names) - {"task_parallel"}
    check("step>=2 扩展为全量 schema", set(second_names) == expected_full,
          f"expected {len(expected_full)} got {len(second_names)}")
    check("step>=2 含 PDF/Office 按需工具",
          "read_pdf" in second_names and "read_office" in second_names)
    check("step>=2 仍保留 TASK_TOOL 和 MCP", "task" in second_names
          and "mcp__fake__ping" in second_names)
    check("schema 名无重复", len(second_names) == len(set(second_names)), str(len(second_names)))


# ================================================================ 4. max_tokens 预算
def section_plain_budget(tmp: pathlib.Path) -> None:
    print("\n== 4. 普通问答 max_tokens 预算（首步限制 / 关闭还原） ==")
    ws = tmp / "budget_ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\n", encoding="utf-8")

    with env_vars(DSAGENT_PLAIN_MAX_TOKENS=None, DSAGENT_NO_PLAIN_BUDGET=None):
        plain = make_agent(ws, [{"content": "这是答案。"}], max_tokens=8192)
        plain.run_turn("你好，讲个笑话")
        plain_kwargs = plain.llm.requests[0]["kwargs"]
        budget = plain_answer_budget(plain.cfg)
        check("首步纯问答请求带 max_tokens 预算", plain_kwargs.get("max_tokens") == budget,
              f"kwargs={plain_kwargs} budget={budget}")
        check("预算 = min(8192, 2048) = 2048", budget == 2048, str(budget))

        tool_agent = make_agent(ws, [
            {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
            {"content": "读完了。"},
        ], max_tokens=8192)
        tool_agent.run_turn("读一下 a.txt")
        tool_kwargs = [request["kwargs"].get("max_tokens") for request in tool_agent.llm.requests]
        check("首步调用带预算（工具步首请求同样是预算）",
              tool_kwargs and tool_kwargs[0] == 2048, str(tool_kwargs))
        check("工具步（step>=2）恢复全量 cfg.max_tokens",
              len(tool_kwargs) >= 2 and tool_kwargs[1] == tool_agent.cfg.max_tokens,
              str(tool_kwargs))

    with env_vars(DSAGENT_PLAIN_MAX_TOKENS=None, DSAGENT_NO_PLAIN_BUDGET="1"):
        restored = make_agent(ws, [{"content": "这是答案。"}], max_tokens=8192)
        restored.run_turn("你好")
        restored_kwargs = restored.llm.requests[0]["kwargs"]
        check("DSAGENT_NO_PLAIN_BUDGET=1 时还原 cfg.max_tokens",
              restored_kwargs.get("max_tokens") == restored.cfg.max_tokens == 8192,
              f"kwargs={restored_kwargs}")

    stream_params = inspect.signature(LLM.stream).parameters
    check("LLM.stream 支持 max_tokens 透传（依赖 llm.py，params 负责）",
          "max_tokens" in stream_params, str(list(stream_params)))


# ================================================================ 5. TTL=0
def section_ttl_zero(tmp: pathlib.Path) -> None:
    print("\n== 5. DSAGENT_SNAPSHOT_TTL=0 时禁用快照缓存 ==")
    ws = tmp / "ttl_ws"
    ws.mkdir()
    (ws / "first.txt").write_text("first\n", encoding="utf-8")
    try:
        with env_vars(DSAGENT_SNAPSHOT_TTL="0"):
            reset_snapshot_cache()
            agent = make_agent(ws, [
                {"content": "第一轮回答。"},
                {"content": "第二轮回答。"},
            ])
            agent.run_turn("第一轮")
            (ws / "later_file_v67.txt").write_text("later\n", encoding="utf-8")
            # 故意不调用 invalidate，验证 TTL=0 时下一轮直接重新扫描
            agent.run_turn("第二轮")
            prompt = agent.messages[0]["content"]
            stats = snapshot_cache_stats()
            check("TTL=0：下一轮 prompt 立即反映新文件", "later_file_v67.txt" in prompt)
            check("TTL=0：快照缓存 0 命中", stats["hits"] == 0, str(stats))
            check("TTL=0：每轮都重新扫描（misses>=3）", stats["misses"] >= 3, str(stats))
    finally:
        reset_snapshot_cache()


# ---------------------------------------------------------------- main
def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_speed_loop_"))
    print(f"临时工作区: {tmp}")

    section_trim(tmp)
    section_snapshot_invalidate(tmp)
    section_schema_select(tmp)
    section_plain_budget(tmp)
    section_ttl_zero(tmp)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    if FAIL:
        print("\n（task-4 接线前预期为红：上面 [FAIL] 即待接线项）")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
