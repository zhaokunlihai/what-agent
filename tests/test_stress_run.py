"""真实模型压测框架测试（用假模型，不联网、不花钱）。

用法：python tests/test_stress_run.py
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
from dsagent.stress import build_default_tasks, format_report, run_stress  # noqa: E402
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
    def __init__(self, content: str = "完成") -> None:
        self.content = content
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        yield {"type": "final", "content": self.content, "tool_calls": [],
               "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "摘要"


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_stressrun_"))
    sess.set_sessions_dir(tmp / ".sessions")
    workspace = tmp / "ws"
    cfg = Config(
        workspace=workspace, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=4, auto_continue=1, auto_advance=0,
    )

    print("\n== 1. 测试素材与任务生成 ==")
    tasks = build_default_tasks(workspace)
    check("生成 8 个任务", len(tasks) == 8, str(len(tasks)))
    check("大 py 文件存在且 >500 行",
          (workspace / "big_module.py").is_file()
          and len((workspace / "big_module.py").read_text(encoding="utf-8").splitlines()) > 500,
          str(len((workspace / "big_module.py").read_text(encoding="utf-8").splitlines())))
    check("notes.txt 存在", (workspace / "notes.txt").is_file())
    check("pdf 生成", (workspace / "stress.pdf").is_file())
    check("xlsx 生成", (workspace / "stress.xlsx").is_file())
    check("任务里包含大文件", any("big_module.py" in t["prompt"] for t in tasks))

    print("\n== 2. 压测执行与报告 ==")

    def factory(cfg_, task):
        return Agent(cfg_, UI(color=False), llm=ScriptLLM(f"完成：{task['id']}"))

    out = tmp / "report"
    summary = run_stress(cfg, out, tasks=tasks[:4], agent_factory=factory)
    check("跑完 4 条", summary["total"] == 4 and summary["ok"] == 4, str(summary["total"]))
    check("报告文件存在", (out / "report.md").is_file())
    check("明细 4 行", len((out / "results.jsonl").read_text(encoding="utf-8").splitlines()) == 4)
    check("统计结束原因", summary["end_reasons"].get("completed") == 4, str(summary["end_reasons"]))
    report = (out / "report.md").read_text(encoding="utf-8")
    check("报告含结束原因", "completed" in report)
    check("报告含明细表", "| T1-大文件结构 |" in report)

    print("\n== 3. 单条失败不中断 ==")

    def flaky(cfg_, task):
        if task["id"] == "T2-多问题":
            class Boom:
                session_id = "x"

                def run_turn(self, prompt):
                    raise RuntimeError("模拟模型报错")
            return Boom()
        return Agent(cfg_, UI(color=False), llm=ScriptLLM("ok"))

    out2 = tmp / "report2"
    summary2 = run_stress(cfg, out2, tasks=tasks[:4], agent_factory=flaky)
    check("3 成功 1 失败", summary2["ok"] == 3 and summary2["failed"] == 1, str(summary2))
    check("失败原因已记录", summary2["end_reasons"].get("error") == 1, str(summary2["end_reasons"]))
    failed_line = [line for line in (out2 / "results.jsonl").read_text(encoding="utf-8").splitlines()
                   if '"status": "error"' in line]
    check("失败明细含 error", failed_line and "模拟模型报错" in failed_line[0])

    print("\n== 4. limit 生效 ==")
    out3 = tmp / "report3"
    summary3 = run_stress(cfg, out3, limit=2, agent_factory=factory)
    check("只跑 2 条", summary3["total"] == 2 and summary3["ok"] == 2, str(summary3["total"]))

    print("\n== 5. 报告格式函数 ==")
    text = format_report(summary)
    check("format_report 含标题", "真实模型压测报告" in text)
    check("format_report 含失败模式段", "失败模式提示" in text)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
