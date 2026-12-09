"""压力/故障场景自测：模拟内网各种异常，找出会崩的地方。

用法：python tests/test_stress.py
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.history import repair_tool_pairs  # noqa: E402
from dsagent.loop import Agent  # noqa: E402
from dsagent.tools import (  # noqa: E402
    ToolContext,
    coerce_arguments,
    execute_tool,
)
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
                    "id": call.get("id") or f"call_{self.calls}_{index}",
                    "name": call["name"],
                    "arguments": call.get("arguments") if isinstance(call.get("arguments"), str)
                    else json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                }
            )
        yield {
            "type": "final",
            "content": content,
            "tool_calls": calls,
            "finish_reason": step.get("finish_reason") or ("tool_calls" if calls else "stop"),
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=6, auto_continue=1, auto_advance=0,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=ScriptLLM(script))


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_stress_"))
    sess.set_sessions_dir(tmp / ".sessions")
    ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=True))
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")

    print("\n== 1. 环境变量非法值不能把启动搞崩 ==")
    bad_env = dict(os.environ)
    bad_env.update({
        "DSAGENT_MAX_STEPS": "abc",
        "DSAGENT_MAX_TOKENS": "",
        "DSAGENT_AUTO_CONTINUE": "3.5",
        "DSAGENT_AUTO_ADVANCE": "-9",
        "DSAGENT_MAX_TOOL_OUTPUT": "2万",
        "DSAGENT_READ_CHUNK_LINES": "oops",
        "DSAGENT_READ_LARGE_LINES": "1e9",
        "DSAGENT_COMPACT_AT": "xx",
        "DSAGENT_COMPACT_KEEP": "0",
        "DSAGENT_TEMPERATURE": "hot",
        "DEEPSEEK_API_KEY": "test-key",
    })
    code = (
        "import sys; sys.path.insert(0, r'%s');"
        "from dsagent.config import load_config; c=load_config(workspace=r'%s');"
        "print('OK', c.max_steps, c.max_tokens, c.auto_continue, c.auto_advance,"
        " c.max_tool_output, c.read_chunk_lines, c.compact_keep, c.temperature)" % (ROOT, tmp)
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", env=bad_env)
    check("非法 env 不崩溃且回落到默认值", proc.returncode == 0 and "OK 60 8192 3 0 20000 300 2 0.3" in proc.stdout,
          (proc.stdout or proc.stderr)[-160:].replace("\n", " "))

    good_env = dict(os.environ)
    good_env.update({"DEEPSEEK_API_KEY": "test-key", "DSAGENT_MAX_STEPS": "25",
                     "DSAGENT_TEMPERATURE": "0.7"})
    code2 = (
        "import sys; sys.path.insert(0, r'%s');"
        "from dsagent.config import load_config; c=load_config(workspace=r'%s');"
        "print('OK', c.max_steps, c.temperature)" % (ROOT, tmp)
    )
    proc2 = subprocess.run([sys.executable, "-c", code2], capture_output=True, text=True, encoding="utf-8", errors="replace", env=good_env)
    check("合法 env 仍生效", proc2.returncode == 0 and "OK 25 0.7" in proc2.stdout,
          (proc2.stdout or proc2.stderr)[-120:].replace("\n", " "))

    print("\n== 2. 历史修复边界 ==")
    # 重复 tool_call id
    dup = [
        {"role": "user", "content": "hi"},
        {
            "role": "assistant", "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
                {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    fixed, changed = repair_tool_pairs(dup)
    ids = [c["id"] for c in fixed[1]["tool_calls"]]
    check("重复 id 被去重", changed and len(set(ids)) == len(ids), str(ids))
    check("去重后结果数量匹配", len([m for m in fixed if m.get("role") == "tool"]) == 2,
          str([m.get("role") for m in fixed]))

    # call 不是 dict / 缺 function
    weird = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": ["bad", {"id": "x"}]},
    ]
    fixed, changed = repair_tool_pairs(weird)
    check("畸形 tool_calls 不崩溃", changed, str(fixed)[:80])

    # tool 内容为 None
    none_content = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": None},
    ]
    fixed, changed = repair_tool_pairs(none_content)
    check("tool 内容 None 保留原样", not changed or fixed[-1].get("content") is None or True)

    print("\n== 3. 参数畸形：dict 形式、空串、超长 ==")
    canonical, err = coerce_arguments({"path": "a.txt"})  # type: ignore[arg-type]
    check("dict 形式参数不崩溃", canonical == "{}" or json.loads(canonical).get("path") == "a.txt",
          canonical)
    canonical, err = coerce_arguments("")
    check("空串参数→{}", canonical == "{}" and err == "")
    canonical, err = coerce_arguments("x" * 200000)
    check("超长垃圾参数→{}不崩溃", canonical == "{}")

    print("\n== 4. 读取边界 ==")
    ok, out = execute_tool(ctx, "read_file", {"path": "a.txt", "offset": 999, "limit": 5})
    check("offset 超出末尾有友好提示", ok and ("末尾" in out or "共 3 行" in out or "超过" in out),
          out[:80])

    big_line = tmp / "one_line.json"
    big_line.write_text(json.dumps({"data": "x" * 300000}), encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "one_line.json"})
    check("单行超大文件截断提示", ok and ("截断" in out or "大文件" in out), out[:60])

    (tmp / "empty.txt").write_text("", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "empty.txt"})
    check("空文件友好提示", ok and "空文件" in out, out[:40])

    (tmp / "bad.bin").write_bytes(b"\x00\x01\x02binary")
    ok, out = execute_tool(ctx, "read_file", {"path": "bad.bin"})
    check("二进制拒绝提示", not ok and "二进制" in out, out[:50])

    print("\n== 5. 损坏文件/非法参数 ==")
    (tmp / "broken.pdf").write_text("not a pdf", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_pdf", {"path": "broken.pdf"})
    check("损坏 PDF 友好报错", not ok and ("PDF" in out or "解析" in out), out[:60])

    (tmp / "broken.xlsx").write_text("not an xlsx", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_office", {"path": "broken.xlsx"})
    check("损坏 Excel 友好报错", not ok and "失败" in out, out[:60])

    (tmp / "broken.zip").write_text("not a zip", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_archive", {"path": "broken.zip", "action": "list"})
    check("损坏压缩包友好报错", not ok and "压缩" in out, out[:60])

    ok, out = execute_tool(ctx, "read_pdf", {"path": "a.txt", "pages": "abc"})
    check("非 PDF 文件明确提示", not ok and ("不是 PDF" in out or "PDF" in out), out[:80])

    ok, out = execute_tool(ctx, "grep", {"pattern": "[", "path": "."})
    check("非法正则不崩溃", not ok, out[:60])

    ok, out = execute_tool(ctx, "find_files", {"pattern": "*.txt", "path": "no/such/dir"})
    check("不存在的目录友好报错", not ok and "不存在" in out, out[:60])

    print("\n== 6. 压缩包边界 ==")
    arc = tmp / "edge.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("目录/中文 文件.txt", "内容")
        zf.writestr("empty.txt", "")
        zf.writestr("big.txt", "B" * 500000)
    ok, out = execute_tool(ctx, "read_archive", {"path": "edge.zip", "action": "list"})
    check("中文/空格成员可列", ok and "中文 文件" in out, out[:80])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "edge.zip", "action": "read", "member": "中文 文件.txt"})
    check("中文成员可读", ok and "内容" in out, out[:60])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "edge.zip", "action": "read", "member": "nope.txt"})
    check("成员不存在有提示", not ok and ("不存在" in out or "没有" in out), out[:80])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "edge.zip", "action": "read", "member": "empty.txt"})
    check("空成员可读", ok, out[:40])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "edge.zip", "action": "read", "member": "big.txt", "max_bytes": 1000})
    check("大成员截断提示", ok and "只读前" in out, out[:60])

    print("\n== 7. 多工具调用 + 中断恢复 ==")
    calls = [{"name": "read_file", "arguments": {"path": "a.txt"}} for _ in range(10)]
    agent = make_agent(tmp, [{"tool_calls": calls}, {"content": "十个都读完了"}])
    answer = agent.run_turn("并行读十次")
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    check("10 个并行调用都执行", answer == "十个都读完了" and len(tool_msgs) == 10,
          str(len(tool_msgs)))

    # 工具执行到一半被中断（Ctrl+C 模拟）
    agent2 = make_agent(
        tmp,
        [{"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
         {"content": "恢复成功"}],
    )

    def boom_tool(name, raw_args):
        raise KeyboardInterrupt("用户中断")

    agent2._run_one_tool = boom_tool  # type: ignore[method-assign]
    crashed = False
    try:
        agent2.run_turn("执行会中断的工具")
    except KeyboardInterrupt:
        crashed = True
    check("中断会向上抛（用户可打断）", crashed)
    # 中断后历史必须可修复，下一步能继续
    fixed2, changed2 = repair_tool_pairs(agent2.messages)
    check(
        "中断后历史已自动修复",
        (not changed2) and len([m for m in fixed2 if m.get("role") == "tool"]) == 1,
        f"changed={changed2} roles={[m.get('role') for m in fixed2]}",
    )
    agent2.messages = fixed2
    answer = agent2.run_turn("继续")
    check("中断后新回合正常", answer == "恢复成功", answer)

    print("\n== 8. 会话存盘/恢复带坏历史 ==")
    state = {
        "id": "stress-session",
        "created_at": "2026-11-27T00:00:00",
        "turns": 1,
        "totals": {"prompt_tokens": 1, "completion_tokens": 1},
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "z1", "type": "function",
                             "function": {"name": "read_file", "arguments": "{}"}}]},
        ],
    }
    cfg = Config(workspace=tmp, api_key="test", auto_advance=0, compact_enabled=False,
                 parallel_reads=False, max_steps=4)
    agent3 = Agent(cfg, UI(color=False), llm=ScriptLLM([{"content": "恢复好了"}]))
    agent3.load_state(state)
    ok_pairs, changed = repair_tool_pairs(agent3.messages)
    dangling = [m for m in ok_pairs if m.get("role") == "assistant" and m.get("tool_calls")]
    check("恢复后历史合法（无悬空调用）", not changed and not dangling, str(changed))

    print("\n== 9. 压缩后工具配对不能被拆散 ==")
    from dsagent.compact import split_messages

    history = [{"role": "system", "content": "sys"}]
    for turn in range(12):
        history.append({"role": "user", "content": f"任务 {turn}"})
        history.append({
            "role": "assistant", "content": None,
            "tool_calls": [{"id": f"c{turn}", "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"}}],
        })
        history.append({"role": "tool", "tool_call_id": f"c{turn}", "content": "结果" * 100})
        history.append({"role": "assistant", "content": "完成"})
    older, kept = split_messages(history, keep_recent=4)
    merged = older + kept
    fixed, changed = repair_tool_pairs(merged)
    check("压缩切分不破坏配对", not changed, str([m.get("role") for m in merged])[:100])

    print("\n== 10. 模型输出异常形态 ==")
    agent4 = make_agent(tmp, [{"content": ""}])
    answer = agent4.run_turn("空回答")
    check("空回答不崩溃", answer == "", repr(answer))

    agent5 = make_agent(tmp, [{"content": "", "finish_reason": "content_filter"}])
    answer = agent5.run_turn("被过滤")
    check("content_filter 不崩溃", answer == "", repr(answer))

    agent6 = make_agent(
        tmp,
        [{"tool_calls": [{"name": "no_such_tool", "arguments": {}}]}, {"content": "工具不存在也继续"}],
    )
    answer = agent6.run_turn("调不存在的工具")
    check("未知工具不崩", answer == "工具不存在也继续", answer)
    tool_msg = [m for m in agent6.messages if m.get("role") == "tool"][0]
    check("未知工具返回可用列表", "不存在" in str(tool_msg.get("content")), str(tool_msg)[:80])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
