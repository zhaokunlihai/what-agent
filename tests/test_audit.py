"""审计日志测试：记录内容、脱敏、开关、性能。

用法：python tests/test_audit.py
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.audit import AuditLog  # noqa: E402
from dsagent.config import Config, load_config  # noqa: E402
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
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "完成"}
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


def read_events(path: pathlib.Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_audit_"))
    sess.set_sessions_dir(tmp / ".sessions")
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")

    print("\n== 1. AuditLog 基础 ==")
    audit = AuditLog(tmp, enabled=True)
    audit.record("test_event", note="hello", n=1)
    audit.flush()
    events = read_events(tmp / "audit.jsonl")
    check("写入事件", len(events) == 1 and events[0]["event"] == "test_event", str(events[:1]))
    check("字段保留", events[0]["note"] == "hello" and events[0]["n"] == 1)

    audit.record("secret_event", key="sk-abcdef1234567890SECRET",
                 url="http://user:pass@host/v1")
    audit.flush()
    text = (tmp / "audit.jsonl").read_text(encoding="utf-8")
    check("审计脱敏 api key", "sk-abcdef1234567890SECRET" not in text, text[-100:])
    check("审计脱敏 URL 账号密码", "user:pass@" not in text)

    disabled = AuditLog(tmp / "disabled", enabled=False)
    disabled.record("x")
    disabled.flush()
    check("关闭后不写文件", not (tmp / "disabled" / "audit.jsonl").exists())

    print("\n== 2. Agent 回合自动记账 ==")
    llm = ScriptLLM([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"tool_calls": [{"name": "write_file",
                         "arguments": {"path": "out.txt", "content": "写入内容"}}]},
        {"content": "都完成了"},
    ])
    cfg = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=5, auto_advance=0,
    )
    agent = Agent(cfg, UI(color=False), llm=llm)
    agent.run_turn("读文件再写文件")
    events = read_events(tmp / "audit.jsonl")
    names = [event["event"] for event in events]
    check("记录 turn_start", "turn_start" in names, str(names))
    check("记录 tool_call", names.count("tool_call") >= 2, str(names))
    check("记录 file_write", "file_write" in names, str(names))
    check("记录 turn_end", "turn_end" in names, str(names))
    turn_end = next(event for event in events if event["event"] == "turn_end")
    check("turn_end 含结束原因", turn_end.get("end_reason") == "completed", str(turn_end))
    tool_event = next(event for event in events if event["event"] == "tool_call")
    check("tool_call 含工具与结果", tool_event.get("tool") == "read_file"
          and "ok" in tool_event, str(tool_event)[:100])

    print("\n== 3. shell 命令单独记账 ==")
    tmp2 = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_audit2_"))
    sess.set_sessions_dir(tmp2 / ".sessions")
    llm2 = ScriptLLM([
        {"tool_calls": [{"name": "run_shell", "arguments": {"command": "echo hi"}}]},
        {"content": "完成"},
    ])
    cfg2 = Config(workspace=tmp2, api_key="test", auto_approve=True,
                  compact_enabled=False, parallel_reads=False, max_steps=4)
    agent2 = Agent(cfg2, UI(color=False), llm=llm2)
    agent2.run_turn("跑个命令")
    events2 = read_events(tmp2 / "audit.jsonl")
    shell = [event for event in events2 if event["event"] == "shell_command"]
    check("记录 shell_command", bool(shell) and "echo hi" in shell[0].get("command", ""),
          str(shell[:1]))

    print("\n== 4. 关闭审计 ==")
    cfg3 = Config(workspace=tmp / "noaudit", api_key="test", audit_enabled=False,
                  compact_enabled=False, parallel_reads=False, max_steps=3)
    agent3 = Agent(cfg3, UI(color=False), llm=ScriptLLM([{"content": "ok"}]))
    agent3.run_turn("你好")
    check("关闭后不产生 audit.jsonl", not (tmp / "noaudit" / "audit.jsonl").exists())

    print("\n== 5. 环境变量开关 ==")
    code = ("import sys; sys.path.insert(0, r'%s'); from dsagent.config import load_config;"
            "c=load_config(workspace=r'%s'); print(c.audit_enabled)" % (ROOT, tmp))
    full = dict(os.environ)
    full.update({"DEEPSEEK_API_KEY": "x", "DSAGENT_NO_AUDIT": "1"})
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env=full, timeout=60)
    check("DSAGENT_NO_AUDIT=1 关闭", proc.stdout.strip().endswith("False"),
          proc.stdout.strip()[-20:])

    print("\n== 6. 性能：500 条记录 ==")
    audit2 = AuditLog(tmp / "perf", enabled=True)
    started = time.monotonic()
    for index in range(500):
        audit2.record("perf", index=index, note="x" * 100)
    audit2.flush()
    elapsed = time.monotonic() - started
    check("500 条 < 0.5s（约 0.1ms/条量级）", elapsed < 0.5, f"{elapsed * 1000:.0f}ms")
    check("确实写入了 500 条", len(read_events(tmp / "perf" / "audit.jsonl")) == 500)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
