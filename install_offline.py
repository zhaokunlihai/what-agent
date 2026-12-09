"""离线安装 dsagent 的全部 Python 依赖。

用法：
    python install_offline.py            # 交互式（双击/直接运行，结束会暂停）
    python install_offline.py --yes       # 不询问，直接安装
    python install_offline.py --dry-run   # 只检查环境并打印将执行的命令，不安装
    python install_offline.py --no-pause  # 跑完不暂停（脚本/CI 用）

前置条件：把 dsagent-offline-wheels-*.zip 解压到项目根目录，得到 offline-wheels/。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# 编码统一 UTF-8（Windows 控制台/管道默认 GBK 会让中文/✅ 崩）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent


def find_python() -> Path:
    candidates = [
        ROOT / "python312" / "python.exe",
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT / ".venv" / "bin" / "python",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return Path(sys.executable)


def pause(message: str = "按回车退出…") -> None:
    if "--no-pause" in sys.argv:
        return
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            input(message)
    except (EOFError, KeyboardInterrupt, OSError):
        pass


def main() -> int:
    print("=" * 60)
    print("dsagent 离线依赖安装")
    print("=" * 60)

    # v67：主 wheel 包 + 增量 wheel 包（WebSocket/pywebview 桌面壳）都支持。
    # 用户可只解压 v67 更新包（里面自带 offline-wheels-addon/），不必重新下载 256MB 主包。
    wheel_dirs = [
        path for path in (
            ROOT / "offline-wheels",
            ROOT / "output" / "offline-wheels",
            ROOT / "offline-wheels-addon",
            ROOT / "output" / "offline-wheels-addon",
            ROOT / "offline-wheels-addon-v67",
            ROOT / "output" / "offline-wheels-addon-v67",
        ) if path.is_dir()
    ]
    wheels = wheel_dirs[0] if wheel_dirs else ROOT / "offline-wheels"
    requirements = ROOT / "requirements.txt"
    if not wheel_dirs:
        print("[x] 没有找到 offline-wheels 目录。")
        print("    请先把 dsagent-offline-wheels-*.zip 解压到：")
        print(f"    {ROOT}")
        print("    解压后应得到：offline-wheels/（里面是 100+ 个 .whl 文件）")
        print("    （v67 新增依赖的增量包 offline-wheels-addon/ 放在同目录即可，本脚本会自动带上）")
        pause()
        return 1
    if not requirements.is_file():
        print(f"[x] 没有找到 requirements.txt：{requirements}")
        pause()
        return 1

    python = find_python()
    print(f"项目目录：{ROOT}")
    print(f"使用 Python：{python}")
    try:
        version = subprocess.run([str(python), "-c", "import sys; print(sys.version.split()[0])"],
                                 capture_output=True, text=True, timeout=30,
                                 encoding="utf-8", errors="replace").stdout.strip()
        if version:
            print(f"Python 版本：{version}")
    except Exception:  # noqa: BLE001
        pass

    wheel_count = sum(len(list(path.glob("*.whl"))) for path in wheel_dirs)
    print(f"离线轮子：{wheel_count} 个（目录：{', '.join(str(item.name) for item in wheel_dirs)}）")
    if wheel_count == 0:
        print("[x] 离线轮子目录是空的，请重新解压轮子包。")
        pause()
        return 1

    cmd = [str(python), "-m", "pip", "install", "--no-index"]
    for path in wheel_dirs:
        cmd += ["--find-links", str(path)]
    cmd += ["-r", str(requirements)]
    print("\n将执行：")
    print("  " + " ".join(cmd))
    if "--dry-run" in sys.argv:
        print("\n[dry-run] 只检查环境，不执行安装。")
        return 0

    if "--yes" not in sys.argv and sys.stdin is not None and sys.stdin.isatty():
        answer = input("\n确认安装？[Y/n] ").strip().lower()
        if answer not in ("", "y", "yes"):
            print("已取消。")
            return 0

    print("\n开始安装（输出较长，请稍等）…\n")
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode == 0:
        print("\n[ok] 离线依赖安装完成。")
        print("下一步：双击「检查离线OCR.cmd」或运行 python check_ocr.py")
    else:
        print(f"\n[x] 安装失败（退出码 {result.returncode}）。")
        print("    常见原因：Python 不是 3.12/64 位；offline-wheels 不完整；权限不足。")
        return_code = result.returncode
        pause()
        return return_code
    pause()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
