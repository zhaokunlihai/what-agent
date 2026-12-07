"""dsagent 桌面壳：用 pywebview 原生窗口打开现有的 Web 控制台。

设计目标：**不复制、不改写任何 Web 功能**——窗口里加载的就是
``dsagent.webapp`` 提供的同一个页面（对话/上传/文件预览/任务面板/会话/模板/
OCR/DB/远程等能力全部保留），桌面壳只负责三件事：

1. 探测后端：目标地址已经是 dsagent 服务（``/api/tab/info`` 或首页特征）就直接复用，
   绝不抢端口、也不杀别人的进程；
2. 必要时启动后端：用 **subprocess** 运行 ``python -m dsagent.webapp``
   （选 subprocess 而不是 uvicorn.Server 子线程的理由见 docs/desktop-shell.md：
   与 GUI 主线程/asyncio 隔离、进程级可靠清理、与 run-web.cmd 行为完全一致、
   后端崩溃不拖死窗口）；
3. 退出清理：只结束"本次自己启动的"后端子进程；复用的已有服务保持运行。

CLI 用法::

    python -m dsagent.desktop                  # 打开桌面窗口（默认 127.0.0.1:8765）
    python -m dsagent.desktop --port 8766      # 换端口（自动起后端）
    python -m dsagent.desktop --no-backend     # 只探测，不起后端
    python -m dsagent.desktop --url http://127.0.0.1:8765/   # 指定要加载的地址
    python -m dsagent.desktop --smoke          # 自检：不创建窗口、不启动后端
    python -m dsagent.desktop --dry-run        # 只打印计划，不做任何事
    python -m dsagent.desktop --browser        # 用系统默认浏览器打开

环境变量：``DSAGENT_DESKTOP_PORT`` / ``DSAGENT_DESKTOP_HOST`` /
``DSAGENT_DESKTOP_URL`` / ``DSAGENT_DESKTOP_NO_BACKEND``。

详细说明见 ``docs/desktop-shell.md``。
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_TITLE = "dsagent 桌面版"

#: 等后端就绪的默认上限（需求：轮询 <= 15s）
BACKEND_WAIT_TIMEOUT = 15.0
#: 单次 HTTP 探测超时（需求：1~2s）
PROBE_TIMEOUT = 1.5
#: 后端启动/失败诊断日志（项目约定：产物都放 output/）
BACKEND_LOG_NAME = "desktop-backend.log"

#: 页面里能证明"这是 dsagent 控制台"的特征串（取首页标题/登录页关键词，避免误判）
DSAGENT_PAGE_MARKERS = ("本地智能助手", "dsagent 控制台", "what ·")
#: 访问口令登录页的特征（设置了 DSAGENT_WEB_TOKEN 时后端返回 401）
AUTH_PAGE_MARKER = "访问口令"

WEBVIEW2_DOWNLOAD_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
#: WebView2 Runtime 在 EdgeUpdate 里的固定 Client GUID
WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_GUID_KEYS = (WEBVIEW2_CLIENT_GUID,)

_ACTIVE_BACKENDS: list["BackendHandle"] = []
_ACTIVE_LOCK = threading.Lock()


class DesktopError(RuntimeError):
    """桌面壳可预期的错误（会转成中文提示 + 退出码 1，不甩 traceback）。"""


# ============================================================== 配置解析


@dataclass
class DesktopConfig:
    """一次桌面壳启动的完整配置。"""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    url: str = ""
    url_explicit: bool = False
    no_backend: bool = False
    browser: bool = False
    smoke: bool = False
    dry_run: bool = False
    title: str = DEFAULT_TITLE
    wait_timeout: float = BACKEND_WAIT_TIMEOUT
    probe_timeout: float = PROBE_TIMEOUT

    @property
    def probe_host(self) -> str:
        """探测/连接用的地址：监听 0.0.0.0 时要探测 127.0.0.1。"""
        host = (self.host or "").strip()
        if host in ("", "0.0.0.0", "::", "*"):
            return "127.0.0.1"
        return host

    @property
    def local_url(self) -> str:
        """本机后端地址（由 host/port 拼出来，用于等就绪）。"""
        return local_url(self.host, self.port)

    @property
    def probe_url(self) -> str:
        """探测已有服务的地址：显式 --url 用 --url，否则用本机地址。"""
        return self.url if self.url_explicit else self.local_url


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_flag(name: str) -> bool:
    value = _env(name).lower()
    return value in ("1", "true", "yes", "on", "y")


def _env_int(name: str) -> int | None:
    value = _env(name)
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        raise DesktopError(f"环境变量 {name} 不是合法数字：{value!r}（应为 1-65535 的端口）") from None


def _port_arg(value: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"端口必须是数字，收到：{value!r}") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"端口必须在 1-65535 之间，收到：{port}")
    return port


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数（只做解析，不读写网络/文件）。"""
    parser = argparse.ArgumentParser(
        prog="python -m dsagent.desktop",
        description="dsagent 桌面壳：用 pywebview 原生窗口打开 Web 控制台，自动探测/启动后端。",
        epilog=(
            "环境变量：DSAGENT_DESKTOP_PORT / DSAGENT_DESKTOP_HOST / DSAGENT_DESKTOP_URL / "
            "DSAGENT_DESKTOP_NO_BACKEND。\n完整说明见 docs/desktop-shell.md。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--port", type=_port_arg, default=None,
                        help=f"后端端口（默认 {DEFAULT_PORT}；也可用环境变量 DSAGENT_DESKTOP_PORT）")
    parser.add_argument("--host", default=None,
                        help=f"后端监听地址（默认 {DEFAULT_HOST}；也可用环境变量 DSAGENT_DESKTOP_HOST）")
    parser.add_argument("--url", default=None,
                        help="直接指定要加载/探测的 URL（复用已有服务时用；默认按 host:port 拼）")
    parser.add_argument("--no-backend", action="store_true",
                        help="只连接已有后端，绝不自动启动（环境变量 DSAGENT_DESKTOP_NO_BACKEND=1）")
    parser.add_argument("--smoke", action="store_true",
                        help="自检：检查依赖/WebView2/后端探测逻辑后退出（不创建窗口、不启动后端）")
    parser.add_argument("--dry-run", action="store_true",
                        help="试运行：只打印启动计划，不创建窗口、不启动后端")
    parser.add_argument("--browser", action="store_true",
                        help="不创建桌面窗口，直接用系统默认浏览器打开")
    parser.add_argument("--backend-only", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> DesktopConfig:
    """把 CLI + 环境变量合并成 DesktopConfig（CLI 优先）。"""
    raw_url = (args.url or _env("DSAGENT_DESKTOP_URL") or "").strip()
    url_explicit = bool(raw_url)
    url = normalize_url(raw_url) if raw_url else ""

    host = (args.host or _env("DSAGENT_DESKTOP_HOST") or "").strip()
    port = args.port if args.port is not None else _env_int("DSAGENT_DESKTOP_PORT")

    parsed_host = ""
    parsed_port = 0
    if url:
        parts = urllib.parse.urlsplit(url)
        parsed_host = parts.hostname or ""
        try:
            parsed_port = parts.port or 0
        except ValueError:
            raise DesktopError(f"--url 里的端口不合法：{url}") from None

    if not host:
        host = parsed_host or DEFAULT_HOST
    if port is None:
        port = parsed_port or DEFAULT_PORT
    if not 1 <= int(port) <= 65535:
        raise DesktopError(f"端口必须在 1-65535 之间，收到：{port}")
    if not url:
        url = local_url(host, int(port))

    return DesktopConfig(
        host=host,
        port=int(port),
        url=url,
        url_explicit=url_explicit,
        no_backend=bool(args.no_backend or _env_flag("DSAGENT_DESKTOP_NO_BACKEND")),
        browser=bool(args.browser),
        smoke=bool(args.smoke),
        dry_run=bool(args.dry_run),
    )


# ============================================================== URL / 探测


def normalize_url(url: str) -> str:
    """补 scheme、补路径，保证拼探测路径时不会缺斜杠。"""
    text = (url or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    parts = urllib.parse.urlsplit(text)
    if not parts.netloc:
        raise DesktopError(f"URL 不合法（缺少主机名）：{url!r}")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def local_url(host: str, port: int) -> str:
    """按监听地址拼出"本机可访问"的 URL；0.0.0.0/:: 映射到 127.0.0.1。"""
    use_host = (host or "").strip() or DEFAULT_HOST
    if use_host in ("0.0.0.0", "::", "*"):
        use_host = "127.0.0.1"
    if ":" in use_host and not use_host.startswith("[") and use_host.count(":") > 1:
        use_host = f"[{use_host}]"
    return f"http://{use_host}:{int(port)}/"


def probe_urls(url: str) -> list[str]:
    """探测顺序：先 /api/tab/info（强特征 JSON），再首页（标题/口令页特征）。"""
    parts = urllib.parse.urlsplit(url)
    base = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))
    candidates = [base.rstrip("/") + "/api/tab/info", base]
    ordered: list[str] = []
    for candidate in candidates:
        if candidate not in ordered:
            ordered.append(candidate)
    return ordered


def http_get(url: str, timeout: float = PROBE_TIMEOUT) -> tuple[int, str, str]:
    """GET 一个地址，返回 (status, body, error)；不抛异常，连不上返回 status=0。"""
    request = urllib.request.Request(
        url, method="GET", headers={"User-Agent": "dsagent-desktop/1.0", "Accept": "*/*"}
    )
    try:
        with urllib.request.urlopen(request, timeout=max(0.2, float(timeout))) as response:
            raw = response.read(400_000)
            return int(response.status), raw.decode("utf-8", "replace"), ""
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(400_000)
        except Exception:  # noqa: BLE001
            raw = b""
        return int(exc.code), raw.decode("utf-8", "replace"), f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - 探测失败是常态（端口还没起来）
        return 0, "", f"{type(exc).__name__}: {exc}"


def _looks_like_dsagent_page(body: str) -> bool:
    if not body:
        return False
    head = body[:400_000]
    return any(marker in head for marker in DSAGENT_PAGE_MARKERS) or AUTH_PAGE_MARKER in head


def _url_host_port(url: str) -> tuple[str, int | None]:
    """从 URL 里解析 host/port（https 默认 443，http 默认 80）。"""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "", None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return host, int(port)


def probe_dsagent(url: str, timeout: float = PROBE_TIMEOUT) -> dict[str, Any] | None:
    """判断 url 上是不是一个 dsagent 后端。

    返回 None 表示"不是/连不上"；否则返回::

        {"url": 原始地址, "endpoint": 命中的探测地址, "info": /api/tab/info 的 JSON,
         "auth_required": 是否需要访问口令}
    """
    if not url:
        return None
    # 快速 TCP 预检：端口没开就不用再等两个 HTTP 超时（有防火墙静默丢包的机器上
    # 连一个空闲端口要等满 timeout，会让桌面壳启动白等好几秒）。
    host, port = _url_host_port(url)
    if host and port is not None and not port_open(host, port, timeout=min(0.4, max(0.15, timeout))):
        return None
    for candidate in probe_urls(url):
        status, body, _error = http_get(candidate, timeout)
        if status == 200:
            data: Any = None
            try:
                data = json.loads(body)
            except (ValueError, TypeError):
                data = None
            if isinstance(data, dict) and any(
                key in data for key in ("model", "workspace", "tab_id", "session_id")
            ):
                return {"url": url, "endpoint": candidate, "info": data, "auth_required": False}
            if isinstance(data, dict) and AUTH_PAGE_MARKER in str(data.get("error") or ""):
                return {"url": url, "endpoint": candidate, "info": data, "auth_required": True}
            if _looks_like_dsagent_page(body):
                return {"url": url, "endpoint": candidate, "info": {}, "auth_required": False}
        elif status in (401, 403) and _looks_like_dsagent_page(body):
            return {"url": url, "endpoint": candidate, "info": {}, "auth_required": True}
    return None


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """端口上是否有进程在监听（能建立 TCP 连接）。"""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def find_free_port(host: str = "127.0.0.1") -> int:
    """让系统分配一个当前空闲的 TCP 端口（关掉 socket 后返回）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def wait_port_released(host: str, port: int, timeout: float = 8.0) -> bool:
    """等端口不再可连接（后端进程退出后 OS 释放监听）。"""
    deadline = time.monotonic() + max(0.1, float(timeout))
    while time.monotonic() < deadline:
        if not port_open(host, port, timeout=0.3):
            return True
        time.sleep(0.1)
    return not port_open(host, port, timeout=0.3)


# ============================================================== WebView2 检测


def _webview2_registry_version() -> str:
    """从 EdgeUpdate 注册表读 WebView2 Runtime 版本；读不到返回空串。"""
    if os.name != "nt":
        return ""
    try:
        import winreg  # noqa: PLC0415 - 仅 Windows 需要
    except ImportError:
        return ""
    locations = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients"),
    )
    versions: list[str] = []
    for hive, path in locations:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with key:
            try:
                subkey_count = winreg.QueryInfoKey(key)[0]
            except OSError:
                subkey_count = 0
            for index in range(subkey_count):
                try:
                    name = winreg.EnumKey(key, index)
                except OSError:
                    continue
                try:
                    with winreg.OpenKey(key, name) as subkey:
                        display = ""
                        try:
                            display = str(winreg.QueryValueEx(subkey, "name")[0])
                        except OSError:
                            pass
                        version = ""
                        try:
                            version = str(winreg.QueryValueEx(subkey, "pv")[0]).strip()
                        except OSError:
                            pass
                        matches_name = "WebView2" in display
                        matches_guid = any(guid.lower() in (name or "").lower() for guid in WEBVIEW2_GUID_KEYS)
                        if (matches_name or matches_guid) and version and version != "0.0.0.0":
                            versions.append(version)
                except OSError:
                    continue
    if not versions:
        return ""
    try:
        return sorted(versions, key=_version_tuple)[-1]
    except (TypeError, ValueError):
        return versions[-1]


def _version_tuple(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in str(text).split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _webview2_exe_path() -> str:
    """按文件系统兜底：找 msedgewebview2.exe（固定版本/Folder 部署时注册表可能没有）。"""
    roots = (
        os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)",
        os.environ.get("ProgramFiles") or r"C:\Program Files",
        os.environ.get("LOCALAPPDATA") or "",
    )
    candidates: list[Path] = []
    for root in roots:
        if not root:
            continue
        base = Path(root) / "Microsoft" / "EdgeWebView" / "Application"
        if not base.is_dir():
            continue
        candidates.append(base / "msedgewebview2.exe")
        try:
            candidates.extend(base.glob("*/msedgewebview2.exe"))
        except OSError:
            continue
    existing = [item for item in candidates if item.is_file()]
    if not existing:
        return ""
    existing.sort(key=lambda item: str(item), reverse=True)
    return str(existing[0])


def webview2_available() -> tuple[bool, str]:
    """检测 WebView2 Runtime，返回 (是否可用, 说明)。

    检测顺序：注册表（EdgeUpdate Clients 里的 WebView2 Runtime）→
    文件系统（msedgewebview2.exe）；非 Windows 平台直接视为可用（pywebview 用系统原生后端）。
    """
    if os.name != "nt":
        return True, f"非 Windows 平台（{platform.system()}），不检查 WebView2"
    version = _webview2_registry_version()
    if version:
        return True, f"WebView2 Runtime {version}"
    exe_path = _webview2_exe_path()
    if exe_path:
        return True, f"WebView2 Runtime（{exe_path}）"
    return False, "未检测到 Microsoft Edge WebView2 Runtime"


def webview2_missing_hint() -> str:
    """WebView2 缺失时的中文提示（含下载地址和降级说明）。"""
    return (
        "未检测到 Microsoft Edge WebView2 Runtime，无法创建桌面窗口。\n"
        f"  下载安装（选 Evergreen Runtime）：{WEBVIEW2_DOWNLOAD_URL}\n"
        "  Win10 / Win11 一般自带；Windows Server、精简版系统需要手动安装。\n"
        "  安装后重新双击 desktop.cmd 即可使用桌面窗口；"
        "本次已自动改用系统默认浏览器打开同一页面（功能不受影响）。"
    )


# ============================================================== 后端子进程


@dataclass
class BackendHandle:
    """一次后端会话：可能是复用已有服务，也可能是本次启动的子进程。"""

    url: str
    proc: subprocess.Popen | None = None
    started: bool = False
    reused: bool = False
    info: dict[str, Any] = field(default_factory=dict)
    log_path: Path | None = None
    log_file: Any = None
    job_handle: int = 0
    pid: int = 0

    @property
    def owned(self) -> bool:
        """是否是"本次启动、退出时要负责关闭"的后端。"""
        return bool(self.started and self.proc is not None)


def backend_log_path() -> Path:
    return ROOT / "output" / BACKEND_LOG_NAME


def backend_command(host: str, port: int) -> list[str]:
    """后端启动命令。

    源码运行：``sys.executable -m dsagent.webapp``（与 run-web.cmd 完全同一条路）；
    PyInstaller 打包后 ``sys.executable`` 是 exe 自身，改用内部参数 ``--backend-only``
    复用同一个 exe 起后端（见 docs/desktop-shell.md 的打包指引）。
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, "--backend-only", "--host", host, "--port", str(port)]
    return [sys.executable, "-m", "dsagent.webapp"]


