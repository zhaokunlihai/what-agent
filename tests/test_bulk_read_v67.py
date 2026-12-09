"""v67.6 批量读测试：读一整个项目 / 很多文件（project_overview + read_many）。

背景（用户反馈）：之前"读整个项目/让你读很多文件"时，模型只能一个个 read_file 猜路径，
容易反复列目录/重复读同一文件，又慢又容易触发重复调用拦截。

v67.6 新增两个工具：
- `project_overview`：一次给出目录结构、文件类型统计、最大文件、关键文件、入口候选 + 下一步建议；
- `read_many`：一次读多个文本文件（最多 20 个/4 万字符），并行读取、自动跳过二进制/超大/不存在、逐个截断；
- 首轮用户说"读整个项目/很多文件"时，这两个工具会出现在工具列表里；
- 系统提示明确指导：先 overview、再 read_many，不要逐个 read_file 猜、不要重复读同一个文件。

用法：python tests/test_bulk_read_v67.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.loop import Agent  # noqa: E402
from dsagent.speed import select_tool_schemas  # noqa: E402
from dsagent.tools import TOOL_SCHEMAS, ToolContext, VALID_TOOL_NAMES, execute_tool  # noqa: E402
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
        self.requests: list[dict] = []

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        self.requests.append({"tools": tools, "max_tokens": max_tokens})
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


def build_project(tmp: pathlib.Path) -> None:
    (tmp / "src").mkdir()
    (tmp / "docs").mkdir()
    (tmp / ".venv").mkdir()
    (tmp / "output").mkdir()
    (tmp / "README.md").write_text("# 示例项目\n\n这是第一行说明。\n", encoding="utf-8")
    (tmp / "requirements.txt").write_text("openai==1.0\n", encoding="utf-8")
    (tmp / "start.py").write_text("print('hi')\n", encoding="utf-8")
    for index in range(12):
        (tmp / "src" / f"m{index}.py").write_text("# module\n" + "x = 1\n" * 40, encoding="utf-8")
    (tmp / "docs" / "a.md").write_text("# A\n内容\n", encoding="utf-8")
    (tmp / ".venv" / "noise.py").write_text("noise\n", encoding="utf-8")
    (tmp / "output" / "big.log").write_text("x" * 4000, encoding="utf-8")
    (tmp / "bin.dat").write_bytes(b"\x00\x01\x02binary")
    (tmp / "long.txt").write_text("啊" * 9000, encoding="utf-8")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_bulk_"))
    sess.set_sessions_dir(tmp / ".sessions")
    project = tmp / "proj"
    project.mkdir()
    build_project(project)
    cfg = Config(workspace=project, api_key="x")
    ctx = ToolContext(cfg)
    print(f"临时项目: {project}")

    print("\n== 1. 工具注册 / 示例 / 按需暴露 ==")
    check("VALID_TOOL_NAMES 含 project_overview/read_many",
          {"project_overview", "read_many"} <= set(VALID_TOOL_NAMES))
    schemas = {s["function"]["name"]: s["function"] for s in TOOL_SCHEMAS}
    for name in ("project_overview", "read_many"):
        check(f"{name} 有 schema 且带示例", name in schemas and "示例" in schemas[name]["description"])
    exposed = [s["function"]["name"] for s in
               select_tool_schemas(TOOL_SCHEMAS, step=1, user_text="把整个项目读一遍")]
    check("说“整个项目”时首轮就放开两个工具",
          "project_overview" in exposed and "read_many" in exposed, str(exposed))
    plain = [s["function"]["name"] for s in
             select_tool_schemas(TOOL_SCHEMAS, step=1, user_text="你好")]
    check("普通问候不会暴露它们", "project_overview" not in plain)

    print("\n== 2. project_overview：一次看懂项目结构 ==")
    started = time.perf_counter()
    ok, overview = execute_tool(ctx, "project_overview", {"path": "."})
    cost = (time.perf_counter() - started) * 1000
    check("调用成功", ok, overview[:60])
    check("有目录结构/统计", "项目概览" in overview and "目录" in overview and "文件类型" in overview)
    check("统计到 src 目录", "src" in overview)
    check("关键文件先读（README/requirements）",
          "README.md" in overview and "requirements.txt" in overview)
    check("入口候选（start.py）", "start.py" in overview)
    check("跳过 .venv 噪声", ".venv" not in overview)
    check("跳过 output 噪声", "big.log" not in overview)
    check("给下一步建议（read_many）", "read_many" in overview)
    check("输出有上限（< 9000 字）", len(overview) < 9000, f"{len(overview)} 字")
    check("耗时 < 500ms", cost < 500, f"{cost:.1f}ms")
    ok_alias, overview2 = execute_tool(ctx, "project_overview", {"dir": "."})
    check("别名 dir→path", ok_alias and "项目概览" in overview2)

    print("\n== 3. read_many：一次读多个文件 ==")
    started = time.perf_counter()
    ok, many = execute_tool(ctx, "read_many", {
        "paths": ["README.md", "start.py", "docs/a.md", "long.txt", "bin.dat", "no-such.txt"],
        "max_chars_per_file": 400,
    })
    cost = (time.perf_counter() - started) * 1000
    check("调用成功", ok, many[:60])
    check("批量标题与统计", "批量读取" in many and "成功 4" in many and "跳过 1" in many, many[:70])
    check("不存在的文件在展开说明里点名", "no-such.txt" in many and "展开说明" in many)
    check("读到 README 内容", "# 示例项目" in many)
    check("读到 start.py 内容", "print('hi')" in many)
    check("超长文件被截断并提示", "已截断" in many and "read_file 分段读" in many)
    check("二进制文件被跳过并说明", "二进制" in many)
    check("不存在的文件被跳过并说明", "no-such.txt" in many and "找不到文件" in many)
    check("总长度受限（< 4 万字符）", len(many) < 40000, f"{len(many)} 字")
    check("6 个文件一次读完 < 500ms", cost < 500, f"{cost:.1f}ms")
    ok_alias, many2 = execute_tool(ctx, "read_many", {"files": ["docs/a.md"]})
    check("别名 files→paths", ok_alias and "docs/a.md" in many2, many2[:60])
    ok_str, many3 = execute_tool(ctx, "read_many", {"paths": "README.md,start.py"})
    check("paths 传逗号字符串也兼容", ok_str and "README.md" in many3 and "start.py" in many3)
    ok_dir, many4 = execute_tool(ctx, "read_many", {"paths": ["src"], "max_files": 5})
    check("传目录会自动展开成文件批量读（v67.7）",
          ok_dir and "m0.py" in many4 and "目录展开" in many4, many4[:90])
    ok_empty, err = execute_tool(ctx, "read_many", {"paths": []})
    check("空 paths 被参数校验拒绝", (not ok_empty) and ("paths" in err or "至少" in err or "非空" in err),
          err[:80])
    many_files = [f"src/m{i}.py" for i in range(12)]
    ok_cap, capped = execute_tool(ctx, "read_many", {"paths": many_files, "max_files": 5,
                                                     "max_chars_per_file": 100})
    check("超过单批上限：只读 5 个并说明", ok_cap and "成功 5" in capped, capped[:90])

    print("\n== 4. 主循环：模型按「先概览→再批量读」干活（步骤少、不重复） ==")
    script = [
        {"tool_calls": [{"name": "project_overview", "arguments": {"path": "."}}]},
        {"tool_calls": [{"name": "read_many", "arguments": {
            "paths": ["README.md", "start.py", "docs/a.md"], "max_chars_per_file": 500}}]},
        {"content": "项目读完了：入口 start.py，说明见 README。"},
    ]
    agent = Agent(Config(workspace=project, api_key="test", auto_approve=True,
                         compact_enabled=False, parallel_reads=False, auto_advance=0,
                         auto_continue=0),
                  UI(color=False), llm=FakeLLM(script))
    answer = agent.run_turn("把这个项目读一遍，告诉我入口和说明")
    tool_msgs = [str(m.get("content", "")) for m in agent.messages if m.get("role") == "tool"]
    first_tools = [t.get("function", {}).get("name") for t in
                   (agent.llm.requests[0].get("tools") or [])]
    check("首轮工具列表就含 project_overview/read_many",
          "project_overview" in first_tools and "read_many" in first_tools, str(first_tools))
    check("模型只花了 3 次调用", agent.llm.calls == 3, str(agent.llm.calls))
    check("概览结果已回灌", any("项目概览" in m for m in tool_msgs))
    check("批量读结果已回灌", any("# 批量读取" in m and "print('hi')" in m for m in tool_msgs))
    check("最终回答正常", "start.py" in answer, answer)
    check("没有被重复调用拦截", not any("【系统强制】" in m for m in tool_msgs))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
