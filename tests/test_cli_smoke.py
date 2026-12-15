"""CLI 冒烟测试：参数解析、错误提示、交互退出。

用法：python tests/test_cli_smoke.py
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROJECT = ROOT if (ROOT / "what").is_dir() else ROOT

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


def run(args: list[str], env: dict | None = None, stdin: str | None = None,
        cwd: str | None = None) -> subprocess.CompletedProcess:
    full_env = dict(os.environ)
    full_env.setdefault("PYTHONUTF8", "1")
    full_env.setdefault("DEEPSEEK_API_KEY", "test-key")  # 干净解压目录没有 .env，测试用假 key
    full_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "what", *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=full_env,
        cwd=cwd or str(PROJECT),
        timeout=60,
    )


def main() -> int:
    print("\n== 1. 基础参数 ==")
    result = run(["--version"])
    check("--version", result.returncode == 0 and ("what" in result.stdout.lower() or "dsagent" in result.stdout.lower()),
          result.stdout.strip()[:60])

    result = run(["--help"])
    check("--help 正常", result.returncode == 0 and "用法" in result.stdout or "--batch" in result.stdout,
          result.stdout[:60])
    check("--help 提到批量/压测", "--batch" in result.stdout and "--stress" in result.stdout)

    print("\n== 2. 错误提示友好（不抛堆栈） ==")
    result = run(["--resume", "no-such-session-id"])
    output = result.stdout + result.stderr
    check("恢复不存在会话提示", result.returncode == 1 and "找不到" in output, output.strip()[:80])
    check("没有 Python 堆栈", "Traceback" not in output)

    result = run(["--batch", "no-such-tasks-file.jsonl", "--no-mcp"])
    output = result.stdout + result.stderr
    check("批量任务文件不存在提示", result.returncode != 0 and "不存在" in output, output.strip()[:80])
    check("批量错误无堆栈", "Traceback" not in output)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_cli_"))
    result = run(["--cwd", str(tmp / "no-such-dir"), "--no-mcp"])
    output = result.stdout + result.stderr
    check("工作目录不存在提示", result.returncode != 0 and "工作目录不存在" in output,
          output.strip()[:80])

    print("\n== 3. 交互模式退出 ==")
    result = run(["--no-mcp", "--no-color"], stdin="exit\n")
    check("exit 正常退出", result.returncode == 0, (result.stdout + result.stderr)[-80:])

    result = run(["--no-mcp", "--no-color"], stdin="")
    check("EOF 不崩溃", result.returncode == 0, (result.stdout + result.stderr)[-80:])

    print("\n== 4. 会话列表命令 ==")
    result = run(["--list-sessions"])
    check("--list-sessions 正常", result.returncode == 0 and ("会话" in result.stdout or "没有" in result.stdout),
          result.stdout.strip()[:60])

    print("\n== 5. 交互命令 ==")
    commands = (
        "/help\n/id\n/model\n/stats\n/sessions\n/allow run_shell\n"
        "/search zzz_no_match_xyz\n/memory\n/exit\n"
    )
    result = run(["--no-mcp", "--no-color"], stdin=commands)
    output = result.stdout + result.stderr
    check("交互命令正常退出", result.returncode == 0, output[-60:])
    check("/help 有命令清单", "可用命令" in output and "/compact" in output)
    check("/id 显示会话", "会话 ID" in output or "session-" in output)
    check("/model 显示模型", "模型" in output and "deepseek" in output.lower())
    check("/stats 显示指标", "轮" in output and ("步" in output or "工具" in output))
    check("/allow 生效提示", "允许" in output)
    check("/search 无匹配提示", "没有找到匹配的会话" in output, output[-200:])
    check("/memory 有输出", ("长期记忆" in output) or ("还没有长期记忆" in output), output[-200:])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

