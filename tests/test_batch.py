"""批量任务 + 断点续跑测试。

用法：python tests/test_batch.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.batch import format_summary, load_tasks, run_batch  # noqa: E402
from dsagent.config import Config  # noqa: E402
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
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        yield {"type": "final", "content": self.content, "tool_calls": [], "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_batch_"))
    sess.set_sessions_dir(tmp / ".sessions")
    cfg = Config(
        workspace=tmp, api_key="test", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=4, auto_continue=1, auto_advance=0,
    )

    print("\n== 1. 任务文件解析 ==")
    jsonl = tmp / "tasks.jsonl"
    jsonl.write_text(
        '{"id": "t1", "prompt": "第一条任务"}\n'
        '{"prompt": "第二条任务"}\n'
        '# 注释行忽略\n'
        '{"id": "t3", "path": "a.txt"}\n',
        encoding="utf-8",
    )
    tasks = load_tasks(jsonl)
    check("jsonl 解析 3 条", len(tasks) == 3, str(len(tasks)))
    check("id 缺失自动生成", tasks[1]["id"] == "task-002", tasks[1]["id"])
    check("path 自动转任务", "a.txt" in tasks[2]["prompt"], tasks[2]["prompt"])

    txt = tmp / "tasks.txt"
    txt.write_text("任务一\n\n# 注释\n任务二\n", encoding="utf-8")
    check("txt 解析", [t["prompt"] for t in load_tasks(txt)] == ["任务一", "任务二"])

    bom = tmp / "bom.txt"
    bom.write_bytes("\ufeff任务一\n任务二\n".encode("utf-8"))
    check("BOM 任务文件解析", len(load_tasks(bom)) == 2, str(len(load_tasks(bom))))

    csv_file = tmp / "tasks.csv"
    csv_file.write_text("id,prompt\nc1,CSV 任务一\nc2,CSV 任务二\n", encoding="utf-8")
    csv_tasks = load_tasks(csv_file)
    check("csv 解析", len(csv_tasks) == 2 and csv_tasks[0]["id"] == "c1", str(csv_tasks[:1]))

    print("\n== 2. 批量执行与结果记录 ==")

    def factory(cfg_, task):
        agent = Agent(cfg_, UI(color=False), llm=ScriptLLM(f"完成：{task['id']}"))
        return agent

    out = tmp / "batch-out"
    summary = run_batch(cfg, tasks, out, agent_factory=factory, prompt_prefix="")
    check("全部成功", summary["ok"] == 3 and summary["failed"] == 0, str(summary))
    lines = (out / "results.jsonl").read_text(encoding="utf-8").splitlines()
    check("结果 3 行", len(lines) == 3, str(len(lines)))
    first = json.loads(lines[0])
    check("记录含结束原因", first.get("end_reason") == "completed", str(first.get("end_reason")))
    check("记录含 steps/tool_calls", "steps" in first and "tool_calls" in first)
    check("summary 文件存在", (out / "summary.json").is_file())
    check("format_summary 可读", "批量完成" in format_summary(summary), format_summary(summary))

    print("\n== 3. 断点续跑：只跑没成功的 ==")
    calls: list[str] = []

    def counting_factory(cfg_, task):
        calls.append(task["id"])
        return Agent(cfg_, UI(color=False), llm=ScriptLLM("done"))

    summary2 = run_batch(cfg, tasks, out, agent_factory=counting_factory)
    check("已完成的被跳过", summary2["skipped"] == 3 and summary2["ok"] == 0, str(summary2))
    check("没有重复调用模型", calls == [], str(calls))

    # 新任务 + 一个失败任务
    jsonl2 = tmp / "tasks2.jsonl"
    jsonl2.write_text(
        '{"id": "t4", "prompt": "新任务"}\n{"id": "t5", "prompt": "会失败的任务"}\n',
        encoding="utf-8",
    )
    tasks2 = load_tasks(jsonl2)

    def flaky_factory(cfg_, task):
        if task["id"] == "t5":
            class Boom:
                session_id = "x"

                def run_turn(self, prompt):
                    raise RuntimeError("模拟失败")
            return Boom()
        return Agent(cfg_, UI(color=False), llm=ScriptLLM("done"))

    summary3 = run_batch(cfg, tasks2, out, agent_factory=flaky_factory)
    check("失败不中断整批", summary3["ok"] == 1 and summary3["failed"] == 1, str(summary3))
    records = [json.loads(line) for line in
               (out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    failed = [r for r in records if r.get("status") == "error"]
    check("失败记录含错误信息", failed and "模拟失败" in failed[0].get("error", ""), str(failed[:1]))

    print("\n== 4. 断点续跑会重试失败任务 ==")
    retried: list[str] = []

    def retry_factory(cfg_, task):
        retried.append(task["id"])
        return Agent(cfg_, UI(color=False), llm=ScriptLLM("done"))

    summary4 = run_batch(cfg, tasks2, out, agent_factory=retry_factory)
    check("只重试失败的那条", summary4["ok"] == 1 and summary4["skipped"] == 1, str(summary4))
    check("重试了 t5", retried == ["t5"], str(retried))

    print("\n== 5. max_tasks 限制 ==")
    out2 = tmp / "batch-out2"
    summary5 = run_batch(cfg, tasks, out2, agent_factory=factory, max_tasks=2)
    check("只跑前 2 条", summary5["ok"] == 2 and summary5["total"] == 2, str(summary5))
    summary6 = run_batch(cfg, tasks, out2, agent_factory=factory)
    check("再跑补齐剩余", summary6["ok"] == 1 and summary6["skipped"] == 2, str(summary6))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
