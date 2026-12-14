"""v69 测试：多任务并行（TaskRunner 取消逻辑 + 任务状态）。

用法：python tests/test_parallel_v69.py
"""

from __future__ import annotations

import pathlib
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import webapp  # noqa: E402
from what.task_runner import TaskRecord, TaskRunner, task_mode  # noqa: E402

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


def main() -> int:
    print("\n== 1. 任务状态结构 ==")
    record = TaskRecord(id="task-x", instruction="读文件", title="测试")
    check("初始状态 running", record.status == "running"
          and record.to_dict()["done"] is False)
    record.status = "cancelled"
    record.cancelled = True
    data = record.to_dict()
    check("取消状态写进 to_dict", data["status"] == "cancelled"
          and data["cancelled"] is True and data["done"] is True)
    check("任务模式默认 chat", task_mode() == "chat", task_mode())

    print("\n== 2. 取消逻辑 ==")
    runner = TaskRunner()
    check("取消不存在的任务 → False", runner.cancel("task-nope") is False)
    # 模拟一个正在跑的任务（不真启动线程）
    rec = TaskRecord(id="task-run", instruction="长任务")
    event = threading.Event()
    runner._tasks["task-run"] = rec
    runner._cancel_events["task-run"] = event
    ok = runner.cancel("task-run")
    check("运行中任务可取消", ok is True and rec.status == "cancelling")
    check("取消事件已置位", event.is_set())
    check("已完成任务不可再取消", runner.cancel("task-run") is False)
    rec.status = "completed"
    check("completed 后取消返回 False", runner.cancel("task-run") is False)
    runner.reset_for_tests()
    check("reset 清空任务", runner.count() == 0)

    print("\n== 3. Web 路由 ==")
    for name in ("api_task_start", "api_task_list", "api_task_cancel"):
        check(f"路由函数 {name}", hasattr(webapp, name))
    paths = {getattr(route, "path", "") for route in webapp.app.routes}
    check("取消路由已注册", "/api/task/cancel" in paths)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
