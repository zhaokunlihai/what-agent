"""真实模型压测：用固定任务跑一遍，记录每轮的 steps / tool_calls / 结束原因。

用法：
  python -m what --stress                 # 全部任务（会真实调用模型！）
  python -m what --stress --stress-limit 4
  python -m what --stress --stress-out output/stress-20261127

结果：
  <out>/results.jsonl   每条任务一行明细
  <out>/report.md      汇总报告（失败模式/结束原因统计）
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

RESULT_FILE = "results.jsonl"
REPORT_FILE = "report.md"


def build_default_tasks(workspace: Path) -> list[dict[str, Any]]:
    """在工作区准备测试素材，返回固定任务列表。"""
    workspace.mkdir(parents=True, exist_ok=True)
    output = workspace / "output"
    output.mkdir(parents=True, exist_ok=True)

    # 大 Python 文件（>500 行）
    py_lines = ['"""压测用大模块。"""']
    for cls_index in range(8):
        py_lines.append(f"class Demo{cls_index}:")
        py_lines.append(f'    """Demo{cls_index} 类。"""')
        for method_index in range(6):
            py_lines.append(f"    def method_{cls_index}_{method_index}(self, x):")
            py_lines.append(f"        return x + {cls_index * 10 + method_index}")
        py_lines.append("")
    for func_index in range(10):
        py_lines.append(f"def func_{func_index}(a, b):")
        py_lines.append(f"    return a * b + {func_index}")
    py_lines.extend(f"# filler {index}" for index in range(440))
    (workspace / "big_module.py").write_text("\n".join(py_lines), encoding="utf-8")

    (workspace / "notes.txt").write_text("第一行\nTODO: 改成 DONE\n第三行\n", encoding="utf-8")
    (workspace / "readme_a.md").write_text("# A\n", encoding="utf-8")
    (workspace / "docs").mkdir(exist_ok=True)
    (workspace / "docs" / "readme_b.md").write_text("# B\n", encoding="utf-8")

    # 3 页 PDF
    try:
        import fitz

        doc = fitz.open()
        for index in range(3):
            page = doc.new_page()
            page.insert_text((72, 72), f"Page {index + 1}: stress test pdf content.")
        doc.save(str(workspace / "stress.pdf"))
    except Exception:  # noqa: BLE001
        pass

    # 多 sheet Excel
    try:
        import openpyxl

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "数据"
        sheet.append(["序号", "指标", "值"])
        for index in range(1, 6):
            sheet.append([index, f"指标{index}", index * 10])
        workbook.create_sheet("说明").append(["这是压测文件"])
        workbook.save(str(workspace / "stress.xlsx"))
    except Exception:  # noqa: BLE001
        pass

    return [
        {
            "id": "T1-大文件结构",
            "prompt": "先给出 big_module.py 的结构（有哪些类、哪些函数），再读第一个类的实现并总结。",
        },
        {
            "id": "T2-多问题",
            "prompt": "下面 2 个问题，请先列清单再逐条回答：1) 读取大文件时怎么分段？2) read_office 默认是什么模式？",
        },
        {
            "id": "T3-改文件",
            "prompt": "把 notes.txt 里的 TODO 改成 DONE，然后读回来确认改成功了。",
        },
        {
            "id": "T4-查找文件",
            "prompt": "找出工作区里所有 .md 文件，列出相对路径。",
        },
        {
            "id": "T5-长文档分块写",
            "prompt": "在 output/ 下写一个 markdown 报告 stress_report.md，主题是数据底座分层，约 30 行，分块写。",
        },
        {
            "id": "T6-Excel大纲",
            "prompt": "用 read_office 给出 stress.xlsx 的结构（有哪些 sheet、表头、行数）。",
        },
        {
            "id": "T7-PDF大纲",
            "prompt": "用 read_pdf 给出 stress.pdf 的大纲（几页、每页讲什么）。",
        },
        {
            "id": "T8-失败后修复",
            "prompt": "读取不存在的 x.txt；如果失败，按提示找到正确的文件并读取内容。",
        },
    ]


def default_agent_factory(cfg, task: dict[str, Any]):
    from .loop import Agent
    from .ui import UI

    return Agent(cfg, UI(color=False))


def run_stress(
    cfg,
    out_dir: str | Path,
    *,
    limit: int = 0,
    agent_factory: Callable[[Any, dict[str, Any]], Any] | None = None,
    tasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results_path = out / RESULT_FILE
    workspace = Path(cfg.workspace)
    task_list = tasks if tasks is not None else build_default_tasks(workspace)
    if limit and limit > 0:
        task_list = task_list[:limit]
    factory = agent_factory or default_agent_factory

    summary: dict[str, Any] = {
        "model": cfg.model,
        "workspace": str(workspace),
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": "",
        "total": len(task_list),
        "ok": 0,
        "failed": 0,
        "end_reasons": {},
        "tools": {},
        "rows": [],
    }
    for task in task_list:
        started = time.monotonic()
        record: dict[str, Any] = {"id": task["id"], "prompt": task["prompt"]}
        try:
            agent = factory(cfg, task)
            answer = agent.run_turn(task["prompt"])
            stats = getattr(agent, "last_turn_stats", None) or {}
            reason = stats.get("end_reason", "completed")
            tools_used = [tool.get("name") for tool in stats.get("tools", [])]
            record.update(
                status="ok",
                steps=stats.get("steps", 0),
                tool_calls=stats.get("tool_calls", 0),
                end_reason=reason,
                auto_continue=stats.get("auto_continue", 0),
                auto_advance=stats.get("auto_advance", 0),
                tools=tools_used,
                answer=str(answer)[:600],
            )
            summary["ok"] += 1
        except Exception as exc:  # noqa: BLE001 - 单条失败不中断
            record.update(status="error", error=f"{type(exc).__name__}: {exc}",
                          end_reason="error")
            summary["failed"] += 1
        record["elapsed"] = round(time.monotonic() - started, 2)
        summary["rows"].append(record)
        summary["end_reasons"][record["end_reason"]] = (
            summary["end_reasons"].get(record["end_reason"], 0) + 1
        )
        for tool in record.get("tools") or []:
            summary["tools"][tool] = summary["tools"].get(tool, 0) + 1
        with results_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(
            f"  [{record['status']}] {task['id']}  {record.get('steps', 0)} 步 / "
            f"{record.get('tool_calls', 0)} 工具 / {record['elapsed']}s / "
            f"结束：{record['end_reason']}"
        )

    summary["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (out / REPORT_FILE).write_text(format_report(summary), encoding="utf-8")
    return summary


def format_report(summary: dict[str, Any]) -> str:
    lines = [
        "# 真实模型压测报告",
        "",
        f"- 模型：{summary.get('model')}",
        f"- 工作区：{summary.get('workspace')}",
        f"- 开始/结束：{summary.get('started_at')} → {summary.get('finished_at')}",
        f"- 任务：{summary.get('total')} 条（成功 {summary.get('ok')} / 失败 {summary.get('failed')}）",
        "",
        "## 结束原因统计",
        "",
    ]
    for reason, count in sorted(summary.get("end_reasons", {}).items(), key=lambda item: -item[1]):
        lines.append(f"- `{reason}`：{count} 条")
    lines.extend(["", "## 工具使用统计", ""])
    if summary.get("tools"):
        for tool, count in sorted(summary["tools"].items(), key=lambda item: -item[1]):
            lines.append(f"- `{tool}`：{count} 次")
    else:
        lines.append("- 没有调用工具")
    lines.extend(["", "## 明细", "", "| 任务 | 状态 | 步数 | 工具 | 耗时 | 结束原因 |", "|---|---|---|---|---|---|"])
    for row in summary.get("rows", []):
        lines.append(
            f"| {row.get('id')} | {row.get('status')} | {row.get('steps', 0)} | "
            f"{row.get('tool_calls', 0)} | {row.get('elapsed', 0)}s | {row.get('end_reason')} |"
        )
    lines.extend(["", "## 失败模式提示", ""])
    reasons = summary.get("end_reasons", {})
    suggestions = {
        "length_truncated": "输出多次撞 max_tokens：可调大 DSAGENT_MAX_TOKENS，或让模型把长内容写文件。",
        "max_steps": "步数到上限：可调大 DSAGENT_MAX_STEPS，或把任务拆小。",
        "unfinished": "模型说了不做：检查提示词/规则文件是否鼓励它停下，或把任务写得更明确。",
        "stream_error": "流式中断：检查网关/服务端超时设置。",
        "error": "有任务抛异常：看 results.jsonl 里的 error 字段。",
    }
    hit = False
    for reason, text in suggestions.items():
        if reasons.get(reason):
            hit = True
            lines.append(f"- `{reason}`：{text}")
    if not hit:
        lines.append("- 没有发现明显失败模式。")
    return "\n".join(lines) + "\n"


def format_console(summary: dict[str, Any]) -> str:
    return (
        f"压测完成：{summary['ok']}/{summary['total']} 成功，"
        f"结束原因 {summary['end_reasons']}，报告目录 {Path(summary['workspace']).parent}"
    )
