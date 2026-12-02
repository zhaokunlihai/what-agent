"""停止任务：终止 shell 子进程树。"""
from __future__ import annotations

import pathlib
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent.config import Config
from dsagent.tools import ToolContext, tool_run_shell

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_stop_"))
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)

    ctx = ToolContext(cfg)
    out = tool_run_shell(ctx, "Write-Output hello-stop")
    check("普通命令正常", "hello-stop" in out, out[:60])

    ctx = ToolContext(cfg)
    ctx.cancel_event = threading.Event()
    timer = threading.Timer(0.8, ctx.cancel_event.set)
    timer.start()
    started = time.monotonic()
    out = tool_run_shell(ctx, "Start-Sleep -Seconds 30")
    took = time.monotonic() - started
    timer.cancel()
    check("停止后命令快速返回", took < 10, f"{took:.1f}s")
    check("输出标记已停止", "已停止" in out, out[:100])
    check("输出含终止说明", "子进程" in out or "终止" in out, out[:100])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
