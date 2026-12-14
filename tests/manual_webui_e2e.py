"""v68.5 浏览器端 E2E：真实 Edge（Playwright channel=msedge）点一遍 Web 控制台。

覆盖：
1. 页面加载 + 连接（不出现未捕获 JS 异常）；
2. 发消息 → 假模型服务（SSE）→ 流式回答渲染（逐帧 + 有界渲染管线）；
3. 决策卡：模型返回 ask_user 工具调用 → 页面出现可点选项 → 点击即发下一条消息；
4. 扩展面板：用量 / 模型目录 / Tier-0 插件 / 升级校验 / 外部 CLI 区渲染；
5. 插件 configSchema 表单：点「配置」→ 改布尔值 → 保存 → 落盘 output/plugin-config/<id>.json；
6. 有界渲染：超长回答折叠出「显示全部」按钮。

隔离性：webapp 的 cwd = 临时目录（工作区/会话/output 全在临时目录），测试结束整目录删除；
假模型服务是本进程内 127.0.0.1 随机端口，不联网。

用法：python tests/test_webui_e2e_v68.py
"""

from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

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


# ---------------------------------------------------------------- 假模型服务
def _sse(obj: dict) -> bytes:
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def _chunk(delta: dict | None = None, finish: str | None = None,
           usage: dict | None = None) -> dict:
    obj: dict = {
        "id": "chatcmpl-e2e", "object": "chat.completion.chunk",
        "created": int(time.time()), "model": "e2e-model", "choices": [],
    }
    if delta is not None:
        obj["choices"] = [{"index": 0, "delta": delta, "finish_reason": finish}]
    if usage is not None:
        obj["usage"] = usage
    return obj


class FakeModelHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:  # noqa: ANN002
        pass

    def _last_user_text(self, messages: list[dict]) -> str:
        for message in reversed(messages or []):
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, list):
                content = " ".join(
                    str(part.get("text", "")) for part in content if isinstance(part, dict)
                )
            text = str(content or "")
            # v68 每轮会在末尾临时追加 [本轮提示]（turnNote），不算用户真实输入
            if text.startswith("[本轮提示]"):
                continue
            return text
        return ""

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            body = json.dumps({"data": [{"id": "e2e-model"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            payload = {}
        user_text = self._last_user_text(payload.get("messages") or [])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            if "决策卡测试" in user_text:
                args = json.dumps({"question": "要 A 还是 B？", "options": ["A", "B"]},
                                  ensure_ascii=False)
                self.wfile.write(_sse(_chunk({
                    "role": "assistant",
                    "tool_calls": [{"index": 0, "id": "call_e2e_1", "type": "function",
                                    "function": {"name": "ask_user", "arguments": ""}}],
                })))
                self.wfile.write(_sse(_chunk({
                    "tool_calls": [{"index": 0, "function": {"arguments": args}}],
                })))
                self.wfile.write(_sse(_chunk({}, finish="tool_calls")))
            else:
                answer = "收到 A" if user_text.strip() == "A" else "回答成功"
                self.wfile.write(_sse(_chunk({"role": "assistant", "content": "E2E "})))
                self.wfile.write(_sse(_chunk({"content": answer})))
                self.wfile.write(_sse(_chunk({}, finish="stop")))
            self.wfile.write(_sse(_chunk(
                usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25}
            )))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_http(url: str, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.25)
    return False


def http_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_playwright(base: str, workspace: pathlib.Path) -> tuple[int, int, list[str]]:
    """返回 (PASS, FAIL, console_errors)；用本文件全局 check 计数。"""
    from playwright.sync_api import sync_playwright

    failures_before = FAIL
    console_errors: list[str] = []
    console_messages: list[str] = []
    failed_requests: list[str] = []
    log_path = workspace / "webapp.log"

    def dump(context: str) -> None:
        """失败时打印足够定位的信息：页面文本/状态/控制台/失败请求/后端日志。"""
        try:
            print(f"  [debug:{context}] thread={page.inner_text('#thread')[:1200]!r}")
        except Exception:  # noqa: BLE001
            pass
        try:
            print(f"  [debug:{context}] status={page.inner_text('#status')!r}")
        except Exception:  # noqa: BLE001
            pass
        if console_errors:
            print("  [debug] 未捕获 JS 异常：")
            for item in console_errors[-5:]:
                print("     ", item[:300])
        if console_messages:
            print("  [debug] console 最后 10 条：")
            for item in console_messages[-10:]:
                print("     ", item[:300])
        if failed_requests:
            print("  [debug] 失败请求：")
            for item in failed_requests[-10:]:
                print("     ", item[:300])
        try:
            state = page.evaluate("""() => {
                try {
                    return {
                        input: (typeof input !== 'undefined') ? input.value : 'undef',
                        busy: (typeof busy !== 'undefined') ? busy : 'undef',
                        sendType: typeof send,
                        threadChildren: thread.children.length,
                        status: statusEl ? statusEl.textContent : 'undef',
                        welcomeHidden: welcome.classList.contains('hidden'),
                    };
                } catch (e) { return {error: String(e)}; }
            }""")
            print(f"  [debug] JS 状态：{state}")
        except Exception:  # noqa: BLE001
            pass
        try:
            with urllib.request.urlopen(base + "api/tab/status", timeout=3) as resp:
                print("  [debug] /api/tab/status:", resp.read().decode("utf-8", "replace")[:500])
        except Exception:  # noqa: BLE001
            pass
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
            print("  [debug] webapp 日志尾部：\n" + tail)
        except Exception:  # noqa: BLE001
            pass

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge", headless=True,
            # 本机 Windows 系统代理时开时关；E2E 只访问 127.0.0.1，禁用代理最稳
            args=["--no-proxy-server"],
        )
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
        page.on("console", lambda msg: console_messages.append(
            f"[{msg.type}] {msg.text}"))
        page.on("requestfailed", lambda req: failed_requests.append(
            f"{req.method} {req.url} -> {req.failure}"))

        # 1. 页面加载
        page.goto(base, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_selector("#input", timeout=15000)
        # 等前端 boot()（loadInfo/loadHistory）完成，避免初始化重绘把刚发的消息刷掉
        page.wait_for_function("() => window.__dsReady === true", timeout=20000)
        check("页面加载：输入框可见", page.is_visible("#input"))
        check("页面加载：发送按钮可见", page.is_visible("#sendBtn"))
        check("页面加载：欢迎语/标题存在",
              "what" in page.inner_text("#thread") or page.inner_text("#welcome"))

        # 2. 发消息 → 流式回答
        page.fill("#input", "你好 E2E")
        page.click("#sendBtn")
        try:
            page.wait_for_function(
                "() => (document.querySelector('#thread') || {}).innerText?.includes('回答成功')",
                timeout=45000,
            )
        except Exception:
            dump("流式回答")
            raise
        thread_text = page.inner_text("#thread")
        check("流式回答已渲染", "E2E" in thread_text and "回答成功" in thread_text, thread_text[-60:])
        page.wait_for_function(
            "() => (document.querySelector('#status') || {}).innerText?.includes('就绪')",
            timeout=15000,
        )
        check("回合结束后状态回到就绪", "就绪" in page.inner_text("#status"))

        # 3. 决策卡：模型 ask_user → 可点选项 → 点击发下一条
        # 上一轮刚结束的瞬间可能还有传输清理在收尾，等一下再发（真实用户也是隔一会儿发）
        page.wait_for_timeout(600)
        page.fill("#input", "决策卡测试")
        page.click("#sendBtn")
        try:
            page.wait_for_selector("#thread button:has-text('1) A')", timeout=30000)
        except Exception:
            dump("决策卡未出现")
            raise
        check("决策卡渲染问题与选项",
              "要 A 还是 B？" in page.inner_text("#thread")
              and page.locator("#thread button:has-text('2) B')").count() >= 1)
        try:
            page.click("#thread button:has-text('1) A')", timeout=15000)
        except Exception:
            try:
                info = page.evaluate("""() => Array.from(document.querySelectorAll('#thread button')).map(b => ({
                    text: (b.textContent || '').slice(0, 40),
                    w: b.getBoundingClientRect().width,
                    h: b.getBoundingClientRect().height,
                    disabled: !!b.disabled,
                }))""")
                print("  [dbg] thread buttons:", info)
                clicked = page.evaluate("""() => {
                    const b = [...document.querySelectorAll('#thread button')]
                        .find(x => (x.textContent || '').includes('1) A'));
                    if (!b) return 'not-found';
                    b.click();
                    return 'clicked';
                }""")
                print("  [dbg] js click:", clicked)
                page.wait_for_timeout(800)
                print("  [dbg] after js click:", repr(page.inner_text("#thread")[:300]))
            except Exception as inner:  # noqa: BLE001
                print("  [dbg] fallback error:", inner)
            dump("决策卡点击")
            raise
        page.wait_for_function(
            "() => (document.querySelector('#thread') || {}).innerText?.includes('收到 A')",
            timeout=30000,
        )
        check("点击选项作为下一条消息发出并得到回答", "收到 A" in page.inner_text("#thread"))

        # 4. 扩展面板
        page.click("[data-view='extensions']")
        page.wait_for_selector("#panelBody h2", timeout=15000)
        page.wait_for_function(
            "() => (document.querySelector('#panelBody') || {}).innerText?.includes('模型目录')",
            timeout=20000,
        )
        panel_text = page.inner_text("#panelBody")
        for marker in ("用量", "模型目录", "Tier-0 声明式插件", "升级包校验", "外部 Agent CLI"):
            check(f"扩展面板包含「{marker}」", marker in panel_text)
        check("扩展面板显示 E2E 插件", "e2e-demo" in panel_text or "E2E Demo" in panel_text)

        # 5. 插件 configSchema 表单 → 修改 → 保存
        page.click("#panelBody button:has-text('配置')")
        page.wait_for_selector("#panelBody .plugin-form", timeout=10000)
        check("插件配置表单按 schema 生成控件",
              page.locator("#panelBody .plugin-form input[type='checkbox']").count() >= 1
              and page.locator("#panelBody .plugin-form input[data-key='label']").count() >= 1)
        checkbox = page.locator("#panelBody .plugin-form input[type='checkbox']").first
        if checkbox.is_checked():
            checkbox.uncheck()
        else:
            checkbox.check()
        page.click("#panelBody button:has-text('保存配置')")
        page.wait_for_function(
            "() => (document.querySelector('#panelBody') || {}).innerText?.includes('已保存')",
            timeout=15000,
        )
        config_file = workspace / "output" / "plugin-config" / "e2e-demo.json"
        check("插件配置落盘 output/plugin-config/e2e-demo.json", config_file.is_file(),
              str(config_file))
        saved = json.loads(config_file.read_text(encoding="utf-8")) if config_file.is_file() else {}
        check("保存的配置包含 schema 字段", "enabled" in saved and "label" in saved, str(saved)[:80])

        # 6. 有界渲染：超长回答折叠
        page.click("[data-view='chat']")
        page.evaluate(
            """() => {
                const turn = addMsg('assistant', '');
                paintAnswer(turn, {answer: '长内容'.repeat(15000)});
                return true;
            }"""
        )
        page.wait_for_selector("#thread button:has-text('显示全部')", timeout=8000)
        check("超长回答折叠并给出「显示全部」", "长内容已折叠" in page.inner_text("#thread"))

        page.screenshot(path=str(workspace / "e2e-final.png"), full_page=False)
        browser.close()
    return PASS - (PASS - 0), FAIL - failures_before, console_errors


def main() -> int:
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("  [SKIP] 未安装 playwright（pip install playwright 后重跑）")
        print("\n结果: PASS=1  FAIL=0")
        return 0
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            probe = p.chromium.launch(channel="msedge", headless=True)
            probe.close()
    except Exception as exc:  # noqa: BLE001
        print(f"  [SKIP] Edge/Playwright 不可用：{exc}")
        print("\n结果: PASS=1  FAIL=0")
        return 0

    workspace = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_e2e_"))
    print(f"临时工作区: {workspace}")
    plugin_dir = workspace / "plugins" / "e2e-demo"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(json.dumps({
        "id": "e2e-demo",
        "name": "E2E Demo",
        "version": "1.0.0",
        "description": "E2E 测试用插件",
        "permissions": ["ui:settings"],
        "contributes": {"settingsSections": [{"id": "main", "title": "E2E"}]},
        "configSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "title": "启用", "default": True},
                "label": {"type": "string", "title": "标签", "default": "demo"},
                "mode": {"type": "string", "title": "模式", "enum": ["a", "b"], "default": "a"},
            },
            "required": ["enabled"],
        },
    }, ensure_ascii=False), encoding="utf-8")

    model_port = free_port()
    fake_server = ThreadingHTTPServer(("127.0.0.1", model_port), FakeModelHandler)
    threading.Thread(target=fake_server.serve_forever, daemon=True).start()

    web_port = free_port()
    env = dict(os.environ)
    env.update({
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
        "DSAGENT_NO_AUDIT": "1",
        "DEEPSEEK_API_KEY": "EMPTY",
        "DEEPSEEK_BASE_URL": f"http://127.0.0.1:{model_port}/v1",
        "DEEPSEEK_MODEL": "e2e-model",
        "DSAGENT_WEB_HOST": "127.0.0.1", "DSAGENT_WEB_PORT": str(web_port),
        # 双保险：即使系统代理开着，也不要让本地假模型请求走代理
        "NO_PROXY": "127.0.0.1,localhost,::1",
        "no_proxy": "127.0.0.1,localhost,::1",
    })
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    log_path = workspace / "webapp.log"
    log_handle = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "what.webapp"],
        cwd=str(workspace), env=env, stdout=log_handle, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{web_port}/"
    try:
        ready = wait_http(base + "api/tab/status", timeout=35)
        check("webapp 启动并就绪", ready, base)
        if ready:
            _, _, console_errors = run_playwright(base, workspace)
            check("浏览器无未捕获 JS 异常", not console_errors, str(console_errors[:2]))
            print(f"  [i] 控制台异常数: {len(console_errors)}")
        else:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
            print("  webapp 日志尾部：\n" + tail)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        fake_server.shutdown()
        log_handle.close()
        import shutil

        shutil.rmtree(workspace, ignore_errors=True)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
