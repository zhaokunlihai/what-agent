"""v68 失败诊断包 + 进程治理 测试。

借鉴参考项目：
- desktop-cc-gui issue #749：失败必须带可复制诊断（命令/退出码/stderr 尾/环境）；
- desktop-cc-gui / dsh-ccgui 的进程治理：工具子进程登记 + Windows Job Object + 退出清理。

对应实现：`what/diagnostics.py`、`what/process_guard.py`、`tools.py`（run_shell 登记）、
`loop.py`（失败回灌诊断）。

用法：python tests/test_diagnostics_guard_v68.py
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

from what import process_guard, sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.diagnostics import (  # noqa: E402
    build_diagnostic,
    classify_failure,
    extract_exit_code,
    extract_stderr_tail,
    format_diagnostic,
)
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
        yield {"type": "final", "content": content, "tool_calls": calls,
               "finish_reason": "tool_calls" if calls else "stop"}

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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_diag_"))
    sess.set_sessions_dir(tmp / ".sessions")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 诊断解析：退出码 / stderr 尾 / 分类 ==")
    sample = (
        "exit code: 2\n"
        "Access is denied. 拒绝访问\n\n"
        "[stderr]\nTraceback (most recent call last):\n"
        "  File \"x.py\", line 1\nPermissionError: [Errno 13] 拒绝访问\n"
    )
    check("提取退出码", extract_exit_code(sample) == 2, str(extract_exit_code(sample)))
    tail = extract_stderr_tail(sample)
    check("提取 stderr 尾部", "PermissionError" in tail, tail[-40:])
    kind, hint = classify_failure(sample)
    check("失败分类为 permission", kind == "permission", kind)
    check("分类给中文建议", "权限" in hint, hint)
    check("找不到文件分类", classify_failure("错误：找不到文件：a.txt")[0] == "file_not_found")
    check("超时分类", classify_failure("命令执行超过 120 秒被终止")[0] == "timeout")

    print("\n== 2. 诊断包构造与可读文本 ==")
    diag = build_diagnostic(tool="run_shell", arguments='{"command":"pytest"}',
                            ok=False, result=sample, elapsed=1.5, workspace=tmp)
    check("诊断含工具/分类/退出码",
          diag["tool"] == "run_shell" and diag["kind"] == "permission"
          and diag["exit_code"] == 2, str({k: diag[k] for k in ("tool", "kind", "exit_code")}))
    check("诊断含环境（python/平台/工作区）",
          diag["env"].get("python") and diag["env"].get("platform")
          and str(tmp) in diag["env"].get("workspace", ""))
    check("诊断不含密钥字段", "api_key" not in str(diag).lower())
    text = format_diagnostic(diag)
    check("可读文本含'可直接复制反馈'/建议/stderr",
          "可直接复制反馈" in text and "建议" in text and "stderr" in text, text[:80])

    print("\n== 3. 失败回灌带诊断 + 会话事件 ==")

    def case_fail_diag():
        script = [
            {"tool_calls": [{"name": "run_shell", "arguments": {"command": "pytest"}}]},
            {"content": "命令失败了"},
        ]
        agent = make_agent(tmp, script)

        def fake_tool(name: str, raw_args: str):
            return False, sample

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        agent.run_turn("跑测试")
        return agent

    agent = case_fail_diag()
    outputs = tool_messages(agent)
    check("失败结果里带诊断块", any("可直接复制反馈" in item for item in outputs),
          outputs[0][:80] if outputs else "no-output")
    check("诊断块带退出码/建议",
          any("退出码：2" in item and "建议：" in item for item in outputs))
    events = transcript_events(agent)
    diags = [e for e in events if e.get("type") == "tool_diagnostic"]
    check("会话里有 tool_diagnostic 事件", len(diags) == 1, f"n={len(diags)}")
    check("事件里 exit_code/kind 正确",
          diags and diags[0].get("exit_code") == 2 and diags[0].get("kind") == "permission",
          str(diags[0])[:120] if diags else "")

    print("\n== 4. DSAGENT_NO_FAIL_DIAGNOSTICS=1 关闭诊断 ==")

    def case_fail_off():
        script = [
            {"tool_calls": [{"name": "run_shell", "arguments": {"command": "pytest"}}]},
            {"content": "好吧"},
        ]
        agent = make_agent(tmp, script)

        def fake_tool(name: str, raw_args: str):
            return False, sample

        agent._run_one_tool = fake_tool  # type: ignore[assignment]
        agent.run_turn("跑测试")
        return agent

    agent = run_with_env({"DSAGENT_NO_FAIL_DIAGNOSTICS": "1"}, case_fail_off)
    outputs = tool_messages(agent)
    check("关闭后失败结果不带诊断块", not any("可直接复制反馈" in item for item in outputs))
    check("关闭后不记 tool_diagnostic 事件",
          not any(e.get("type") == "tool_diagnostic" for e in transcript_events(agent)))

    print("\n== 5. 进程登记表：登记/注销/清理 ==")
    process_guard.reset_for_tests()
    sleeping = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        process_guard.register(sleeping)
        check("登记后 active_count=1", process_guard.active_count() == 1,
              str(process_guard.active_pids()))
        check("active_pids 含该进程", sleeping.pid in process_guard.active_pids())
        process_guard.unregister(sleeping)
        check("注销后 active_count=0", process_guard.active_count() == 0)
        process_guard.register(sleeping)
        killed = process_guard.kill_all(timeout=3)
        time.sleep(0.5)
        check("kill_all 能结束登记进程", killed == 1 and sleeping.poll() is not None,
              f"killed={killed} poll={sleeping.poll()}")
        check("kill_all 后登记表清空", process_guard.active_count() == 0)
    finally:
        if sleeping.poll() is None:
            sleeping.kill()
    if os.name == "nt":
        check("Windows 下创建了 kill-on-close Job Object", process_guard.job_handle() > 0,
              str(process_guard.job_handle()))
    else:
        check("非 Windows 不创建 Job（跳过）", True)

    print("\n== 6. run_shell 执行后自动注销（不留登记）==")
    process_guard.reset_for_tests()

    def case_real_shell():
        script = [
            {"tool_calls": [{"name": "run_shell",
                             "arguments": {"command": "Write-Output hello68"}}]},
            {"content": "命令跑完了"},
        ]
        agent = make_agent(tmp, script)
        agent.run_turn("执行命令")
        return agent

    agent = run_with_env({"DSAGENT_NO_FAIL_DIAGNOSTICS": "1"}, case_real_shell)
    outputs = tool_messages(agent)
    check("run_shell 真实执行成功", any("hello68" in item for item in outputs),
          outputs[0][:80] if outputs else "")
    check("跑完后进程登记表为空", process_guard.active_count() == 0,
          str(process_guard.active_pids()))

    print("\n== 7. DSAGENT_NO_PROCESS_GUARD=1 关闭登记 ==")
    process_guard.reset_for_tests()
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        run_with_env({"DSAGENT_NO_PROCESS_GUARD": "1"}, lambda: process_guard.register(proc))
        check("关闭后不登记", process_guard.active_count() == 0,
              str(process_guard.active_pids()))
    finally:
        if proc.poll() is None:
            proc.kill()

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
