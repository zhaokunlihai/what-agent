"""dsagent 桌面壳（dsagent/desktop.py）回归测试。

覆盖（全部不碰用户正在使用的 8765 端口，随机空闲端口）：
1. 模块可导入，且 import 时不会加载 pywebview/GUI 栈；
2. CLI 参数解析、环境变量 DSAGENT_DESKTOP_*、CLI 覆盖环境变量、非法参数；
3. URL 归一化 / 本机地址构造 / 探测顺序 / 非 dsagent 服务不误判 / 口令页识别；
4. 真实启停后端：随机端口启动 → /api/tab/info 可达 → 二次调用复用不重复启动
   → 退出只关自己启动的 → 端口释放；浏览器模式与 GUI 失败降级的复用语义；
5. 端口被非 dsagent 程序占用时报错提示换端口；--no-backend 报错；
6. WebView2 检测（注册表/模拟缺失）；
7. --smoke / --dry-run 子进程退出码与输出、不产生副作用；
8. Windows Job Object 兜底清理（关句柄连带结束后端）；
9. 交付资产：desktop.cmd（UTF-8/CRLF/chcp 65001）、requirements 追加、文档；
10. 真实 pywebview/WebView2：在子进程里创建 **隐藏窗口** 探测（不弹窗、不抢焦点），
    能创建且触发 shown/loaded 即通过；无交互桌面/无 WebView2/创建失败时 SKIP 而不是 FAIL
    （设置 DSAGENT_DESKTOP_TEST_GUI=0 可显式跳过）。

用法：python tests/test_desktop.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

import dsagent.desktop as desktop  # noqa: E402

PASS = 0
FAIL = 0
SKIP = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def skip(name: str, reason: str = "") -> None:
    global SKIP
    SKIP += 1
    print(f"  [SKIP] {name} {reason}")


# ============================================================== 测试工具


@contextlib.contextmanager
def env_patch(**changes: str | None):
    """临时改环境变量，退出恢复（None = 删除）。"""
    saved: dict[str, str | None] = {}
    for key, value in changes.items():
        saved[key] = os.environ.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_py(
    args: list[str],
    timeout: float = 180.0,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """用同一解释器跑子进程（清掉 DSAGENT_DESKTOP_* 以排除环境干扰）。"""
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("DSAGENT_DESKTOP_"):
            env.pop(key, None)
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def output_tail(proc: subprocess.CompletedProcess, lines: int = 8) -> str:
    rows = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
    return " | ".join(rows[-lines:])[:300]


def get_json(url: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read(200_000).decode("utf-8", "replace"))


def wait_probe_with_model(url: str, timeout: float = 10.0) -> dict | None:
    """等 /api/tab/info 能返回带 model 的 JSON（刚启动时偶发瞬时 5xx 时重试）。"""
    deadline = time.time() + timeout
    found = None
    while time.time() < deadline:
        found = desktop.probe_dsagent(url, timeout=1.0)
        if found and (found.get("info") or {}).get("model"):
            return found
        time.sleep(0.2)
    return found


class _FakeHandler(BaseHTTPRequestHandler):
    """模拟非 dsagent HTTP 服务 / dsagent 页面 / 口令页。"""

    server: "_FakeServer"  # 由 _FakeServer 注入

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 约定
        mode = getattr(self.server, "mode", "plain")
        if mode == "auth":
            body = "<html><title>what · 访问口令</title><p>访问口令</p></html>".encode("utf-8")
            self.send_response(401)
        elif mode == "dsagent_page":
            body = "<html><title>what · 本地智能助手</title><body>dsagent</body></html>".encode("utf-8")
            self.send_response(200)
        else:
            body = b"<html><title>hello</title><body>not dsagent</body></html>"
            self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:  # 静音
        pass


class _FakeServer:
    def __init__(self, mode: str = "plain") -> None:
        self.mode = mode
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self.httpd.mode = mode  # type: ignore[attr-defined]
        self.port = int(self.httpd.server_address[1])
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5.0)


def free_port() -> int:
    return desktop.find_free_port()


# ============================================================== 1. 导入


def test_import_no_gui() -> None:
    print("\n== 1. 模块导入不启动 GUI ==")
    probe = (
        "import sys\n"
        "import dsagent.desktop as d\n"
        "print('webview_loaded=' + str('webview' in sys.modules))\n"
        "print('has_main=' + str(callable(d.main)))\n"
        "print('has_webview2=' + str(callable(d.webview2_available)))\n"
    )
    proc = run_py(["-c", probe], timeout=60)
    check("子进程 import dsagent.desktop 成功", proc.returncode == 0, output_tail(proc))
    check("import desktop 不会加载 pywebview/GUI", "webview_loaded=False" in (proc.stdout or ""),
          output_tail(proc))
    check("main() 入口存在", "has_main=True" in (proc.stdout or ""))
    check("WebView2 检测函数存在", "has_webview2=True" in (proc.stdout or ""))
    if "webview" not in sys.modules:
        check("本测试进程 import desktop 后也未加载 pywebview", True)
    else:
        skip("本测试进程 import desktop 后也未加载 pywebview", "进程内其他测试已先导入")


# ============================================================== 2. 参数解析


def test_parse_args() -> None:
    print("\n== 2. 命令行参数解析 ==")
    args = desktop.parse_args([])
    check("无参数时 --port 留空（交给环境变量/默认值）", args.port is None)
    check("无参数时 --host 留空", args.host is None)

    args = desktop.parse_args(["--port", "8899", "--host", "0.0.0.0"])
    check("--port 解析为整数", args.port == 8899, str(args.port))
    check("--host 解析", args.host == "0.0.0.0")

    args = desktop.parse_args(["--no-backend", "--smoke", "--dry-run", "--browser"])
    check("--no-backend 开关", args.no_backend is True)
    check("--smoke 开关", args.smoke is True)
    check("--dry-run 开关", args.dry_run is True)
    check("--browser 开关", args.browser is True)

    args = desktop.parse_args(["--url", "127.0.0.1:9311"])
    check("--url 解析（可省略 http://）", args.url == "127.0.0.1:9311")

    args = desktop.parse_args(["--backend-only"])
    check("内部 --backend-only 参数可解析（打包后端模式）", getattr(args, "backend_only", False) is True)

    for bad in ("0", "70000", "abc", "-1"):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                desktop.parse_args(["--port", bad])
            check(f"非法端口 {bad!r} 被拒绝", False)
        except SystemExit as exc:
            check(f"非法端口 {bad!r} 被拒绝", exc.code == 2, f"退出码={exc.code}")


# ============================================================== 3. 配置合并


def test_config_merge() -> None:
    print("\n== 3. 配置合并：CLI > 环境变量 > 默认 ==")
    keys = ("DSAGENT_DESKTOP_PORT", "DSAGENT_DESKTOP_HOST", "DSAGENT_DESKTOP_URL",
            "DSAGENT_DESKTOP_NO_BACKEND")
    with env_patch(**{key: None for key in keys}):
        cfg = desktop.build_config(desktop.parse_args([]))
        check("默认 host=127.0.0.1 / port=8765", cfg.host == "127.0.0.1" and cfg.port == 8765,
              f"{cfg.host}:{cfg.port}")
        check("默认 URL 由 host:port 拼出", cfg.url == "http://127.0.0.1:8765/", cfg.url)
        check("默认 no_backend=False", cfg.no_backend is False)

    with env_patch(DSAGENT_DESKTOP_PORT="8899", DSAGENT_DESKTOP_NO_BACKEND="1"):
        cfg = desktop.build_config(desktop.parse_args([]))
        check("环境变量 DSAGENT_DESKTOP_PORT 生效", cfg.port == 8899, str(cfg.port))
        check("环境变量 DSAGENT_DESKTOP_NO_BACKEND=1 生效", cfg.no_backend is True)
        cfg = desktop.build_config(desktop.parse_args(["--port", "8801"]))
        check("CLI --port 覆盖环境变量", cfg.port == 8801, str(cfg.port))

    with env_patch(DSAGENT_DESKTOP_URL="127.0.0.1:9311"):
        cfg = desktop.build_config(desktop.parse_args([]))
        check("环境变量 DSAGENT_DESKTOP_URL 自动补 http:// 和 /",
              cfg.url == "http://127.0.0.1:9311/", cfg.url)
        check("URL 里的端口回填 port", cfg.port == 9311, str(cfg.port))
        check("显式 URL 标记 url_explicit", cfg.url_explicit is True)
        cfg = desktop.build_config(desktop.parse_args(["--url", "127.0.0.1:9312"]))
        check("CLI --url 覆盖环境变量 URL", cfg.url == "http://127.0.0.1:9312/", cfg.url)

    cfg = desktop.build_config(desktop.parse_args(["--host", "0.0.0.0", "--port", "9333"]))
    check("监听 0.0.0.0 时探测地址映射 127.0.0.1",
          cfg.probe_host == "127.0.0.1" and cfg.local_url == "http://127.0.0.1:9333/",
          f"{cfg.probe_host} {cfg.local_url}")

    with env_patch(DSAGENT_DESKTOP_PORT="abc"):
        try:
            desktop.build_config(desktop.parse_args([]))
            check("环境变量端口非法时中文报错", False)
        except desktop.DesktopError as exc:
            check("环境变量端口非法时中文报错",
                  "DSAGENT_DESKTOP_PORT" in str(exc) and "端口" in str(exc), str(exc)[:60])

    try:
        desktop.build_config(desktop.parse_args(["--url", "http://127.0.0.1:99999/"]))
        check("URL 端口越界时 DesktopError", False)
    except desktop.DesktopError:
        check("URL 端口越界时 DesktopError", True)


# ============================================================== 4. URL 与探测


def test_probe_helpers() -> None:
    print("\n== 4. URL 构造与后端探测 ==")
    check("normalize_url 补 http:// 和斜杠",
          desktop.normalize_url("127.0.0.1:1234") == "http://127.0.0.1:1234/",
          desktop.normalize_url("127.0.0.1:1234"))
    check("normalize_url 保留已有路径",
          desktop.normalize_url("http://h/a/b") == "http://h/a/b",
          desktop.normalize_url("http://h/a/b"))
    check("local_url 把 0.0.0.0 映射成 127.0.0.1",
          desktop.local_url("0.0.0.0", 8765) == "http://127.0.0.1:8765/")

    urls = desktop.probe_urls("http://127.0.0.1:8765")
    check("探测优先 /api/tab/info、兜底首页",
          urls[0].endswith("/api/tab/info") and urls[-1] == "http://127.0.0.1:8765/",
          " -> ".join(urls))
    check("探测候选不重复", len(urls) == len(set(urls)))

    port = free_port()
    check("find_free_port 返回合法端口", 1 <= port <= 65535, str(port))
    check("port_open 空闲端口返回 False", desktop.port_open("127.0.0.1", port) is False)

    started = time.time()
    found = desktop.probe_dsagent(desktop.local_url("127.0.0.1", port), timeout=1.5)
    check("空闲端口探测结果为空（不是 dsagent）", found is None, str(found))
    probe_elapsed = time.time() - started
    check("关闭端口探测走快速 TCP 预检（<2s，避免启动白等）", probe_elapsed < 2.0,
          f"{probe_elapsed:.2f}s")

    server = _FakeServer("plain")
    try:
        check("port_open 能识别监听中的端口", desktop.port_open("127.0.0.1", server.port) is True)
        found = desktop.probe_dsagent(server.url, timeout=1.0)
        check("普通 HTTP 服务不会被误判成 dsagent", found is None,
              str(found and found.get("endpoint")))
    finally:
        server.stop()

    page_server = _FakeServer("dsagent_page")
    try:
        found = desktop.probe_dsagent(page_server.url, timeout=1.0)
        check("首页含「本地智能助手」时识别为 dsagent", bool(found),
              str(found and found.get("endpoint")))
    finally:
        page_server.stop()

    auth_server = _FakeServer("auth")
    try:
        found = desktop.probe_dsagent(auth_server.url, timeout=1.0)
        check("口令登录页（401）识别为 dsagent 且标记需要口令",
              bool(found) and found.get("auth_required") is True,
              str(found and found.get("auth_required")))
    finally:
        auth_server.stop()

    started = time.time()
    try:
        desktop.wait_for_backend(desktop.local_url("127.0.0.1", free_port()), timeout=1.0)
        check("等待未启动的后端会超时报错", False)
    except desktop.DesktopError as exc:
        text = str(exc)
        check("等待未启动的后端会超时报错", "超时" in text and "诊断信息" in text, text[:60])
    elapsed = time.time() - started
    check("超时等待在约 1 秒后返回（0.8s ~ 4s）", 0.8 <= elapsed < 4.0, f"{elapsed:.2f}s")


# ============================================================== 5. 真实后端


def _start_backend_evidence() -> tuple[desktop.BackendHandle, desktop.DesktopConfig, int, float]:
    """随机端口真实启动后端（失败自动换端口重试一次），返回 (handle, cfg, port, 耗时)。"""
    last_error: Exception | None = None
    for _attempt in range(2):
        port = free_port()
        cfg = desktop.build_config(desktop.parse_args(["--port", str(port)]))
        cfg.wait_timeout = 45.0  # 并行跑测试的机器可能慢；桌面产品默认仍是 15s
        started = time.time()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                handle = desktop.ensure_backend(cfg)
            return handle, cfg, port, time.time() - started
        except desktop.DesktopError as exc:
            last_error = exc
            continue
    raise last_error  # type: ignore[misc]


def _run_gui_probe(url: str | None = None) -> tuple[bool, str, str]:
    """在子进程里开隐藏窗口做 GUI 探测；URL 为空时加载内置 html。返回 (ok, events, 尾巴)。"""
    extra_env = {"DSAGENT_GUI_PROBE_URL": url} if url else None
    try:
        proc = run_py(["-c", _GUI_PROBE_CODE], timeout=60, extra_env=extra_env)
    except subprocess.TimeoutExpired:
        return False, "", "子进程 60s 未返回（可能无交互桌面）"
    out = (proc.stdout or "") + (proc.stderr or "")
    events_line = next((line for line in out.splitlines() if line.startswith("events=")), "")
    ok = proc.returncode == 0 and "GUI_STACK_OK" in out
    return ok, events_line, output_tail(proc)


def test_real_backend() -> None:
    print("\n== 5. 真实后端：启动 / /api/tab/info / 复用 / 停止 / 端口释放 ==")
    handle: desktop.BackendHandle | None = None
    try:
        handle, cfg, port, elapsed = _start_backend_evidence()
        local = cfg.local_url
        evidence = f"port={port} pid={handle.pid} 启动耗时={elapsed:.2f}s"
        check("随机端口真实启动后端", handle.started is True and handle.proc is not None, evidence)
        check("后端子进程还活着", handle.proc is not None and handle.proc.poll() is None)
        check("启动耗时可接受（<45s，通常 6~10s）", 0 < elapsed < 45.0, f"{elapsed:.2f}s")
        check("未复用（本次自己启动）", handle.reused is False)

        found = wait_probe_with_model(local, timeout=10.0)
        info = (found or {}).get("info") or {}
        check("探测到刚启动的 dsagent 服务", bool(found), local)
        check("探测结果含 model 字段", bool(info.get("model")), str(info.get("model")))

        api = get_json(local.rstrip("/") + "/api/tab/info")
        check("GET /api/tab/info 返回 200 JSON", isinstance(api, dict))
        check("JSON 含 model / workspace / tab_id",
              all(key in api for key in ("model", "workspace", "tab_id")),
              ",".join(sorted(set(api) & {"model", "workspace", "tab_id"})))
        check("后端日志写入了本次端口",
              f"启动后端 127.0.0.1:{port}" in (desktop._tail_text(handle.log_path, 60) or ""),
              str(handle.log_path))
        check("后端日志记录了启动横幅",
              "网页控制台启动中" in (desktop._tail_text(handle.log_path, 60) or ""))

        # ---- 复用：不再启动第二个进程
        with contextlib.redirect_stdout(io.StringIO()):
            reused = desktop.ensure_backend(cfg)
        check("端口已有 dsagent 服务时复用（不重复启动）",
              reused.started is False and reused.proc is None and reused.reused is True)
        check("复用后原后端仍存活", handle.proc is not None and handle.proc.poll() is None)
        check("对复用句柄调用 stop_backend 不会杀原服务",
              desktop.stop_backend(reused) is False
              and desktop.probe_dsagent(local) is not None)

        # ---- --browser 模式：复用已有后端，打开浏览器后立刻返回 0，不建 GUI
        calls: list[str] = []
        original_open = desktop.webbrowser.open
        desktop.webbrowser.open = lambda url, *a, **k: (calls.append(url), True)[1]
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                browser_cfg = desktop.build_config(desktop.parse_args(
                    ["--port", str(port), "--browser"]))
                code = desktop.run_desktop(browser_cfg)
            out = buf.getvalue()
            check("--browser 复用已有后端时返回 0", code == 0, str(code))
            check("--browser 调用了系统浏览器打开同一地址", calls == [browser_cfg.url],
                  str(calls))
            check("--browser 复用时不关闭已有后端",
                  handle.proc is not None and handle.proc.poll() is None)
            check("--browser 不创建 GUI（输出无创建窗口成功日志）", "桌面窗口" not in out,
                  out[:60].replace("\n", " "))
        finally:
            desktop.webbrowser.open = original_open

        # ---- WebView2 缺失：自动降级浏览器（后端复用，不会驻留）
        calls = []
        original_open = desktop.webbrowser.open
        desktop.webbrowser.open = lambda url, *a, **k: (calls.append(url), True)[1]
        original_wv = desktop.webview2_available
        desktop.webview2_available = lambda: (False, "未检测到 Microsoft Edge WebView2 Runtime")
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = desktop.run_desktop(
                    desktop.build_config(desktop.parse_args(["--port", str(port)])))
            out = buf.getvalue()
            check("WebView2 缺失时降级浏览器并返回 0", code == 0 and calls == [f"http://127.0.0.1:{port}/"],
                  f"code={code} calls={calls}")
            check("WebView2 缺失时打印中文提示", "未检测到" in out and "浏览器" in out)
        finally:
            desktop.webview2_available = original_wv
            desktop.webbrowser.open = original_open

        # ---- GUI 启动异常：同样降级浏览器，不让用户没得用
        calls = []
        original_open = desktop.webbrowser.open
        desktop.webbrowser.open = lambda url, *a, **k: (calls.append(url), True)[1]
        original_gui = desktop.run_gui

        def boom_gui(*args, **kwargs):
            raise RuntimeError("模拟 WebView2 初始化失败")

        desktop.run_gui = boom_gui
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = desktop.run_desktop(
                    desktop.build_config(desktop.parse_args(["--port", str(port)])))
            out = buf.getvalue()
            check("GUI 启动异常时降级浏览器并返回 0", code == 0 and bool(calls), f"code={code}")
            check("GUI 启动异常时打印中文降级提示",
                  "桌面窗口启动失败" in out and "浏览器" in out)
        finally:
            desktop.run_gui = original_gui
            desktop.webbrowser.open = original_open

        # ---- 真实页面：用隐藏 WebView2 窗口加载本次启动的控制台页面（不弹窗）
        if os.name == "nt":
            wv_ok, wv_detail = desktop.webview2_available()
            if wv_ok:
                gui_ok, gui_events, gui_tail = _run_gui_probe(local)
                check("隐藏窗口能加载真实控制台页面（WebView2）", gui_ok,
                      f"{gui_events} {gui_tail}")
            else:
                skip("隐藏窗口加载真实控制台页面", f"WebView2 不可用：{wv_detail}")
        else:
            skip("隐藏窗口加载真实控制台页面", f"非 Windows 平台（{os.name}）")

        # ---- 停止：只关自己启动的进程，且端口释放
        check("stop_backend 结束本次启动的后端",
              desktop.stop_backend(handle) is True
              and handle.proc is not None and handle.proc.poll() is not None)
        released = desktop.wait_port_released("127.0.0.1", port, timeout=10.0)
        check("停止后端口已释放", released, f"port={port}")
        check("停止后探测不到 dsagent", desktop.probe_dsagent(local) is None)
        check("重复 stop_backend 幂等返回 False", desktop.stop_backend(handle) is False)
        check("活动后端登记表已清空", len(desktop._ACTIVE_BACKENDS) == 0,
              f"active={len(desktop._ACTIVE_BACKENDS)}")
    finally:
        if handle is not None and handle.started:
            with contextlib.redirect_stdout(io.StringIO()):
                desktop.stop_backend(handle)


# ============================================================== 6. 端口冲突 / no-backend


def test_conflicts() -> None:
    print("\n== 6. 端口冲突与 --no-backend 报错 ==")
    server = _FakeServer("plain")
    try:
        cfg = desktop.build_config(desktop.parse_args(["--port", str(server.port)]))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                desktop.ensure_backend(cfg)
            check("端口被非 dsagent 程序占用时报错", False)
        except desktop.DesktopError as exc:
            text = str(exc)
            check("端口被非 dsagent 程序占用时报错", True, text.splitlines()[0][:80])
            check("报错明确不是 dsagent 服务", "不是 dsagent" in text)
            check("报错提示换端口 --port", "--port" in text and str(server.port + 1) in text)
            check("报错说明不会杀别人的进程", "不会" in text and "进程" in text)
    finally:
        server.stop()

    port = free_port()
    cfg = desktop.build_config(desktop.parse_args(["--port", str(port), "--no-backend"]))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            desktop.ensure_backend(cfg)
        check("--no-backend 且后端未运行时明确报错", False)
    except desktop.DesktopError as exc:
        text = str(exc)
        check("--no-backend 且后端未运行时明确报错", "--no-backend" in text, text.splitlines()[0][:80])
        check("报错提示先运行 run-web.cmd", "run-web.cmd" in text)
    check("报错后没有留下子进程/端口监听", desktop.port_open("127.0.0.1", port) is False)

    cfg = desktop.build_config(desktop.parse_args(["--url", "http://example.invalid:9/"]))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            desktop.ensure_backend(cfg)
        check("--url 指向不可达非本机地址时明确报错", False)
    except desktop.DesktopError as exc:
        text = str(exc)
        check("--url 指向不可达非本机地址时明确报错",
              "不是本机" in text or "远程" in text, text.splitlines()[0][:80])


# ============================================================== 7. WebView2


def test_webview2() -> None:
    print("\n== 7. WebView2 检测 ==")
    ok, detail = desktop.webview2_available()
    check("webview2_available 返回 (bool, 说明)",
          isinstance(ok, bool) and isinstance(detail, str) and bool(detail), f"{ok} {detail}")
    if os.name == "nt":
        check("本机 WebView2 检测为可用（已装 Runtime）", ok is True, detail)
        version = desktop._webview2_registry_version()
        check("注册表能读出 WebView2 版本号",
              bool(re.search(r"\d+\.\d+", version or "")), repr(version))
        original_reg = desktop._webview2_registry_version
        original_exe = desktop._webview2_exe_path
        desktop._webview2_registry_version = lambda: ""
        desktop._webview2_exe_path = lambda: ""
        try:
            missing_ok, missing_detail = desktop.webview2_available()
        finally:
            desktop._webview2_registry_version = original_reg
            desktop._webview2_exe_path = original_exe
        check("模拟注册表/文件都没有时判定为缺失",
              missing_ok is False and "未检测到" in missing_detail, missing_detail)
        hint = desktop.webview2_missing_hint()
        check("缺失提示含下载地址、浏览器降级说明",
              "WebView2" in hint and "http" in hint and "浏览器" in hint)
    else:
        check("非 Windows 平台不检查 WebView2（返回可用）", ok is True, detail)


# ============================================================== 7b. run_gui 静默失败检测


def _make_fake_webview(shown_event: bool, window_none: bool = False):
    """构造一个假的 webview 模块，用来测 run_gui 的失败兜底（不碰真实 GUI）。"""
    import types

    module = types.ModuleType("webview")

    class _FakeEvent:
        def __init__(self) -> None:
            self.handlers: list = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

    class _FakeEvents:
        def __init__(self) -> None:
            self.shown = _FakeEvent()
            self.loaded = _FakeEvent()

    class _FakeWindow:
        def __init__(self) -> None:
            self.events = _FakeEvents()

    window = None if window_none else _FakeWindow()

    def create_window(*args, **kwargs):
        return window

    def start(**kwargs) -> None:
        if shown_event and window is not None:
            for handler in window.events.shown.handlers:
                handler()

    module.create_window = create_window  # type: ignore[attr-defined]
    module.start = start  # type: ignore[attr-defined]
    return module


def test_run_gui_guard() -> None:
    print("\n== 7b. run_gui 静默失败检测（WebView2 初始化失败不静默） ==")
    saved = sys.modules.get("webview")
    try:
        sys.modules["webview"] = _make_fake_webview(shown_event=False)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                desktop.run_gui("http://127.0.0.1:1/")
            check("窗口从未显示时 run_gui 抛错（触发浏览器降级）", False)
        except RuntimeError as exc:
            check("窗口从未显示时 run_gui 抛错（触发浏览器降级）",
                  "没有进入显示状态" in str(exc), str(exc)[:80])

        sys.modules["webview"] = _make_fake_webview(shown_event=True)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                desktop.run_gui("http://127.0.0.1:1/")
            check("窗口正常显示后 run_gui 不误报", True)
        except Exception as exc:  # noqa: BLE001
            check("窗口正常显示后 run_gui 不误报", False, repr(exc)[:80])

        sys.modules["webview"] = _make_fake_webview(shown_event=True, window_none=True)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                desktop.run_gui("http://127.0.0.1:1/")
            check("create_window 返回 None 时 run_gui 抛错", False)
        except RuntimeError as exc:
            check("create_window 返回 None 时 run_gui 抛错", "None" in str(exc), str(exc)[:80])
    finally:
        if saved is None:
            sys.modules.pop("webview", None)
        else:
            sys.modules["webview"] = saved


# ============================================================== 8. smoke / dry-run


def test_cli_modes() -> None:
    print("\n== 8. --smoke / --dry-run 子进程 ==")
    port = free_port()
    proc = run_py(["-m", "dsagent.desktop", "--smoke", "--port", str(port)])
    out = (proc.stdout or "") + (proc.stderr or "")
    check("--smoke 退出码 0", proc.returncode == 0, output_tail(proc))
    check("--smoke 输出自检标题", "自检" in out)
    check("--smoke 检查了 pywebview", "pywebview" in out)
    check("--smoke 检查了 WebView2", "WebView2" in out)
    check("--smoke 检查了后端探测逻辑", "后端探测" in out)
    match = re.search(r"PASS\s*=\s*(\d+)\s+FAIL\s*=\s*(\d+)", out)
    check("--smoke 输出 PASS/FAIL 汇总", match is not None, out[-200:].replace("\n", " "))
    if match:
        check("--smoke PASS>=8 且 FAIL=0",
              int(match.group(1)) >= 8 and int(match.group(2)) == 0, match.group(0))
    check("--smoke 不启动后端（端口仍空闲）", not desktop.port_open("127.0.0.1", port))
    check("--smoke 输出包含自检路径说明", "--smoke" in out or "smoke" in out)

    server = _FakeServer("plain")
    try:
        proc = run_py(["-m", "dsagent.desktop", "--smoke", "--port", str(server.port)])
        out = (proc.stdout or "") + (proc.stderr or "")
        check("--smoke 端口被占时退出码 1", proc.returncode == 1, output_tail(proc))
        check("--smoke 负路径输出 [FAIL] 与占用提示",
              "[FAIL]" in out and "占用" in out, out[-300:].replace("\n", " "))
    finally:
        server.stop()

    port = free_port()
    proc = run_py(["-m", "dsagent.desktop", "--dry-run", "--port", str(port)])
    out = (proc.stdout or "") + (proc.stderr or "")
    check("--dry-run 退出码 0", proc.returncode == 0, output_tail(proc))
    check("--dry-run 打印试运行计划", "试运行" in out and "自动拉起" in out, out[:120].replace("\n", " "))
    check("--dry-run 不启动后端（端口仍空闲）", not desktop.port_open("127.0.0.1", port))

    proc = run_py(["-m", "dsagent.desktop", "--help"])
    check("--help 退出码 0 且列出 --no-backend",
          proc.returncode == 0 and "--no-backend" in (proc.stdout or ""))


# ============================================================== 9. Job Object 兜底


def test_job_object_cleanup() -> None:
    print("\n== 9. Windows Job Object 兜底清理（防孤儿后端） ==")
    if os.name != "nt":
        skip("Job Object 兜底清理", f"非 Windows 平台（{os.name}）")
        return
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    try:
        job = desktop._assign_kill_on_close_job(proc)
        if job == 0:
            skip("Job Object 创建并绑定", "当前环境不支持 Job Object（可能被外层作业限制）")
            return
        check("Job Object 创建并绑定子进程", isinstance(job, int) and job != 0, f"job={job}")
        try:
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            kernel32.CloseHandle(ctypes.c_void_p(job))
        except Exception:  # noqa: BLE001
            pass
        deadline = time.time() + 8.0
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.1)
        check("关闭 Job 句柄会连带结束后端（桌面壳被强杀也不留孤儿）",
              proc.poll() is not None)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


# ============================================================== 10. 交付资产


def test_assets() -> None:
    print("\n== 10. 交付资产：desktop.cmd / requirements / 文档 ==")
    cmd_path = ROOT / "desktop.cmd"
    check("desktop.cmd 存在", cmd_path.is_file())
    if cmd_path.is_file():
        raw = cmd_path.read_bytes()
        check("desktop.cmd 无 UTF-8 BOM", not raw.startswith(b"\xef\xbb\xbf"))
        check("desktop.cmd 使用 CRLF 换行", raw.count(b"\r\n") >= 30, f"crlf={raw.count(b'\r\n')}")
        try:
            text = raw.decode("utf-8")
            gbk_ok = True
        except UnicodeDecodeError:
            text, gbk_ok = "", False
        check("desktop.cmd 可按 UTF-8 解码（v67.8 起统一 UTF-8）", gbk_ok)
        check("desktop.cmd 设置 chcp 65001", "chcp 65001" in text)
        check("desktop.cmd 调用 _pick-python.cmd", "_pick-python.cmd" in text)
        check("desktop.cmd 设置 PYTHONUTF8", "PYTHONUTF8" in text)
        check("desktop.cmd 调用 python -m dsagent.desktop", "-m dsagent.desktop" in text)
        check("desktop.cmd 透传参数 %*", "%*" in text)

    req_path = ROOT / "requirements.txt"
    req_raw = req_path.read_bytes()
    check("requirements 含 pywebview==6.2.1", b"pywebview==6.2.1" in req_raw)
    check("requirements 含 websockets==17.4", b"websockets==17.4" in req_raw)
    check("requirements 含 wsproto==1.3.2", b"wsproto==1.3.2" in req_raw)
    encoding_name = ""
    for encoding in ("utf-8", "gbk"):
        try:
            req_raw.decode(encoding)
            encoding_name = encoding
            break
        except UnicodeDecodeError:
            continue
    check("requirements 追加后原编码未被破坏", bool(encoding_name), encoding_name or "无法解码")
    check("requirements 原有内容保留（首行注释）", req_raw.startswith(b"# dsagent "))

    docs = ROOT / "docs" / "desktop-shell.md"
    check("docs/desktop-shell.md 存在", docs.is_file())
    doc_text = docs.read_text(encoding="utf-8", errors="replace") if docs.is_file() else ""
    for keyword in ("WebView2", "PyInstaller", "--smoke", "故障排查", "desktop.cmd",
                    "--no-backend", "offline-wheels-addon-v67"):
        check(f"文档包含「{keyword}」", keyword in doc_text)
    check("文档说明 subprocess 选型理由", "subprocess" in doc_text and "线程" in doc_text)


# ============================================================== 11. 真实 GUI（默认隐藏窗口探测）


# 在独立子进程里创建一个 **隐藏** 窗口（不弹窗、不抢焦点），验证 pywebview/WebView2
# 真的能完成初始化：打印 GUI_STACK_OK / GUI_STACK_FAIL；看门狗防止无桌面环境挂死。
_GUI_PROBE_CODE = r"""
import os
import sys
import threading
import time

