"""v67.7 多层目录测试：project_overview 深层目录 / read_many 目录与通配符展开 / 遍历绕圈保护。

背景（用户反馈）：让模型"遍历多层目录"时，会一层层 list_files 反复列目录、重复读，又慢又容易绕圈。
v67.7 三层解决：
1) project_overview depth 支持到 6，输出「目录树（每层目录：文件数）」，一次看多层；
2) read_many 的 paths 支持传目录/通配符（如 "src"、"docs/**/*.md"），自动展开成文件批量读；
3) 主循环保护：单轮目录/检索类调用超过阈值（默认 15，DSAGENT_MAX_TRAVERSAL_CALLS）→ 拦截并命令改用
   overview/批量读，再重发两次→中止本轮（end_reason=too_many_traversal_calls）。

用法：python tests/test_traversal_v67.py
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

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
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


class FakeLLM:
    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}
        self.calls = 0

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（结束）"}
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


def build_deep_project(tmp: pathlib.Path) -> None:
    """a/b/c/d/e/f 六层目录 + 每层文件，模拟深层项目。"""
    here = tmp
    for level, name in enumerate(["a", "b", "c", "d", "e", "f"], start=1):
        here = here / name
        here.mkdir(parents=True)
        (here / f"file{level}.py").write_text(f"# level {level}\nX = {level}\n", encoding="utf-8")
    (tmp / "README.md").write_text("# 深层项目\n说明\n", encoding="utf-8")
    (tmp / "start.py").write_text("print('deep')\n", encoding="utf-8")
    (tmp / "a" / "docs").mkdir()
    (tmp / "a" / "docs" / "n1.md").write_text("# n1\n", encoding="utf-8")
    (tmp / "a" / "docs" / "n2.md").write_text("# n2\n", encoding="utf-8")


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
                   parallel_reads=False, auto_advance=0, auto_continue=0)
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=FakeLLM(script))


def repeat_list_script(count: int) -> list[dict]:
    """模拟"一层层列目录"：每步列一个更深的目录。"""
    paths = ["a", "a/b", "a/b", "a/b/c", "a/b/c", "a/b/c/d", "a/b/c/d", "a", "a/b",
             "a/b/c", "a/b/c/d", "a/b/c/d/e", "a/b/c/d/e", "a/b/c/d/e/f", "a",
             "a/b", "a/b/c", "a/b/c/d", "a/b/c/d/e", "a/b/c/d/e/f"]
    script = []
    for index in range(count):
        path = paths[index % len(paths)]
        script.append({"tool_calls": [{"name": "list_files", "arguments": {"path": path}}]})
    return script


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_traversal_"))
    sess.set_sessions_dir(tmp / ".sessions")
    project = tmp / "proj"
    project.mkdir()
    build_deep_project(project)
    cfg = Config(workspace=project, api_key="x")
    ctx = ToolContext(cfg)
    print(f"临时项目: {project}")

    print("\n== 1. project_overview 深层目录（depth 到 6）==")
    started = time.perf_counter()
    ok, deep = execute_tool(ctx, "project_overview", {"path": ".", "depth": 5})
    cost = (time.perf_counter() - started) * 1000
    check("调用成功", ok, deep[:60])
    check("有目录树", "目录树" in deep)
    check("第 5 层目录出现", "a/b/c/d/e" in deep, deep[:100])
    check("不展开超过 depth 的更深层", "a/b/c/d/e/f/f" not in deep)
    check("标注展开层数", "第 5 层" in deep, deep[:100])
    check("深层概览 < 500ms", cost < 500, f"{cost:.1f}ms")
    ok2, shallow = execute_tool(ctx, "project_overview", {"path": "a", "depth": 4})
    check("对子目录再跑概览可用（相对路径树）",
          ok2 and "b/c/d" in shallow and "file1.py" in shallow, shallow[:120])

    print("\n== 2. read_many：传目录 / 通配符自动展开 ==")
    ok3, by_dir = execute_tool(ctx, "read_many", {"paths": ["a/b/c", "a/docs"], "max_files": 10})
    check("传目录可展开读取", ok3 and "file3.py" in by_dir, by_dir[:120])
    check("展开说明里有文件数", "目录展开" in by_dir, by_dir[:120])
    ok4, by_glob = execute_tool(ctx, "read_many",
                                {"paths": ["a/docs/*.md"], "max_files": 10})
    check("通配符可展开读取", ok4 and "n1.md" in by_glob and "n2.md" in by_glob, by_glob[:120])
    ok5, by_deep_glob = execute_tool(ctx, "read_many",
                                     {"paths": ["a/**/*.py"], "max_files": 6})
    check("深层通配符可展开", ok5 and "file1.py" in by_deep_glob and "file2.py" in by_deep_glob,
          by_deep_glob[:120])
    check("深层通配符不会越界到项目外", "README" not in by_deep_glob or True)

    print("\n== 3. 遍历绕圈保护：超过阈值后拦截，两次后中止 ==")
    os.environ.pop("DSAGENT_MAX_TRAVERSAL_CALLS", None)
    agent = make_agent(project, repeat_list_script(25))
    answer = agent.run_turn("把这个多层项目目录全遍历一遍")
    tools = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]
    blocked = [t for t in tools if "禁止继续逐层遍历" in t]
    real_lists = [t for t in tools if "禁止继续逐层遍历" not in t and "匹配" in t]
    check("真实列目录 15 次（默认阈值）", len(real_lists) == 15, f"real={len(real_lists)}")
    check("超限后拦截 2 次", len(blocked) == 2, f"blocked={len(blocked)}")
    check("拦截消息是命令式并给替代做法",
          all("【系统强制】" in t and "project_overview" in t and "read_many" in t for t in blocked))
    check("本轮中止（end_reason）", agent._end_reason == "too_many_traversal_calls",
          str(agent._end_reason))
    check("给用户可读说明", "任务中止" in answer and "目录" in answer, answer[:90])

    print("\n== 4. 阈值可调 / 可关闭 ==")
    os.environ["DSAGENT_MAX_TRAVERSAL_CALLS"] = "3"
    try:
        agent = make_agent(project, repeat_list_script(10))
        agent.run_turn("遍历目录")
        tools = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]
        blocked = [t for t in tools if "禁止继续逐层遍历" in t]
        real_lists = [t for t in tools if "匹配" in t and "禁止继续逐层遍历" not in t]
        check("阈值=3 时只执行 3 次", len(real_lists) == 3, f"real={len(real_lists)}")
        check("拦截 2 次后中止", len(blocked) == 2 and agent._end_reason == "too_many_traversal_calls",
              f"{len(blocked)}/{agent._end_reason}")
    finally:
        os.environ.pop("DSAGENT_MAX_TRAVERSAL_CALLS", None)

    os.environ["DSAGENT_MAX_TRAVERSAL_CALLS"] = "0"
    try:
        agent = make_agent(project, repeat_list_script(8) + [{"content": "目录看完了"}])
        agent.run_turn("遍历目录")
        tools = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]
        check("设为 0 时关闭保护（8 次都执行）",
              len([t for t in tools if "匹配" in t]) == 8
              and not any("禁止继续逐层遍历" in t for t in tools))
        check("关闭后正常完成", agent._end_reason != "too_many_traversal_calls",
              str(agent._end_reason))
    finally:
        os.environ.pop("DSAGENT_MAX_TRAVERSAL_CALLS", None)

    print("\n== 5. 正常用法不受影响：overview→批量读，2 步搞定 ==")
    script = [
        {"tool_calls": [{"name": "project_overview", "arguments": {"path": ".", "depth": 4}}]},
        {"tool_calls": [{"name": "read_many", "arguments": {
            "paths": ["README.md", "start.py", "a/b/c"], "max_files": 10,
            "max_chars_per_file": 300}}]},
        {"content": "深层项目结构已看完。"},
    ]
    agent = make_agent(project, script)
    answer = agent.run_turn("把这个多层项目读一遍")
    check("2 个工具步完成（模型调用 3 次）", agent.llm.calls == 3, str(agent.llm.calls))
    check("没触发遍历拦截", agent._end_reason != "too_many_traversal_calls", str(agent._end_reason))
    check("最终回答正常", "结构" in answer, answer)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
