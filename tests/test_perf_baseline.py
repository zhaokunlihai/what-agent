"""性能基线测试（宽松阈值，防止故障性变慢）。

用法：python tests/test_perf_baseline.py
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROJECT = ROOT if (ROOT / "what").is_dir() else ROOT
sys.path.insert(0, str(PROJECT))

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


def timed(func):
    started = time.monotonic()
    result = func()
    return result, time.monotonic() - started


def main() -> int:
    from what.compact import estimate_tokens
    from what.config import Config
    from what.tools import ToolContext, execute_tool

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_perf_"))
    ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=True))

    print("\n== 1. 启动导入时间 ==")
    code = "import time; t=time.time(); import what; print(round(time.time()-t, 3))"
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          cwd=str(PROJECT), timeout=60)
    try:
        import_time = float(proc.stdout.strip())
    except ValueError:
        import_time = 99.0
    check("import what < 5s", import_time < 5.0, f"{import_time}s")

    print("\n== 2. 大文件读取 ==")
    big_text = tmp / "big_text.txt"
    big_text.write_text(("行内容" * 20 + "\n") * 50000, encoding="utf-8")  # ~10MB
    _result, elapsed = timed(lambda: execute_tool(ctx, "read_file", {"path": "big_text.txt"}))
    check("10MB 文本读取 < 5s", elapsed < 5.0, f"{elapsed:.2f}s")

    big_py = tmp / "big_perf.py"
    lines = []
    for index in range(2000):
        lines.append(f"def func_{index}(x):")
        lines.append(f"    return x + {index}")
    big_py.write_text("\n".join(lines), encoding="utf-8")
    result, elapsed = timed(lambda: execute_tool(ctx, "read_file", {"path": "big_perf.py"}))
    ok, out = result
    check("2000 行 py 结构索引 < 3s", ok and elapsed < 3.0 and "结构索引" in out, f"{elapsed:.2f}s")

    print("\n== 3. 搜索性能 ==")
    for index in range(300):
        (tmp / f"file_{index:03d}.txt").write_text(f"内容 {index}\n", encoding="utf-8")
    _result, elapsed = timed(
        lambda: execute_tool(ctx, "grep", {"pattern": "内容 299", "path": "."})
    )
    check("grep 300 文件 < 5s", elapsed < 5.0, f"{elapsed:.2f}s")

    result, elapsed = timed(
        lambda: execute_tool(ctx, "find_files", {"pattern": "*.txt", "path": "."})
    )
    ok, out = result
    check("find_files 300 文件 < 5s", ok and elapsed < 5.0, f"{elapsed:.2f}s")

    print("\n== 4. PDF 大纲性能 ==")
    try:
        import fitz

        doc = fitz.open()
        for index in range(30):
            page = doc.new_page()
            page.insert_text((72, 72), f"Page {index + 1} content")
        doc.save(str(tmp / "perf.pdf"))
        result, elapsed = timed(lambda: execute_tool(ctx, "read_pdf", {"path": "perf.pdf"}))
        ok, out = result
        check("30 页 PDF 大纲 < 5s", ok and elapsed < 5.0 and "大纲" in out, f"{elapsed:.2f}s")
    except Exception as exc:  # noqa: BLE001
        check("PDF 性能测试可运行", False, f"{type(exc).__name__}: {exc}")

    print("\n== 5. token 估算性能 ==")
    messages = [{"role": "user", "content": "中文字符" * 50000} for _ in range(10)]
    tokens, elapsed = timed(lambda: estimate_tokens(messages))
    check("估算 50 万字符 < 1s", elapsed < 1.0 and tokens > 100000, f"{elapsed:.2f}s / {tokens}")

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
