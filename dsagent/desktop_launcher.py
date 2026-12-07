"""v67 桌面壳 exe 启动器（PyInstaller 打包入口）。

设计：
- exe 本体只是一个"启动器"，不打包 dsagent 的全部依赖（内网机器本来就有 .venv/便携 Python）；
- 双击后在项目根目录找 Python（.venv / python312 / py 启动器），运行 `python -m dsagent.desktop`；
- 找到 pywebview 窗口由 desktop.py 负责；本启动器只负责找到环境、给出可读错误、失败弹窗 + 写日志；
- 传参原样透传：`DSAGENT-Desktop.exe --smoke`、`--port 8790`、`--browser` 等。

打包命令（在项目根目录执行）：
    .venv\\Scripts\\python.exe -m PyInstaller --onefile --noconsole --clean ^
        --name DSAGENT-Desktop --distpath output\\exe-dist --workpath output\\exe-build ^
        --specpath output\\exe-build dsagent\\desktop_launcher.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

EXE_TITLE = "dsagent 桌面版"
LOG_REL = Path("output") / "desktop-launcher.log"


def _log_path(root: Path) -> Path:
    try:
        target = root / LOG_REL
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    except OSError:
        return Path(os.environ.get("TEMP", ".")) / "dsagent-desktop-launcher.log"


def _log(root: Path, text: str) -> None:
    try:
        with _log_path(root).open("a", encoding="utf-8") as handle:
            import time

            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        pass


def _show_error(title: str, message: str) -> None:
    """无控制台时弹 Windows 消息框，避免"双击没反应"。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)
    except Exception:  # noqa: BLE001
        pass


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        # exe 正常放项目根目录；也允许放在根目录下一层子目录
        for candidate in (base, base.parent):
            if (candidate / "dsagent" / "desktop.py").is_file():
                return candidate
        return base
    return Path(__file__).resolve().parent.parent


def find_python(root: Path) -> str:
    # 排障用：DSAGENT_PYTHON=C:\path\python.exe 可强制指定解释器
    override = (os.environ.get("DSAGENT_PYTHON") or "").strip()
    if override and Path(override).is_file():
        return override
    candidates = [
        root / ".venv" / "Scripts" / "python.exe",
        root / "python312" / "python.exe",
        root / ".venv" / "bin" / "python",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return ""


def _popen_python(command: list[str], root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=str(root), text=True,
                          encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = project_root()
    _log(root, f"启动器：root={root} args={args}")
    desktop_module = root / "dsagent" / "desktop.py"
    if not desktop_module.is_file():
        _log(root, "找不到 dsagent/desktop.py")
        _show_error(
            EXE_TITLE,
            "找不到 dsagent\\desktop.py。\n\n"
            "请把本 exe 放在 dsagent 项目根目录（和 run-web.cmd 同一文件夹）后再双击。",
        )
        return 2

    python = find_python(root)
    attempts: list[list[str]] = []
    if python:
        # 跳过"和 exe 自己一样"的解释器（冻结时 sys.executable 是 exe 本身）
        if not (getattr(sys, "frozen", False) and Path(python).resolve() == Path(sys.executable).resolve()):
            attempts.append([python, "-m", "dsagent.desktop", *args])
    attempts.extend([
        ["py", "-3.12", "-m", "dsagent.desktop", *args],
        ["py", "-3", "-m", "dsagent.desktop", *args],
    ])

    last_error = ""
    for command in attempts:
        _log(root, "执行：" + " ".join(command))
        try:
            proc = _popen_python(command, root)
        except FileNotFoundError as exc:
            last_error = f"{command[0]} 不存在：{exc}"
            _log(root, "失败：" + last_error)
            continue
        except OSError as exc:
            last_error = f"{command[0]} 启动失败：{exc}"
            _log(root, "失败：" + last_error)
            continue
        if proc.returncode == 0:
            _log(root, "桌面程序正常退出")
            return 0
        last_error = f"退出码 {proc.returncode}"
        _log(root, "失败：" + last_error)
        # 参数错误等"明确失败"不再换解释器重试
        if proc.returncode == 2:
            break

    message = (
        "桌面版启动失败。\n\n"
        f"原因：{last_error or '找不到可用的 Python 环境'}\n\n"
        "请确认：\n"
        "1) exe 与 dsagent 项目在同一个文件夹（旁边有 dsagent\\、run-web.cmd）；\n"
        "2) 已绑定 Python（双击 bind-python.cmd）或存在 .venv\\Scripts\\python.exe；\n"
        "3) 先试试 run-web.cmd 能不能启动。\n\n"
        f"详细日志：{ _log_path(root) }"
    )
    _log(root, message)
    _show_error(EXE_TITLE, message)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