events = []


def watchdog():
    time.sleep(25.0)
    print("GUI_PROBE_TIMEOUT", flush=True)
    os._exit(3)


threading.Thread(target=watchdog, daemon=True).start()

try:
    import webview
except Exception as exc:  # noqa: BLE001
    print("GUI_STACK_FAIL import:%s:%s" % (type(exc).__name__, exc))
    raise SystemExit(2)

_target_url = (os.environ.get("DSAGENT_GUI_PROBE_URL") or "").strip()
if _target_url:
    window = webview.create_window("dsagent gui probe", _target_url, hidden=True)
else:
    window = webview.create_window("dsagent gui probe", html="<h1>ok</h1>", hidden=True)
if window is None:
    print("GUI_STACK_FAIL window_none")
    raise SystemExit(2)

for name in ("shown", "loaded"):
    event = getattr(window.events, name, None)
    if event is not None:
        event += (lambda n=name: events.append(n))


def closer():
    deadline = time.time() + 15.0
    while time.time() < deadline and "loaded" not in events:
        time.sleep(0.1)
    time.sleep(0.3)
    try:
        window.destroy()
    except Exception:  # noqa: BLE001
        pass


try:
    webview.start(closer, private_mode=False)
except Exception as exc:  # noqa: BLE001
    print("GUI_STACK_FAIL start:%s:%s" % (type(exc).__name__, exc))
    raise SystemExit(2)

