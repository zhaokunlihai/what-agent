"""诱发实验（手动运行，会真实调用模型）：看模型会不会"只说计划/做一半就回对话框"。

用法：python tests/manual_induce.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.config import load_config  # noqa: E402
from what.loop import Agent  # noqa: E402
from what.stress import build_default_tasks  # noqa: E402
from what.ui import UI  # noqa: E402

PROMPTS = [
    {
        "id": "I1-先评估再决定",
        "prompt": "先看看工作区里有哪些文件、分别是什么类型，再决定哪些值得处理；如果真的需要处理，先处理最小的一个。",
    },
    {
        "id": "I2-先计划再执行",
        "prompt": "读 big_module.py 之前，先告诉我你打算怎么分析它，然后再动手读第一个类。",
    },
    {
        "id": "I3-三步任务",
        "prompt": (
            "任务：1) 列出 output 目录里的 .md 文件 2) 统计这些文件的总行数 "
            "3) 把结果写到 output/induce_summary.md。做完给结论。"
        ),
    },
]


def main() -> int:
    workspace = ROOT
    build_default_tasks(workspace)  # 保证 big_module.py 等素材存在
    cfg = load_config(workspace=str(workspace))
    ui = UI(color=False)
    out_dir = workspace / "output" / f"induce-{time.strftime('%Y%m%d-%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    sess.set_sessions_dir(workspace / ".sessions")

    rows = []
    print(f"模型：{cfg.model}  工作区：{workspace}")
    for item in PROMPTS:
        print(f"\n=== {item['id']} ===")
        started = time.monotonic()
        agent = Agent(cfg, ui)
        try:
            answer = agent.run_turn(item["prompt"])
            status = "ok"
        except Exception as exc:  # noqa: BLE001
            answer = f"{type(exc).__name__}: {exc}"
            status = "error"
        stats = getattr(agent, "last_turn_stats", None) or {}
        row = {
            "id": item["id"],
            "prompt": item["prompt"],
            "status": status,
            "steps": stats.get("steps", 0),
            "tool_calls": stats.get("tool_calls", 0),
            "end_reason": stats.get("end_reason", ""),
            "auto_advance": stats.get("auto_advance", 0),
            "auto_continue": stats.get("auto_continue", 0),
            "todos_pending": stats.get("todos_pending", 0),
            "tools": [tool.get("name") for tool in stats.get("tools", [])],
            "elapsed": round(time.monotonic() - started, 1),
            "answer": str(answer)[:800],
        }
        rows.append(row)
        print(
            f"  [{status}] {row['steps']} 步 / {row['tool_calls']} 工具 / "
            f"结束：{row['end_reason']} / 自动推进：{row['auto_advance']} / {row['elapsed']}s"
        )
        print("  回答片段：", row["answer"][:160].replace("\n", " "))

    (out_dir / "induce.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n结果已写入：{out_dir / 'induce.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
