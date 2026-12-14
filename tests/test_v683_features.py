"""v68.3 五合一测试：决策卡 ask_user / 后台任务 task_runner / 模型降级 / 升级 manifest / Tier-0 插件。

借鉴参考项目：
- nengyong-bot `harness/agent.ts` + `tasks.ts`：聊天/执行两层分离、ask/decision cards、模型降级；
- desktop-cc-gui：Tauri updater（版本+sha256 离线升级）、插件三层信任里的 Tier-0 声明式插件。

用法：python tests/test_v683_features.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import openai  # noqa: E402

from what import sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.loop import Agent  # noqa: E402
from what.llm import LLM  # noqa: E402
from what.plugins import (  # noqa: E402
    discover_plugins,
    plugins_payload,
    validate_manifest,
)
from what.task_runner import TaskRunner, task_mode  # noqa: E402
from what.tools import execute_tool, ToolContext  # noqa: E402
from what.ui import UI  # noqa: E402
from what.updater import (  # noqa: E402
    build_manifest,
    format_report,
    verify_manifest,
    write_manifest,
)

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
    options = dict(workspace=tmp, api_key="t", auto_approve=True,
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


def pairing_ok(agent: Agent) -> bool:
    want = set()
    for msg in agent.messages:
        if msg.get("role") == "assistant":
            for call in msg.get("tool_calls") or []:
                want.add(call.get("id"))
    got = {m.get("tool_call_id") for m in agent.messages if m.get("role") == "tool"}
    return want == got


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
    return None


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_v683_"))
    sess.set_sessions_dir(tmp / ".sessions")
    print(f"临时工作区: {tmp}")

    # ================================================================ A. 决策卡
    print("\n== A1. ask_user 工具与 schema ==")
    ctx = ToolContext(Config(workspace=tmp, api_key="t", auto_approve=True,
                             compact_enabled=False, parallel_reads=False))
    ok, out = execute_tool(ctx, "ask_user", {"question": "选哪个方案？",
                                             "options": ["方案A", "方案B"]})
    check("ask_user 执行成功", ok, out[:60])
    check("写入 pending_ask（问题+选项+自定义）",
          ctx.pending_ask and ctx.pending_ask["question"] == "选哪个方案？"
          and ctx.pending_ask["options"] == ["方案A", "方案B"]
          and ctx.pending_ask["allow_custom"] is True,
          str(ctx.pending_ask)[:100])
    ctx.pending_ask = None
    ok, out = execute_tool(ctx, "ask_user", {"question": "  "})
    check("空问题被拒", not ok and "question 不能为空" in out, out[:60])

    print("\n== A2. 模型提问 → 本轮结束等待回答（决策卡）==")

    def case_ask():
        script = [
            {"tool_calls": [{"name": "ask_user",
                             "arguments": {"question": "要 A 还是 B？", "options": ["A", "B"]}}]},
            {"content": "不该走到这里"},
        ]
        agent = make_agent(tmp, script)
        answer = agent.run_turn("帮我做决定")
        return agent, answer

    agent, answer = case_ask()
    check("本轮因提问结束", agent._end_reason == "awaiting_user", str(agent._end_reason))
    check("回答就是问题文本", answer == "要 A 还是 B？", answer)
    check("pending_ask 可供前端读取",
          agent.pending_ask and agent.pending_ask["options"] == ["A", "B"])
    check("历史配对完整", pairing_ok(agent))
    events = transcript_events(agent)
    asks = [e for e in events if e.get("type") == "ask"]
    check("会话里有 ask 事件", len(asks) == 1, f"n={len(asks)}")
    check("ask 事件带问题/选项", asks and asks[0].get("question") == "要 A 还是 B？"
          and asks[0].get("options") == ["A", "B"], str(asks[0])[:100] if asks else "")
    turn_ends = [e for e in events if e.get("type") == "turn_end"]
    check("turn_end 标注 awaiting_user", turn_ends and turn_ends[-1].get("reason") == "awaiting_user"
          and "等待用户回答" in str(turn_ends[-1].get("label")),
          str(turn_ends[-1])[:100] if turn_ends else "")
    check("系统提示包含 ask_user 硬规则",
          "ask_user" in agent._system_prompt())

    print("\n== A3. 用户回答进入下一轮 → pending_ask 清空、正常完成 ==")

    def case_answer():
        script = [
            {"tool_calls": [{"name": "ask_user", "arguments": {"question": "选哪个？",
                                                               "options": ["A", "B"]}}]},
            {"content": "收到，按 A 做"},
        ]
        agent = make_agent(tmp, script)
        agent.run_turn("帮我做决定")
        agent.run_turn("A")
        return agent

    agent = case_answer()
    check("下一轮正常完成", agent._end_reason == "completed", str(agent._end_reason))
    check("pending_ask 已清空", agent.pending_ask is None, str(agent.pending_ask))

    # ================================================================ B. 后台任务
    print("\n== B1. task_mode 解析 ==")
    check("默认 chat 模式", run_with_env({"DSAGENT_TASK_MODE": ""}, task_mode) == "chat")
    check("task 模式", run_with_env({"DSAGENT_TASK_MODE": "task"}, task_mode) == "task")
    check("非法值回落 chat",
          run_with_env({"DSAGENT_TASK_MODE": "xxx"}, task_mode) == "chat")

    print("\n== B2. TaskRunner：后台执行、状态、等待 ==")
    runner = TaskRunner()
    cfg = Config(workspace=tmp, api_key="t", auto_approve=True,
                 compact_enabled=False, parallel_reads=False)
    task_id = runner.start(cfg, "后台读一下 a.txt", title="后台任务",
                           llm_factory=lambda _cfg: FakeLLM([{"content": "后台完成"}]))
    record = runner.wait(task_id, timeout=30)
    check("任务完成", record and record["status"] == "completed", str(record and record["status"]))
    check("任务结果回投", record and record["result"] == "后台完成", str(record and record["result"]))
    check("任务带步骤/工具统计", record and "steps" in record and "tool_calls" in record)
    check("任务列表可查", any(item["id"] == task_id for item in runner.list()))
    check("无运行中任务", runner.running_count() == 0)
    check("任务有独立会话 id", record and record["session_id"], str(record and record["session_id"]))

    print("\n== B3. TaskRunner：失败任务状态 ==")
    failed_id = runner.start(
        cfg, "会失败的任务",
        llm_factory=lambda _cfg: (_ for _ in ()).throw(RuntimeError("模拟后台失败")),
    )
    failed = runner.wait(failed_id, timeout=30)
    check("失败任务状态 failed", failed and failed["status"] == "failed", str(failed and failed["status"]))
    check("失败原因可读", failed and "模拟后台失败" in failed["error"],
          str(failed and failed["error"])[:80])
    runner.reset_for_tests()
    check("reset 后任务清空", runner.count() == 0)

    # ================================================================ C. 模型降级
    print("\n== C1. LLM 模型降级（DSAGENT_MODEL_FALLBACK）==")
    cfg2 = Config(workspace=tmp, api_key="t", auto_approve=True,
                  compact_enabled=False, parallel_reads=False)
    cfg2.model = "intranet-27b"
    llm = LLM(cfg2)
    llm._fallback_models = ["backup-model"]
    state = {"n": 0}

    def fake_stream_once(messages, tools, max_tokens=None):
        state["n"] += 1
        if state["n"] == 1:
            response = httpx.Response(400, request=httpx.Request("POST", "http://test"))
            raise openai.BadRequestError("model_not_found: invalid model", response=response, body=None)
        yield {"type": "final", "content": "降级成功", "tool_calls": [], "finish_reason": "stop"}

    llm._stream_once = fake_stream_once  # type: ignore[assignment]
    events = list(llm.stream([{"role": "user", "content": "hi"}], None))
    check("发生降级重试事件",
          any(event.get("type") == "retry" and "降级" in str(event.get("message")) for event in events),
          str(events)[:160])
    check("模型已切到备用", cfg2.model == "backup-model", str(cfg2.model))
    check("记录了 fallback_from", llm.fallback_from == "intranet-27b", llm.fallback_from)
    check("降级后正常拿到 final",
          any(event.get("type") == "final" and event.get("content") == "降级成功" for event in events))

    print("\n== C2. 没有备用模型时不吞错 ==")
    cfg3 = Config(workspace=tmp, api_key="t", auto_approve=True,
                  compact_enabled=False, parallel_reads=False)
    llm3 = LLM(cfg3)
    llm3._fallback_models = []

    def always_bad(messages, tools, max_tokens=None):
        response = httpx.Response(400, request=httpx.Request("POST", "http://test"))
        raise openai.BadRequestError("model_not_found: invalid model", response=response, body=None)
        yield  # pragma: no cover - 生成器形态

    llm3._stream_once = always_bad  # type: ignore[assignment]
    raised = False
    try:
        list(llm3.stream([{"role": "user", "content": "hi"}], None))
    except openai.BadRequestError:
        raised = True
    check("无备用时原样抛出 BadRequestError", raised)

    # ================================================================ D. 升级 manifest
    print("\n== D1. 离线升级包 manifest 生成/校验 ==")
    up = tmp / "pkg"
    (up / "what").mkdir(parents=True)
    (up / "what" / "a.py").write_text("print(1)\n", encoding="utf-8")
    (up / "run-web.cmd").write_text("@echo off\n", encoding="utf-8")
    (up / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (up / "output").mkdir()
    (up / "output" / "x.log").write_text("log\n", encoding="utf-8")
    manifest_path = up / "upgrade-manifest.json"
    write_manifest(up, manifest_path, version="v68")
    manifest = build_manifest(up, version="v68")
    check("manifest 记录文件数/版本", manifest["file_count"] >= 2
          and manifest["version"] == "v68", str(manifest["file_count"]))
    rels = set(manifest["files"])
    check("默认排除 .env 与 output/", ".env" not in rels
          and not any(item.startswith("output/") for item in rels), str(sorted(rels)))
    report = verify_manifest(up, manifest_path)
    check("刚生成时校验通过", report["ok"] is True, str(report)[:120])
    (up / "what" / "a.py").write_text("print(2)\n", encoding="utf-8")
    (up / "run-web.cmd").unlink()
    report = verify_manifest(up, manifest_path)
    check("改动/缺失能被发现",
          report["ok"] is False and "what/a.py" in report["changed"]
          and "run-web.cmd" in report["missing"], str(report)[:160])
    (up / "extra.txt").write_text("x", encoding="utf-8")
    report = verify_manifest(up, manifest, check_extra=True)
    check("多余文件能被发现（check_extra）", "extra.txt" in report["extra"], str(report["extra"]))
    check("可读报告含通过/未通过", "未通过" in format_report(report), format_report(report)[:60])

    # ================================================================ E. Tier-0 插件
    print("\n== E1. Tier-0 插件：发现与校验 ==")
    plugins_dir = tmp / "plugins"
    (plugins_dir / "token-meter").mkdir(parents=True)
    (plugins_dir / "token-meter" / "plugin.json").write_text(json.dumps({
        "id": "token-meter",
        "name": "Token 用量",
        "version": "1.0.0",
        "description": "显示 token 用量",
        "permissions": ["ui:statusBar"],
        "contributes": {"statusBarItems": [{"id": "tokens", "label": "Token"}]},
        "configSchema": {"type": "object", "properties": {"show": {"type": "boolean"}}},
    }, ensure_ascii=False), encoding="utf-8")
    found = discover_plugins(plugins_dir)
    check("发现插件", "token-meter" in found, str(sorted(found)))
    payload = plugins_payload(found)[0]
    check("payload 字段完整", payload["id"] == "token-meter" and payload["version"] == "1.0.0"
          and payload["configSchema"]["type"] == "object"
          and "statusBarItems" in payload["contributes"], str(payload)[:120])
    lenient = [
        ({"id": "BadId", "version": "1"}, False),
        ({"id": "ok", "version": "1", "main": "index.js"}, False),
        ({"id": "ok", "version": "1", "contributes": {"hack": []}}, False),
        ({"id": "ok", "version": "1"}, True),
    ]
    for data, expected in lenient:
        valid, error = validate_manifest(data)
        check(f"manifest 校验 {json.dumps(data, ensure_ascii=False)[:34]} → {expected}",
              valid is expected, error)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

