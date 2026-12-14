"""v68 聊天/执行两层分离·影子版（借鉴 nengyong-bot `harness/agent.ts` / `tasks.ts`）。

参考项目核心：**聊天层只负责对话和分派，真正干活在独立上下文的后台 Task 里跑，结论回投聊天**。
这样长任务不占聊天上下文、可以并行、用户还能继续聊。

dsagent 现有主循环把两者耦合在一起。为了不破坏现有行为，v68 先做**影子模式**：
- ``DSAGENT_TASK_MODE=chat``（默认）：完全保持现有行为（聊天即执行）；
- ``task``：Web 控制台通过 ``/api/task/start`` 把活派给后台 Task（独立 Agent/上下文），
  聊天回合只做分派/汇总；
- ``auto``：保留位（后续按任务大小自动判断）。

本模块只提供"执行层"：``TaskRunner`` 管理后台任务（线程 + 独立 Agent + 独立会话），
聊天层接入由 webapp 的 ``/api/task/*`` 完成；失败/完成都记状态，可供前端轮询。
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .loop import Agent
from .ui import UI


def task_mode() -> str:
    value = (os.getenv("DSAGENT_TASK_MODE") or "chat").strip().lower()
    return value if value in ("chat", "task", "auto") else "chat"


@dataclass
class TaskRecord:
    id: str
    instruction: str
    title: str = ""
    status: str = "running"  # running / cancelling / completed / failed / cancelled
    result: str = ""
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float = 0.0
    steps: int = 0
    tool_calls: int = 0
    session_id: str = ""
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "instruction": self.instruction[:500],
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed": round((self.finished_at or time.time()) - self.started_at, 2),
            "steps": self.steps,
            "tool_calls": self.tool_calls,
            "session_id": self.session_id,
            "cancelled": self.cancelled,
            "done": self.status in ("completed", "failed", "cancelled"),
        }


class TaskRunner:
    """后台任务执行器：每个任务一个线程 + 独立 Agent（独立上下文/会话）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, TaskRecord] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}

    def start(
        self,
        cfg: Any,
        instruction: str,
        *,
        title: str = "",
        llm_factory: Callable[[Any], Any] | None = None,
    ) -> str:
        text = str(instruction or "").strip()
        if not text:
            raise ValueError("instruction 不能为空")
        task_id = "task-" + uuid.uuid4().hex[:10]
        record = TaskRecord(id=task_id, instruction=text, title=str(title or "")[:120])
        event = threading.Event()
        cancel_event = threading.Event()
        with self._lock:
            self._tasks[task_id] = record
            self._events[task_id] = event
            self._cancel_events[task_id] = cancel_event
        thread = threading.Thread(
            target=self._run,
            args=(task_id, cfg, text, llm_factory),
            name=f"dsagent-{task_id}",
            daemon=True,
        )
        with self._lock:
            self._threads[task_id] = thread
        thread.start()
        return task_id

    def _run(
        self,
        task_id: str,
        cfg: Any,
        instruction: str,
        llm_factory: Callable[[Any], Any] | None,
    ) -> None:
        record = self._tasks.get(task_id)
        cancel_event = self._cancel_events.get(task_id)
        if record is None:
            return
        try:
            llm = llm_factory(cfg) if llm_factory is not None else None
            agent = Agent(cfg, UI(color=False), llm=llm)
            if cancel_event is not None:
                agent.cancel_event = cancel_event
            result = agent.run_turn(instruction)
            if cancel_event is not None and cancel_event.is_set():
                record.status = "cancelled"
                record.cancelled = True
                record.error = "用户取消"
            else:
                record.status = "completed"
            record.result = str(result or "")
            record.session_id = agent.session_id
            stats = agent.last_turn_stats or {}
            record.steps = int(stats.get("steps") or 0)
            record.tool_calls = int(stats.get("tool_calls") or 0)
        except Exception as exc:  # noqa: BLE001 - 后台任务的异常要收成状态，不能炸进程
            if cancel_event is not None and cancel_event.is_set():
                record.status = "cancelled"
                record.cancelled = True
                record.error = "用户取消"
            else:
                record.status = "failed"
                record.error = f"{type(exc).__name__}: {exc}"
        finally:
            record.finished_at = time.time()
            event = self._events.get(task_id)
            if event is not None:
                event.set()
            with self._lock:
                self._threads.pop(task_id, None)

    def cancel(self, task_id: str) -> bool:
        """请求取消一个运行中的并行任务（Agent 会在下个检查点退出）。"""
        with self._lock:
            record = self._tasks.get(task_id)
            cancel_event = self._cancel_events.get(task_id)
        if record is None or record.status != "running":
            return False
        if cancel_event is not None:
            cancel_event.set()
        record.status = "cancelling"
        return True

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._tasks.get(task_id)
        return record.to_dict() if record else None

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            records = list(self._tasks.values())
        records.sort(key=lambda item: item.started_at, reverse=True)
        return [record.to_dict() for record in records[: max(1, int(limit))]]

    def wait(self, task_id: str, timeout: float = 60.0) -> dict[str, Any] | None:
        with self._lock:
            event = self._events.get(task_id)
        if event is not None:
            event.wait(timeout=max(0.1, float(timeout)))
        return self.get(task_id)

    def running_count(self) -> int:
        with self._lock:
            return sum(1 for record in self._tasks.values() if record.status == "running")

    def count(self) -> int:
        with self._lock:
            return len(self._tasks)

    def reset_for_tests(self) -> None:
        with self._lock:
            self._tasks.clear()
            self._threads.clear()
            self._events.clear()
            self._cancel_events.clear()


_runner: TaskRunner | None = None
_runner_lock = threading.Lock()


def get_runner() -> TaskRunner:
    global _runner
    with _runner_lock:
        if _runner is None:
            _runner = TaskRunner()
        return _runner
