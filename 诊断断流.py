"""内网断流诊断脚本（纯 Python）。

用法（在运行 agent 的机器上执行）：
    python 诊断断流.py
    python 诊断断流.py --base http://10.0.0.5:8765
    python 诊断断流.py --base http://10.0.0.5:8765 --tab diag-1

会做：
1. 连续 3 次普通对话，记录 done 是否到达、行数、首尾时间；
2. 一次长任务（Shell 等待约 20 秒），记录每个 SSE 行的时间戳、
   最大静默间隔、是否收到心跳（: ping）、是否断流；
3. 调用 /api/tab/events 检查事件回放；
4. 把完整过程写到 output/stream-diagnose-*.log。
"""

from __future__ import annotations

import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent


def arg_value(name: str, default: str = "") -> str:
    try:
        return sys.argv[sys.argv.index(name) + 1]
    except (ValueError, IndexError):
        return default


BASE = arg_value("--base", "http://127.0.0.1:8765").rstrip("/")
TAB = arg_value("--tab", "diag-" + str(int(time.time())))
LOG = ROOT / "output" / f"stream-diagnose-{time.strftime('%Y%m%d-%H%M%S')}.log"
LINES: list[str] = []


def log(text: str) -> None:
    print(text)
    LINES.append(text)


def run_chat(prompt: str, timeout: int = 180) -> dict:
    import httpx

    result = {"done": False, "lines": 0, "gaps": [], "pings": 0, "error": ""}
    last = time.time()
    started = time.time()
    with httpx.stream("POST", f"{BASE}/api/tab/chat",
                      headers={"X-Tab-Id": TAB}, timeout=timeout,
                      json={"message": prompt, "auto_approve": True}) as resp:
        log(f"  HTTP: {resp.status_code} | content-type: {resp.headers.get('content-type')} "
            f"| cache-control: {resp.headers.get('cache-control')} "
            f"| x-accel-buffering: {resp.headers.get('x-accel-buffering')}")
        for line in resp.iter_lines():
            now = time.time()
            gap = now - last
            if gap > 5:
                result["gaps"].append(round(gap, 1))
                log(f"  ! 静默 {gap:.1f}s")
            last = now
            if not line:
                continue
            result["lines"] += 1
            if line.startswith(": ping"):
                result["pings"] += 1
            if line.startswith("data: ") and '"done"' in line:
                result["done"] = True
            if result["lines"] <= 5 or line.startswith(": ping") or '"done"' in line:
                log(f"  [{now - started:6.1f}s] {line[:150]}")
            if result["done"]:
                break
    result["elapsed"] = round(time.time() - started, 1)
    return result


def main() -> int:
    log("=" * 60)
    log(f"内网断流诊断：服务={BASE}  标签页={TAB}")
    log("=" * 60)

    log("\n[1] 普通对话 x3")
    for index in range(3):
        log(f"\n第 {index + 1} 次：")
        try:
            result = run_chat(f"只回答：{index}+1=?", timeout=120)
            log(f"  结果：done={result['done']} 行数={result['lines']} "
                f"耗时={result['elapsed']}s 最大静默={max(result['gaps'] or [0])}s")
        except Exception as exc:  # noqa: BLE001
            log(f"  异常：{type(exc).__name__}: {exc}")

    log("\n[2] 长任务（约 20 秒工具调用），观察心跳和断流")
    try:
        result = run_chat("请运行命令 Start-Sleep -Seconds 20，然后把输出告诉我", timeout=180)
        log(f"  结果：done={result['done']} 行数={result['lines']} 心跳={result['pings']} "
            f"耗时={result['elapsed']}s 静默={result['gaps']}")
        if not result["done"]:
            log("  [x] 没有收到 done：连接被断开")
        elif result["pings"] == 0:
            log("  [x] 没有收到心跳：可能代理没有透传或服务版本不对")
        else:
            log("  [ok] 长任务期间连接保持，且收到心跳")
    except Exception as exc:  # noqa: BLE001
        log(f"  [x] 异常：{type(exc).__name__}: {exc}")

    log("\n[3] 事件回放接口")
    try:
        import httpx

        data = httpx.get(f"{BASE}/api/tab/events?after=0",
                         headers={"X-Tab-Id": TAB}, timeout=30).json()
        log(f"  ok={data.get('ok')} 事件数={len(data.get('events') or [])} "
            f"last={data.get('last')} active={data.get('active')}")
    except Exception as exc:  # noqa: BLE001
        log(f"  [x] 异常：{exc}")

    log("\n[4] 结论建议")
    log("  - 如果普通对话就断：检查浏览器网络/代理是否缓冲或超时，试直连 IP:端口（绕过 nginx/网关）")
    log("  - 如果长任务断但短对话正常：代理 read timeout 太短，需 proxy_read_timeout 300s、proxy_buffering off")
    log("  - 如果心跳为 0：中间设备没有透传，或安装的不是 v65（检查 what/webapp.py 是否含 retry: 3000）")
    log("  - 如果事件回放为空：检查 output/tab-events 目录是否可写")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("\n".join(LINES), encoding="utf-8")
    log(f"\n日志已保存：{LOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
