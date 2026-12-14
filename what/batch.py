"""批量任务执行 + 断点续跑。

任务来源：
  - .jsonl / .json：每行 {"id": "...", "prompt": "..."}（id 可省）
  - .csv / .tsv：列 id,prompt（或 id,path）
  - .txt：一行一个任务，空行和 # 开头忽略
  - 目录：目录下每个文件生成一个"处理文件"任务

结果写到 out_dir/results.jsonl（每行一条，含 steps/tool_calls/end_reason），
summary.json 记录总数/成功/失败/跳过。重跑时自动跳过已成功的任务（断点续跑）。

用法（命令行）：
  python -m what --batch tasks.jsonl --batch-out output/batch1
  python -m what --batch output/batch1      # 同一个 out 目录 = 断点续跑
"""

from __future__ import annotations

import csv
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

RESULT_FILE = "results.jsonl"
SUMMARY_FILE = "summary.json"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clip(text: str, limit: int = 800) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit] + f"…（共 {len(text)} 字）"


def load_tasks(source: str | Path) -> list[dict[str, Any]]:
    """从文件/目录载入任务列表。"""
    path = Path(source)
    if not path.exists():
        raise SystemExit(f"任务来源不存在：{path}")
    if path.is_dir():
        tasks: list[dict[str, Any]] = []
        for file in sorted(path.rglob("*")):
            if file.is_file() and not file.name.startswith("."):
                tasks.append(
                    {
                        "id": f"{file.stem}{file.suffix}",
                        "prompt": f"处理文件：{file}",
                        "source": str(file),
                    }
                )
        return tasks

    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        rows: list[Any] = []
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path.name} 第 {len(rows) + 1} 行不是合法 JSON：{exc}") from exc
        return [_normalize(row, index) for index, row in enumerate(rows, start=1)]

    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = data if isinstance(data, list) else (data.get("tasks") or [])
        return [_normalize(row, index) for index, row in enumerate(rows, start=1)]

    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else ","
        tasks = []
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            for index, row in enumerate(csv.DictReader(handle, delimiter=delimiter), start=1):
                tasks.append(_normalize(row, index))
        return tasks

    # 纯文本：一行一个任务
    tasks = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tasks.append({"id": f"task-{len(tasks) + 1:03d}", "prompt": line})
    return tasks


def _normalize(row: Any, index: int) -> dict[str, Any]:
    if isinstance(row, str):
        return {"id": f"task-{index:03d}", "prompt": row}
    if not isinstance(row, dict):
        return {"id": f"task-{index:03d}", "prompt": str(row)}
    prompt = row.get("prompt") or row.get("task") or row.get("question") or ""
    if not prompt and row.get("path"):
        prompt = f"处理文件：{row['path']}"
    return {
        "id": str(row.get("id") or f"task-{index:03d}"),
        "prompt": str(prompt),
        "source": row.get("source") or row.get("path") or "",
    }


def default_agent_factory(cfg, task: dict[str, Any]):
    from .loop import Agent
    from .ui import UI

    return Agent(cfg, UI(color=False))


def run_batch(
    cfg,
    tasks: list[dict[str, Any]],
    out_dir: str | Path,
    *,
    resume: bool = True,
    agent_factory: Callable[[Any, dict[str, Any]], Any] | None = None,
    prompt_prefix: str = "",
    max_tasks: int = 0,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    source: str = "",
) -> dict[str, Any]:
    """逐条执行任务；异常不中断；已成功的任务跳过（断点续跑）。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results_path = out / RESULT_FILE

    done_ids: set[str] = set()
    if resume and results_path.exists():
        for line in results_path.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("status") == "ok":
                done_ids.add(str(record.get("id")))

    selected = tasks[:max_tasks] if max_tasks and max_tasks > 0 else tasks
    summary: dict[str, Any] = {
        "total": len(selected),
        "ok": 0,
        "failed": 0,
        "skipped": 0,
        "started_at": _now(),
        "finished_at": "",
        "out_dir": str(out),
        "source": source,
    }
    factory = agent_factory or default_agent_factory

    for index, task in enumerate(selected, start=1):
        task_id = str(task.get("id"))
        if task_id in done_ids:
            summary["skipped"] += 1
            continue
        started = time.monotonic()
        record: dict[str, Any] = {
            "id": task_id,
            "prompt": _clip(task.get("prompt", ""), 300),
            "status": "error",
            "started_at": _now(),
        }
        try:
            agent = factory(cfg, task)
            answer = agent.run_turn(prompt_prefix + str(task.get("prompt", "")))
            stats = getattr(agent, "last_turn_stats", None) or {}
            record.update(
                status="ok",
                answer=_clip(answer),
                steps=stats.get("steps", 0),
                tool_calls=stats.get("tool_calls", 0),
                tool_time=stats.get("tool_time", 0),
                auto_continue=stats.get("auto_continue", 0),
                auto_advance=stats.get("auto_advance", 0),
                end_reason=stats.get("end_reason", ""),
                prompt_tokens=stats.get("prompt_tokens", 0),
                session_id=getattr(agent, "session_id", ""),
            )
            summary["ok"] += 1
        except KeyboardInterrupt:
            record.update(error="用户中断")
            record["elapsed"] = round(time.monotonic() - started, 2)
            _append(results_path, record)
            raise
        except Exception as exc:  # noqa: BLE001 - 单条失败不影响整批
            record.update(error=f"{type(exc).__name__}: {exc}")
            summary["failed"] += 1
        record["elapsed"] = round(time.monotonic() - started, 2)
        record["finished_at"] = _now()
        _append(results_path, record)
        summary["finished_at"] = _now()
        _write_summary(out, summary)
        if on_event:
            on_event(record)

    summary["finished_at"] = _now()
    _write_summary(out, summary)
    return summary


def _append(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _write_summary(out: Path, summary: dict[str, Any]) -> None:
    (out / SUMMARY_FILE).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def format_summary(summary: dict[str, Any]) -> str:
    return (
        f"批量完成：共 {summary['total']} 条 | 成功 {summary['ok']} | "
        f"失败 {summary['failed']} | 跳过（已完成）{summary['skipped']}\n"
        f"结果目录：{summary['out_dir']}\n"
        f"明细：{Path(summary['out_dir']) / RESULT_FILE}"
    )
