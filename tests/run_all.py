"""跑全量测试并汇总断言数（v67 起使用）。

每个 tests/test_*.py 都是可直接运行的独立脚本，末尾输出：
    结果: PASS=N  FAIL=M
本脚本依次执行它们，解析 PASS/FAIL，汇总成一份可核对的报告。

用法：
    python tests/run_all.py                # 全量
    python tests/run_all.py -k webapp      # 只跑文件名含 webapp 的
    python tests/run_all.py -j 4           # 4 个并行（默认顺序执行，最稳）
    python tests/run_all.py --timeout 600  # 单文件超时秒数（默认 300）
    python tests/run_all.py --json out.json # 额外把逐文件结果写成 JSON

退出码：0 = 全部通过；1 = 有失败/崩溃/超时。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import time

# Windows 管道默认 GBK，打印 ✅/中文/断言详情会崩；统一改成 UTF-8 不报错。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"
RESULT_RE = re.compile(r"PASS\s*=\s*(\d+)\s+FAIL\s*=\s*(\d+)")


def discover(keyword: str = "") -> list[pathlib.Path]:
    files = sorted(TESTS_DIR.glob("test_*.py"))
    if keyword:
        # 支持 "webapp|presets" 或 "webapp,presets" 多关键字（任一命中即可）
        tokens = [item.strip() for item in keyword.replace(",", "|").split("|") if item.strip()]
        files = [item for item in files if any(token in item.name for token in tokens)]
    return files


def run_one(path: pathlib.Path, timeout: float) -> dict:
    started = time.time()
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        code = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        out = ((exc.stdout or "") if isinstance(exc.stdout, str) else "") + \
              ((exc.stderr or "") if isinstance(exc.stderr, str) else "")
        code = -1
        timed_out = True
    matches = RESULT_RE.findall(out)
    if matches:
        passed, failed = (int(item) for item in matches[-1])
    else:
        passed, failed = 0, 1  # 没打印汇总 = 崩了/导入失败，按失败处理
    if timed_out:
        failed = max(failed, 1)
    if not matches and code != 0:
        failed = max(failed, 1)
    fails = [line.strip() for line in out.splitlines() if "[FAIL]" in line]
    return {
        "file": path.name,
        "pass": passed,
        "fail": failed,
        "exit": code,
        "seconds": round(time.time() - started, 2),
        "timeout": timed_out,
        "fail_lines": fails[:8],
        "tail": out.strip().splitlines()[-12:] if (failed or code != 0) else [],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("-k", "--keyword", default="", help="只跑文件名包含该关键字的测试")
    parser.add_argument("-j", "--jobs", type=int, default=1, help="并行数（默认 1=顺序）")
    parser.add_argument("--timeout", type=float, default=300.0, help="单文件超时秒数")
    parser.add_argument("--json", default="", help="把逐文件结果写入该 JSON 路径")
    parser.add_argument("--verbose", action="store_true", help="失败文件打印最后几行输出")
    args = parser.parse_args()

    files = discover(args.keyword)
    if not files:
        print(f"没有找到测试文件（keyword={args.keyword!r}）")
        return 1
    print(f"共 {len(files)} 个测试文件，开始于 {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 72)

    started = time.time()
    results: list[dict] = []
    if args.jobs > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(run_one, item, args.timeout): item for item in files}
            for future in concurrent.futures.as_completed(futures):
                result = future.result()
                results.append(result)
                _print_line(result)
                if args.verbose and (result["fail"] or result["exit"] != 0):
                    _print_tail(result)
        results.sort(key=lambda item: item["file"])
    else:
        for item in files:
            result = run_one(item, args.timeout)
            results.append(result)
            _print_line(result)
            if args.verbose and (result["fail"] or result["exit"] != 0):
                _print_tail(result)

    total_pass = sum(item["pass"] for item in results)
    total_fail = sum(item["fail"] for item in results)
    crashed = [item["file"] for item in results if item["fail"] and not item["pass"]]
    elapsed = time.time() - started
    print("=" * 72)
    print(f"总计：{len(results)} 文件 / 断言 PASS={total_pass} FAIL={total_fail} / "
          f"耗时 {elapsed:.1f}s")
    if crashed:
        print(f"崩溃或零断言文件（{len(crashed)}）：{', '.join(crashed)}")
    bad = [item["file"] for item in results if item["fail"]]
    if bad:
        print(f"有失败的文件（{len(bad)}）：{', '.join(bad)}")
    else:
        print("结论：全绿 ✅")

    report = {
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_seconds": round(elapsed, 1),
        "files": len(results),
        "pass": total_pass,
        "fail": total_fail,
        "results": results,
    }
    if args.json:
        target = pathlib.Path(args.json)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"逐文件结果已写入 {target}")
    return 0 if total_fail == 0 else 1


def _print_line(result: dict) -> None:
    mark = "PASS" if result["fail"] == 0 and result["exit"] == 0 else "FAIL"
    print(f"[{mark}] {result['file']:<34} 断言 {result['pass']:>3}/{result['pass'] + result['fail']:<3} "
          f"{result['seconds']:>6.1f}s" + ("  (超时)" if result["timeout"] else ""))


def _print_tail(result: dict) -> None:
    for line in result["tail"]:
        print("       | " + line[:200])
    for line in result["fail_lines"]:
        print("       ! " + line[:200])


if __name__ == "__main__":
    raise SystemExit(main())