def _child_env(host: str, port: int) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "DSAGENT_WEB_HOST": host,
            "DSAGENT_WEB_PORT": str(int(port)),
            "DSAGENT_DESKTOP_MANAGED": "1",
            # 日志走文件，必须无缓冲，否则子进程被强杀时丢日志（排障全靠它）
            "PYTHONUNBUFFERED": "1",
        }
    )
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


# --- Windows Job Object：父进程被强杀（关控制台窗口）时连带结束后端，避免孤儿进程 ---

_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


def _assign_kill_on_close_job(proc: subprocess.Popen) -> int:
    """把子进程放进"句柄全关就杀掉"的 Job Object；失败返回 0（不影响主流程）。"""
    if os.name != "nt" or proc is None:
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        kernel32.SetInformationJobObject.restype = ctypes.c_bool
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.AssignProcessToJobObject.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return 0
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        ):
            kernel32.CloseHandle(job)
            return 0
        if not kernel32.AssignProcessToJobObject(job, ctypes.c_void_p(int(proc._handle))):  # noqa: SLF001
            kernel32.CloseHandle(job)
            return 0
        return int(job)
    except Exception:  # noqa: BLE001 - 尽力而为的保险丝
        return 0


def _close_job(handle: BackendHandle) -> None:
    if os.name != "nt" or not handle.job_handle:
        return
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        kernel32.CloseHandle(ctypes.c_void_p(handle.job_handle))
    except Exception:  # noqa: BLE001
        pass
    finally:
        handle.job_handle = 0