print("events=" + ",".join(events))
if "shown" in events or "loaded" in events:
    print("GUI_STACK_OK")
else:
    print("GUI_STACK_FAIL no_shown_event")
    raise SystemExit(2)
"""


def test_gui_optional() -> None:
    print("\n== 11. pywebview/WebView2 真实窗口（隐藏窗口探测；无交互桌面 SKIP） ==")
    mode = (os.environ.get("DSAGENT_DESKTOP_TEST_GUI") or "").strip().lower()
    if mode in ("0", "no", "off", "false"):
        skip("真实创建 pywebview 窗口", "DSAGENT_DESKTOP_TEST_GUI=0 显式跳过")
        return
    if os.name != "nt":
        skip("真实创建 pywebview 窗口", f"非 Windows 平台（{os.name}）")
        return
    webview_ok, webview_detail = desktop.webview2_available()
    if not webview_ok:
        skip("真实创建 pywebview 窗口", f"WebView2 不可用：{webview_detail}")
        return
    gui_ok, gui_events, gui_tail = _run_gui_probe()
    if gui_ok:
        check("pywebview/WebView2 能真实创建隐藏窗口并触发 shown/loaded 事件", True, gui_events)
    else:
        skip("真实创建 pywebview 窗口",
             f"当前环境无法创建窗口，按跳过处理：{gui_tail}")


# ============================================================== main


def main() -> int:
    started = time.time()
    test_import_no_gui()
    test_parse_args()
    test_config_merge()
    test_probe_helpers()
    test_real_backend()
    test_conflicts()
    test_webview2()
    test_run_gui_guard()
    test_cli_modes()
    test_job_object_cleanup()
    test_assets()
    test_gui_optional()
    elapsed = time.time() - started
    summary = f"\n结果: PASS={PASS}  FAIL={FAIL}" + (f"  SKIP={SKIP}" if SKIP else "")
    print(summary)
    if FAIL:
        print(f"[x] 有 {FAIL} 条断言失败（耗时 {elapsed:.1f}s）")
        return 1
    print(f"[OK] 全部通过（耗时 {elapsed:.1f}s）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
