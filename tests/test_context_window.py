"""上下文窗口自适应测试。

用法：python tests/test_context_window.py
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

import httpx
import openai

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.history import repair_tool_pairs  # noqa: E402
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


class ScriptLLM:
    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本用尽）"}
        if step.get("raise_overflow"):
            request = httpx.Request("POST", "http://example/v1")
            raise openai.BadRequestError(
                "This model's maximum context length is 32768 tokens. "
                "However, you requested 98000 tokens. Please reduce the length of the messages.",
                response=httpx.Response(400, request=request), body=None,
            )
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        yield {
            "type": "final",
            "content": content,
            "tool_calls": [],
            "finish_reason": "stop",
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "摘要：之前完成了若干步骤。"


def make_agent(tmp: pathlib.Path, window: int = 2000, **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        compact_at=150000, context_window=window, parallel_reads=False,
        max_steps=4, auto_continue=1, auto_advance=0,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=ScriptLLM([]))


def build_history(turns: int, chars: int = 1200) -> list[dict]:
    messages = []
    for index in range(turns):
        messages.append({"role": "user", "content": f"第{index}轮任务：" + "需求" * (chars // 2)})
        messages.append({"role": "assistant", "content": "处理中"})
    return messages


def env_config(env: dict) -> dict:
    full = dict(os.environ)
    full.update(env)
    full["DEEPSEEK_API_KEY"] = "test-key"
    code = (
        "import sys, json; sys.path.insert(0, r'%s');"
        "from dsagent.config import load_config;"
        "c=load_config(workspace=r'%s');"
        "print(json.dumps({'window': c.context_window, 'compact_at': c.compact_at}))"
        % (ROOT, tempfile.gettempdir())
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env=full, timeout=60)
    if proc.returncode != 0:
        return {"error": proc.stderr[-200:]}
    return json.loads(proc.stdout.strip().splitlines()[-1])


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_ctxwin_"))
    sess.set_sessions_dir(tmp / ".sessions")

    print("\n== 1. 窗口 → 压缩阈值推导 ==")
    data = env_config({"DSAGENT_CONTEXT_WINDOW": "32768"})
    check("窗口读取", data.get("window") == 32768, str(data))
    check("阈值按 55% 计算", data.get("compact_at") == int(32768 * 0.55), str(data))

    data2 = env_config({"DSAGENT_CONTEXT_WINDOW": "32768", "DSAGENT_COMPACT_AT": "5000"})
    check("显式 compact_at 优先", data2.get("compact_at") == 5000, str(data2))

    data3 = env_config({})
    check("默认窗口 0 / 阈值 150000",
          data3.get("window") == 0 and data3.get("compact_at") == 150000, str(data3))

    data4 = env_config({"DSAGENT_CONTEXT_WINDOW": "abc"})
    check("窗口写错不崩溃", data4.get("window") == 0 and data4.get("compact_at") == 150000,
          str(data4))

    print("\n== 2. 上下文压力百分比 ==")
    agent = make_agent(tmp, window=2000)
    agent.messages.extend(build_history(2))
    pct = agent._context_pct()
    check("压力百分比可计算", pct > 0 and abs(pct - round(100 * agent._context_pressure() / 2000, 1)) < 0.2, f"{pct}%")
    agent0 = make_agent(tmp, window=0)
    agent0.messages.extend(build_history(2))
    check("未设窗口时百分比为 0", agent0._context_pct() == 0, str(agent0._context_pct()))

    print("\n== 3. 接近窗口自动裁剪（关闭压缩也生效） ==")
    agent2 = make_agent(tmp, window=2000, compact_enabled=False)
    agent2.messages.extend(build_history(10, chars=600))
    before = len(agent2.messages)
    pressure_before = agent2._context_pressure()
    agent2._maybe_compact()
    after = len(agent2.messages)
    check("丢弃了较早轮次", after < before, f"{before} → {after}")
    check("系统提示保留", agent2.messages[0]["role"] == "system")
    check("压力下降", agent2._context_pressure() < pressure_before,
          f"{pressure_before} → {agent2._context_pressure()}")
    fixed, changed = repair_tool_pairs(agent2.messages)
    check("裁剪后配对完整", not changed, f"changed={changed}")

    print("\n== 4. 服务端报上下文超限 → 裁剪后重试 ==")
    llm = ScriptLLM([
        {"raise_overflow": True},
        {"content": "裁剪后成功"},
    ])
    agent3 = make_agent(tmp, window=2000)
    agent3.llm = llm
    agent3.messages.extend(build_history(8, chars=600))
    answer = agent3.run_turn("继续任务")
    check("超限后重试成功", answer == "裁剪后成功", answer)
    check("模型被调用 2 次", llm.calls == 2, str(llm.calls))
    check("结束原因为 completed", agent3.last_turn_stats.get("end_reason") == "completed",
          str(agent3.last_turn_stats.get("end_reason")))

    print("\n== 5. 统计里带上下文信息 ==")
    stats = agent3.last_turn_stats
    check("统计含窗口", stats.get("context_window") == 2000, str(stats.get("context_window")))
    check("统计含百分比", isinstance(stats.get("context_pct"), float), str(stats.get("context_pct")))
    session_info = agent3.session_stats()
    check("会话统计含窗口", session_info.get("context_window") == 2000)

    print("\n== 6. 窗口充足时不乱裁剪 ==")
    agent4 = make_agent(tmp, window=100000)
    agent4.messages.extend(build_history(3, chars=200))
    before4 = len(agent4.messages)
    agent4._maybe_compact()
    check("窗口充足不裁剪", len(agent4.messages) == before4, str(len(agent4.messages)))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