def _tail_text(path: Path | None, lines: int = 25) -> str:
    if not path:
        return ""
    try:
        path = Path(path)
        if not path.is_file():
            return ""
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    rows = [row.rstrip() for row in text.splitlines() if row.strip()]
    return "\n".join(rows[-max(1, int(lines)):])


def _backend_failure_hint(log_path: Path | None) -> str:
    tail = _tail_text(log_path)
    rows = ["诊断信息："]
    if tail:
        rows.append(f"--- 后端日志 {Path(log_path).name if log_path else ''} 最后几行 ---")
        rows.append(tail)
    else:
        rows.append("（后端没有输出日志：可能启动太慢、被安全软件拦截，或 Python 环境缺依赖）")
    rows.append("常见原因：1) 模型还没配置 → 先运行 start-cli.cmd model；2) 端口被占用；3) 依赖缺失。")
    if log_path:
        rows.append(f"完整日志：{log_path}")
    return "\n".join(rows)


def _launch_backend(host: str, port: int, log_path: Path | None = None) -> BackendHandle:
    log = Path(log_path) if log_path else backend_log_path()
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    log_file = open(log, "a", encoding="utf-8", errors="replace")
    log_file.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动后端 {host}:{port} =====\n")
    log_file.flush()
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.Popen(
            backend_command(host, int(port)),
            cwd=str(ROOT),
            env=_child_env(host, int(port)),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
    except Exception:
        log_file.close()
        raise
    handle = BackendHandle(
        url=local_url(host, int(port)),
        proc=proc,
        started=True,
        log_path=log,
        log_file=log_file,
        pid=int(proc.pid),
    )
    handle.job_handle = _assign_kill_on_close_job(proc)
    with _ACTIVE_LOCK:
        _ACTIVE_BACKENDS.append(handle)
    return handle


def wait_for_backend(
    url: str,
    timeout: float = BACKEND_WAIT_TIMEOUT,
    *,
    proc: subprocess.Popen | None = None,
    log_path: Path | None = None,
) -> dict[str, Any]:
    """轮询目标地址直到就绪（默认上限 15s）；失败抛 DesktopError（含日志尾巴）。"""
    deadline = time.monotonic() + max(0.1, float(timeout))
    while True:
        if proc is not None:
            code = proc.poll()
            if code is not None:
                raise DesktopError(
                    f"后端进程已退出（退出码 {code}），无法就绪。\n{_backend_failure_hint(log_path)}"
                )
        found = probe_dsagent(url, timeout=min(PROBE_TIMEOUT, 1.5))
        if found:
            return found
        if time.monotonic() >= deadline:
            raise DesktopError(
                f"等后端就绪超时（{float(timeout):.0f} 秒）。\n{_backend_failure_hint(log_path)}"
            )
        time.sleep(0.25)


def start_backend(
    host: str,
    port: int,
    *,
    wait_timeout: float = BACKEND_WAIT_TIMEOUT,
    log_path: Path | None = None,
) -> BackendHandle:
    """启动后端子进程并等它就绪；失败会自动清理自己启动的进程后再抛错。"""
    handle = _launch_backend(host, int(port), log_path=log_path)
    try:
        found = wait_for_backend(
            local_url(host, int(port)),
            wait_timeout,
            proc=handle.proc,
            log_path=handle.log_path,
        )
    except BaseException:
        stop_backend(handle)
        raise
    handle.info = dict(found.get("info") or {})
    return handle


def stop_backend(handle: BackendHandle | None, *, timeout: float = 8.0) -> bool:
    """只关闭"本次启动的"后端；复用的已有服务返回 False（绝不去动它）。"""
    if handle is None or not handle.owned:
        return False
    proc = handle.proc
    assert proc is not None
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass
    try:
        if handle.log_file is not None:
            handle.log_file.close()
    except OSError:
        pass
    handle.log_file = None
    _close_job(handle)
    handle.started = False
    with _ACTIVE_LOCK:
        if handle in _ACTIVE_BACKENDS:
            _ACTIVE_BACKENDS.remove(handle)
    return True


def _cleanup_all_backends() -> None:
    for handle in list(_ACTIVE_BACKENDS):
        try:
            stop_backend(handle, timeout=5.0)
        except Exception:  # noqa: BLE001 - 退出阶段不再抛错
            pass


atexit.register(_cleanup_all_backends)


def _port_conflict_message(cfg: DesktopConfig) -> str:
    return (
        f"端口 {cfg.probe_host}:{cfg.port} 已被其他程序占用（能连通，但不是 dsagent 服务）。\n"
        "为避免误杀别人的进程，桌面壳不会自动启动后端。请换一个端口重试：\n"
        f"    python -m dsagent.desktop --port {cfg.port + 1}\n"
        f"或设置环境变量：set DSAGENT_DESKTOP_PORT={cfg.port + 1}"
    )


def _no_backend_message(cfg: DesktopConfig) -> str:
    return (
        f"没有检测到 dsagent 后端（{cfg.probe_url}），并且已指定 --no-backend（不会自动启动）。\n"
        "请先运行 run-web.cmd 启动服务，或去掉 --no-backend 让桌面壳自动拉起后端。"
    )


def ensure_backend(cfg: DesktopConfig) -> BackendHandle:
    """桌面壳的后端策略：能复用就复用 → 端口被别人占了就报错 → 否则自己启动。"""
    target = cfg.probe_url
    found = probe_dsagent(target, timeout=cfg.probe_timeout)
    if found:
        model = (found.get("info") or {}).get("model") or ""
        extra = f"（model={model}）" if model else ""
        print(f"[i] 检测到已在运行的 dsagent 服务：{target}{extra}")
        print("[i] 直接复用；退出时不会关闭它。")
        return BackendHandle(url=cfg.url, reused=True, info=dict(found.get("info") or {}))

    if cfg.url_explicit:
        parsed_host = urllib.parse.urlsplit(cfg.url).hostname or ""
        if not _is_local_host(parsed_host):
            raise DesktopError(
                f"目标地址 {cfg.url} 连不上，而且它不是本机地址；桌面壳不会为远程地址启动本地后端。\n"
                "请确认该服务已启动，或改用 --host/--port 指定本机后端。"
            )

    if cfg.no_backend:
        raise DesktopError(_no_backend_message(cfg))
    if port_open(cfg.probe_host, cfg.port):
        raise DesktopError(_port_conflict_message(cfg))

    print(f"[i] 未检测到 dsagent 后端，正在启动：{cfg.host}:{cfg.port}（最多等 {cfg.wait_timeout:.0f} 秒）")
    handle = start_backend(cfg.host, cfg.port, wait_timeout=cfg.wait_timeout)
    handle.url = cfg.url
    print(f"[i] 后端已就绪：{cfg.local_url}")
    return handle


# ============================================================== GUI / 浏览器


def _is_local_host(host: str) -> bool:
    return (host or "").strip().lower() in (
        "",
        "127.0.0.1",
        "localhost",
        "::1",
        "0.0.0.0",
        "::",
        "*",
    )


def open_in_browser(url: str, *, quiet: bool = False) -> bool:
    """用系统默认浏览器打开页面；返回是否调用成功。"""
    try:
        opened = bool(webbrowser.open(url))
    except Exception as exc:  # noqa: BLE001
        print(f"[x] 调用系统浏览器失败：{type(exc).__name__}: {exc}")
        return False
    if opened and not quiet:
        print(f"[i] 已在系统默认浏览器中打开：{url}")
    elif not opened:
        print(f"[!] 系统没有可用的默认浏览器，请手动打开：{url}")
    return opened


def run_gui(url: str, title: str = DEFAULT_TITLE) -> None:
    """创建 pywebview 窗口（阻塞到窗口关闭）；失败抛异常，由调用方降级浏览器。"""
    import webview  # noqa: PLC0415 - 延迟导入：导入本模块/跑测试/--smoke 不加载 GUI 栈

    window = webview.create_window(
        title,
        url,
        width=1280,
        height=860,
        min_size=(960, 640),
        text_select=True,  # 允许选中复制 AI 回答
        confirm_close=False,
    )
    if window is None:
        raise RuntimeError("pywebview 没有创建窗口（create_window 返回 None）")

    shown = {"ok": False}
    hook_ok = False
    try:
        window.events.shown += lambda *_args, **_kwargs: shown.__setitem__("ok", True)
        hook_ok = True
    except Exception:  # noqa: BLE001 - 事件 API 变化时不做这个保险，不影响正常启动
        hook_ok = False

    debug = _env("DSAGENT_DESKTOP_DEBUG").lower() in ("1", "true", "yes", "on")
    # private_mode=False：保留 cookie/localStorage，刷新/重开窗口后界面偏好与口令不丢
    webview.start(debug=debug, private_mode=False)

    # pywebview 在 WebView2 初始化失败时可能只打一行日志就返回 start()（不抛异常），
    # 那样用户会"什么都没看到"。这里用 shown 事件兜底：窗口从未显示过就按失败处理，
    # 交给 run_desktop 自动降级为系统浏览器。
    if hook_ok and not shown["ok"]:
        raise RuntimeError("pywebview 窗口没有进入显示状态（WebView2 可能初始化失败）")


def _guard_backend(cfg: DesktopConfig, backend: BackendHandle) -> None:
    """降级到浏览器时后端必须活着：驻留到用户关窗口/Ctrl+C，退出时由 finally 结束它。"""
    print(f"[i] 后端已启动并保持运行：{cfg.url}")
    print("[i] 浏览器用完后关闭此窗口（或按 Ctrl+C）即会停止本次启动的后端。")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[i] 收到 Ctrl+C，准备退出 …")


def run_desktop(cfg: DesktopConfig) -> int:
    """正常启动流程：确保后端就绪 → 创建窗口/浏览器 → 退出时清理自己启动的后端。"""
    print("=" * 64)
    print("  dsagent 桌面壳（窗口关闭即退出；后端自动探测/起停）")
    print("=" * 64)
    backend: BackendHandle | None = None
    try:
        backend = ensure_backend(cfg)

        if cfg.browser:
            ok = open_in_browser(cfg.url)
            if backend.started:
                _guard_backend(cfg, backend)
            return 0 if ok else 1

        wv_ok, wv_detail = webview2_available()
        if not wv_ok:
            print(f"[!] {webview2_missing_hint()}")
            open_in_browser(cfg.url)
            if backend.started:
                _guard_backend(cfg, backend)
            return 0
        print(f"[i] WebView2 检查通过：{wv_detail}")

        print(f"[i] 正在创建桌面窗口并加载：{cfg.url}")
        try:
            run_gui(cfg.url, cfg.title)
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # noqa: BLE001 - GUI 栈任何异常都降级浏览器，别让用户没得用
            print(f"[!] 桌面窗口启动失败：{type(exc).__name__}: {exc}")
            print(f"[!] {webview2_missing_hint()}")
            open_in_browser(cfg.url)
            if backend.started:
                _guard_backend(cfg, backend)
            return 0
        print("[i] 窗口已关闭，正在退出。")
        return 0
    except DesktopError as exc:
        print(f"[x] {exc}")
        return 1
    except KeyboardInterrupt:
        print("\n[i] 已取消。")
        return 130
    finally:
        if backend is not None:
            if backend.started:
                if stop_backend(backend):
                    print("[i] 已关闭本次启动的后端。")
            else:
                print("[i] 后端是已有服务，保持运行（未关闭它）。")


# ============================================================== dry-run / smoke


def run_dry_run(cfg: DesktopConfig) -> int:
    """只打印"启动时会怎么做"，不创建窗口、不启动后端（探测是只读 GET）。"""
    print("=" * 64)
    print("  dsagent 桌面壳 · 试运行（--dry-run：不创建窗口、不启动后端）")
    print("=" * 64)
    print(f"  目标 URL   : {cfg.url}")
    print(f"  监听地址   : {cfg.host}:{cfg.port}")
    viable = True
    found = probe_dsagent(cfg.probe_url, timeout=cfg.probe_timeout)
    if found:
        model = (found.get("info") or {}).get("model") or ""
        print(f"  后端状态   : 已在运行 → 直接复用{('（model=' + model + '）') if model else ''}，退出时不会关闭")
    elif port_open(cfg.probe_host, cfg.port):
        viable = False
        print("  后端状态   : [!] 端口被其他程序占用 → 实际启动会报错，请换端口")
    elif cfg.no_backend:
        viable = False
        print("  后端状态   : [!] 未运行，且指定了 --no-backend → 实际启动会报错")
    else:
        print(f"  后端状态   : 未运行 → 启动时会自动拉起（最多等 {cfg.wait_timeout:.0f} 秒，退出时自动关闭）")
    wv_ok, wv_detail = webview2_available()
    print(f"  WebView2   : {'可用 - ' + wv_detail if wv_ok else '[!] 未安装 → 启动时会降级为系统浏览器'}")
    mode = "系统默认浏览器（--browser）" if cfg.browser else "pywebview 原生窗口"
    print(f"  打开方式   : {mode}")
    print("  环境变量   : DSAGENT_DESKTOP_HOST/PORT/URL/NO_BACKEND 均可用")
    print("=" * 64)
    if viable:
        print("试运行结论：可以正常启动。")
        return 0
    print("试运行结论：有阻塞问题（见上面 [!]），按提示调整参数后重试。")
    return 1


def _dist_version(name: str) -> str:
    try:
        from importlib.metadata import version as _version  # noqa: PLC0415

        return _version(name)
    except Exception:  # noqa: BLE001
        return "未知版本"


def _package_version() -> str:
    try:
        from dsagent import __version__ as version  # noqa: PLC0415

        return str(version)
    except Exception:  # noqa: BLE001
        return "未知版本"


def run_smoke(cfg: DesktopConfig) -> int:
    """自检：import/依赖/WebView2/后端探测逻辑；不创建窗口、不启动后端。退出码 0/1。"""
    print("=" * 64)
    print("  dsagent 桌面壳自检（--smoke：不创建窗口、不启动后端）")
    print("=" * 64)
    passed = 0
    failed = 0

    def emit(ok: bool | None, name: str, detail: str = "") -> None:
        nonlocal passed, failed
        if ok is None:
            tag = "WARN"
        elif ok:
            tag = "OK"
            passed += 1
        else:
            tag = "FAIL"
            failed += 1
        print(f"  [{tag}] {name}" + (f"：{detail}" if detail else ""))

    emit(sys.version_info >= (3, 10), "Python 版本", f"{platform.python_version()}（{sys.executable}）")
    emit(True, "dsagent.desktop 模块", f"main() 可用；dsagent 版本 {_package_version()}")

    try:
        import webview  # noqa: PLC0415

        ok = hasattr(webview, "create_window") and hasattr(webview, "start")
        emit(ok, "pywebview", f"{_dist_version('pywebview')}" if ok else "缺少 create_window/start")
    except Exception as exc:  # noqa: BLE001
        emit(False, "pywebview",
             f"导入失败：{type(exc).__name__}: {exc} → 先运行 安装离线依赖.cmd 或 pip install -r requirements.txt")

    try:
        import uvicorn  # noqa: PLC0415
        import starlette  # noqa: PLC0415,F401

        emit(True, "后端依赖", f"uvicorn {getattr(uvicorn, '__version__', _dist_version('uvicorn'))} / starlette 可用")
    except Exception as exc:  # noqa: BLE001
        emit(False, "后端依赖", f"uvicorn/starlette 导入失败：{type(exc).__name__}: {exc}")

    if os.name == "nt":
        wv_ok, wv_detail = webview2_available()
        if wv_ok:
            emit(True, "WebView2 Runtime", wv_detail)
        else:
            emit(None, "WebView2 Runtime",
                 f"{wv_detail}；桌面窗口会降级为系统浏览器，建议安装：{WEBVIEW2_DOWNLOAD_URL}")
        try:
            import clr  # noqa: PLC0415,F401
            try:
                import clr_loader  # noqa: PLC0415,F401
            except ImportError:
                clr_loader = None
            emit(True, "pythonnet / clr_loader", "可用（pywebview 的 Windows 后端依赖）")
        except Exception as exc:  # noqa: BLE001
            emit(None, "pythonnet / clr_loader",
                 f"不可用（{type(exc).__name__}）；桌面窗口可能无法创建，会自动降级浏览器")
    else:
        emit(True, "WebView2 Runtime", f"非 Windows 平台（{platform.system()}），跳过")

    target = cfg.probe_url
    found = probe_dsagent(target, timeout=cfg.probe_timeout)
    if found:
        model = (found.get("info") or {}).get("model") or ""
        emit(True, "后端探测", f"{target} 已有 dsagent 服务{('（model=' + model + '）') if model else ''}，启动时直接复用")
    elif port_open(cfg.probe_host, cfg.port):
        emit(False, "后端探测",
             f"{cfg.probe_host}:{cfg.port} 被其他程序占用；请换端口：--port {cfg.port + 1}")
    elif cfg.no_backend:
        emit(False, "后端探测", f"{target} 未运行，且配置了 --no-backend → 启动会失败")
    else:
        emit(True, "后端探测",
             f"{target} 当前未运行；启动时会自动拉起后端（最多等 {cfg.wait_timeout:.0f} 秒）")

    free_port = find_free_port()
    empty_ok = probe_dsagent(local_url("127.0.0.1", free_port), timeout=0.5) is None
    emit(empty_ok, "探测误判检查", f"空闲端口 {free_port} 不会被误判成 dsagent 服务")

    ws_versions = []
    ws_missing = []
    for package in ("websockets", "wsproto"):
        version = _dist_version(package)
        if version == "未知版本":
            ws_missing.append(package)
        else:
            ws_versions.append(f"{package} {version}")
    emit(True if not ws_missing else None, "WebSocket 通道依赖（可选）",
         " / ".join(ws_versions) if not ws_missing else f"缺少 {', '.join(ws_missing)}（仅 WebSocket 通道需要，不影响桌面窗口）")

    entry = ROOT / "desktop.cmd"
    emit(True if entry.is_file() else None, "双击入口 desktop.cmd",
         "存在" if entry.is_file() else "不存在（打包 exe 场景可忽略）")
    if _env("DSAGENT_WEB_TOKEN"):
        emit(None, "访问口令", "已设置 DSAGENT_WEB_TOKEN：窗口内会先显示口令登录页")

    print("-" * 64)
    print(f"结果: PASS={passed}  FAIL={failed}")
    if failed:
        print("[x] 自检发现问题：按上面 [FAIL] 项处理；说明见 docs/desktop-shell.md 的故障排查。")
        return 1
    print("[OK] 自检通过：可以双击 desktop.cmd，或运行 python -m dsagent.desktop。")
    return 0


# ============================================================== 入口


def run_backend_only(args: argparse.Namespace) -> int:
    """内部参数：打包后的 exe 被桌面壳当后端子进程拉起时，走这个分支（复用 webapp）。"""
    host = (args.host or os.environ.get("DSAGENT_WEB_HOST") or DEFAULT_HOST).strip() or DEFAULT_HOST
    port = args.port if args.port is not None else _env_int("DSAGENT_WEB_PORT")
    if port is None:
        port = DEFAULT_PORT
    os.environ["DSAGENT_WEB_HOST"] = host
    os.environ["DSAGENT_WEB_PORT"] = str(int(port))
    from dsagent.webapp import main as webapp_main  # noqa: PLC0415 - 只有后端模式才加载重型依赖

    return int(webapp_main())


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if getattr(args, "backend_only", False):
        return run_backend_only(args)
    try:
        cfg = build_config(args)
    except DesktopError as exc:
        print(f"[x] 参数错误：{exc}")
        return 2
    if cfg.smoke:
        return run_smoke(cfg)
    if cfg.dry_run:
        return run_dry_run(cfg)
    return run_desktop(cfg)


if __name__ == "__main__":
    raise SystemExit(main())
