"""v67 预设按钮回归测试：可选中、保存生效、刷新保持。

背景（真实 bug）：v66 的「预设」下拉框只改内存里的 cfg.value，下拉框选完立刻跳回「预设」，
页面上没有任何可见变化；刷新后看不出当前预设，重启服务后参数又回默认——用户反馈"预设按钮点不动"。

本测试验证 v67 修复：
- API：apply 后写 output/model-presets.json（active）+ .env（重启仍生效）；save/delete/非法输入；
- 前端：内联 JS 有预设下拉/存为预设/持久化提示，语法通过 node --check；
- 浏览器 E2E：用本机 Edge（playwright）真点一次，断言选中值保持、刷新后仍保持、参数真的变了。

用法：python tests/test_presets_v67.py
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 必须在导入 webapp 之前设好：预设持久化写到临时 .env，绝不改真实 .env
TMP = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_presets_"))
TMP_ENV = TMP / ".env"
os.environ["DSAGENT_ENV_PATH"] = str(TMP_ENV)
os.environ["DEEPSEEK_API_KEY"] = "test-key"
os.environ["DEEPSEEK_BASE_URL"] = "http://127.0.0.1:9/v1"
os.environ["DEEPSEEK_MODEL"] = "test-model"
os.environ["DSAGENT_NO_AUDIT"] = "1"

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


def temp_env_values() -> dict[str, str]:
    if not TMP_ENV.is_file():
        return {}
    values = {}
    for line in TMP_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def test_api() -> None:
    print("\n== 1. 预设 API（应用/持久化/保存/删除/边界） ==")
    from starlette.testclient import TestClient

    import dsagent.webapp as webapp

    state = webapp.get_state()
    old_workspace = state.cfg.workspace
    state.cfg.workspace = TMP  # 预设文件写到临时工作区
    client = TestClient(webapp.app)

    try:
        r = client.get("/api/model/presets")
        data = r.json()
        presets = data.get("presets") or {}
        check("GET /api/model/presets 200", r.status_code == 200 and data.get("ok") is True)
        check("默认预设齐全（快速/标准/严谨）",
              {"快速", "标准", "严谨"}.issubset(set(presets)), str(list(presets)))
        check("初始 active 为空", data.get("active") == "", repr(data.get("active")))
        check("GET 同时返回当前运行参数", isinstance(data.get("params"), dict)
              and "max_tokens" in data["params"], str(data.get("params")))

        r = client.post("/api/model/presets", json={"action": "apply", "name": "严谨"})
        applied = r.json()
        check("应用「严谨」成功", r.status_code == 200 and applied.get("ok") is True
              and applied.get("applied") == "严谨", str(applied)[:160])
        check("应用后 cfg 参数已变",
              state.cfg.max_tokens == 16000 and abs(state.cfg.temperature - 0.1) < 1e-6
              and state.cfg.max_steps == 120 and state.cfg.enable_thinking is True,
              f"max_tokens={state.cfg.max_tokens} temp={state.cfg.temperature} "
              f"steps={state.cfg.max_steps} thinking={state.cfg.enable_thinking}")
        check("应用后返回 persisted=True", applied.get("persisted") is True)

        preset_file = TMP / "output" / "model-presets.json"
        saved = json.loads(preset_file.read_text(encoding="utf-8")) if preset_file.is_file() else {}
        check("model-presets.json 落盘且 active=严谨", saved.get("active") == "严谨",
              str(saved.get("active")))
        check("model-presets.json 含预设定义", "严谨" in (saved.get("presets") or {}))

        env_values = temp_env_values()
        check("参数写入 .env（max_tokens）", env_values.get("DSAGENT_MAX_TOKENS") == "16000",
              str(env_values.get("DSAGENT_MAX_TOKENS")))
        check("参数写入 .env（temperature/max_steps/thinking）",
              env_values.get("DSAGENT_TEMPERATURE") == "0.1"
              and env_values.get("DSAGENT_MAX_STEPS") == "120"
              and env_values.get("DSAGENT_ENABLE_THINKING") == "1",
              str({k: env_values.get(k) for k in ("DSAGENT_TEMPERATURE", "DSAGENT_MAX_STEPS",
                                                  "DSAGENT_ENABLE_THINKING")}))

        r = client.get("/api/model/presets")
        check("再次 GET 回显 active=严谨（刷新保持的基础）",
              r.json().get("active") == "严谨", str(r.json().get("active")))

        info = client.get("/api/tab/info").json()
        check("/api/tab/info 带 preset 字段", info.get("preset") == "严谨", str(info.get("preset")))
        check("/api/tab/info 带 model_health（页面状态灯修复）", "model_health" in info)

        r = client.post("/api/model/presets", json={"action": "apply", "name": "不存在"})
        check("应用不存在的预设 → 404", r.status_code == 404, str(r.status_code))

        r = client.post("/api/model/presets", json={"action": "乱写", "name": "快速"})
        check("非法 action → 400", r.status_code == 400, str(r.status_code))

        # 保存自定义预设：传字符串/越界值，验证清洗与钳制
        r = client.post("/api/model/presets", json={
            "action": "save", "name": "我的",
            "params": {"temperature": "0.55", "max_tokens": "3333",
                       "max_steps": "77", "enable_thinking": "false"}})
        saved_resp = r.json()
        mine = (saved_resp.get("presets") or {}).get("我的") or {}
        check("保存自定义预设成功", r.status_code == 200 and saved_resp.get("saved") == "我的"
              and saved_resp.get("ok") is True, str(saved_resp)[:160])
        check("字符串参数被清洗成数字/布尔",
              mine.get("temperature") == 0.55 and mine.get("max_tokens") == 3333
              and mine.get("max_steps") == 77 and mine.get("enable_thinking") is False, str(mine))

        r = client.post("/api/model/presets", json={
            "action": "save", "name": "越界",
            "params": {"temperature": 99, "max_tokens": 1, "max_steps": 9999}})
        clamped = (r.json().get("presets") or {}).get("越界") or {}
        check("越界参数被钳制到合法范围",
              clamped.get("temperature") == 2.0 and clamped.get("max_tokens") == 256
              and clamped.get("max_steps") == 500, str(clamped))

        r = client.post("/api/model/presets", json={"action": "save"})
        auto_name = r.json().get("saved") or ""
        check("不带名称时自动生成预设名", bool(auto_name), auto_name)

        r = client.post("/api/model/presets", json={"action": "delete", "name": "不存在"})
        check("删除不存在的预设 → 404", r.status_code == 404, str(r.status_code))

        r = client.post("/api/model/presets", json={"action": "delete", "name": "我的"})
        check("删除自定义预设成功且 active 不受影响",
              r.json().get("ok") is True and "我的" not in (r.json().get("presets") or {})
              and r.json().get("active") == "严谨", str(r.json())[:160])

        # 手动改参数也持久化（思考按钮 / 模型设置面板用到）
        r = client.post("/api/model/params/set", json={"enable_thinking": False,
                                                       "temperature": 0.4})
        check("手动设置参数返回 persisted=True", r.json().get("persisted") is True)
        check("手动设置写回 .env",
              temp_env_values().get("DSAGENT_ENABLE_THINKING") == "0"
              and temp_env_values().get("DSAGENT_TEMPERATURE") == "0.4",
              str({k: temp_env_values().get(k) for k in ("DSAGENT_ENABLE_THINKING",
                                                         "DSAGENT_TEMPERATURE")}))
        r = client.post("/api/model/params/set", json={"temperature": 0.35, "persist": False})
        check("persist=false 时只改本次不写 .env",
              r.json().get("persisted") is False
              and temp_env_values().get("DSAGENT_TEMPERATURE") == "0.4",
              str(temp_env_values().get("DSAGENT_TEMPERATURE")))

        # v66 扁平格式兼容（老用户 output/model-presets.json 是 {"快速": {...}}）
        preset_file.write_text(json.dumps(
            {"老预设": {"temperature": 0.5, "max_tokens": 4096, "enable_thinking": None,
                        "max_steps": 40}}, ensure_ascii=False), encoding="utf-8")
        data = client.get("/api/model/presets").json()
        check("兼容 v66 扁平预设文件", "老预设" in (data.get("presets") or {})
              and data.get("active") == "", str(data.get("active")))
        preset_file.write_text(json.dumps(
            {"presets": {"快速": {"temperature": 0.2, "max_tokens": 2048,
                                  "enable_thinking": False, "max_steps": 30}},
             "active": "不存在的预设"}, ensure_ascii=False), encoding="utf-8")
        data = client.get("/api/model/presets").json()
        check("文件里 active 失效时自动清空", data.get("active") == "", str(data.get("active")))

        # 真实 .env 不能被测试污染（干净解压目录可能没有 .env，按空处理）
        real_env_path = ROOT / ".env"
        real_env = real_env_path.read_text(encoding="utf-8", errors="replace") \
            if real_env_path.is_file() else ""
        check("真实项目 .env 未被测试改动",
              "DSAGENT_TEMPERATURE=0.4" not in real_env and "DSAGENT_MAX_TOKENS=3333" not in real_env)
    finally:
        state.cfg.workspace = old_workspace


def test_frontend() -> None:
    print("\n== 2. 前端预设控件与语法 ==")
    from dsagent.webui import INDEX_HTML

    for marker in ("presetSelect", "btnPresetSave", "refreshPresetSelect", "applyPresetToView",
                   "已写入 .env，刷新/重启后保持", "存为预设", "syncThinkingFromInfo"):
        check(f"页面含「{marker}」", marker in INDEX_HTML)

    # 选中后必须保持选中值，而不是重置成空
    check("选中后保留 sel.value = presetActive（不再跳回「预设」）",
          "sel.value = presetActive" in INDEX_HTML)
    check("预设区加载时回显 active", "sel.value = presetActive;" in INDEX_HTML
          and "d.active" in INDEX_HTML)

    match = re.search(r"<script>(.*?)</script>", INDEX_HTML, re.S)
    js = match.group(1) if match else ""
    node = shutil.which("node")
    if node:
        script = pathlib.Path(tempfile.gettempdir()) / "dsagent_presets_check.js"
        script.write_text(js, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        check("内联 JS node --check 通过", proc.returncode == 0,
              (proc.stderr or "")[:200].replace("\n", " "))
        script.unlink(missing_ok=True)
    else:
        check("无 node，跳过 JS 语法检查", True)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_browser_e2e() -> None:
    print("\n== 3. 浏览器 E2E：真点预设 → 刷新保持 ==")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        check("无 playwright，跳过浏览器 E2E", True, str(exc)[:80])
        return

    port = _free_port()
    workspace = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_presets_e2e_"))
    env = dict(os.environ)
    env.update({
        "PYTHONPATH": str(ROOT),
        "DSAGENT_WEB_HOST": "127.0.0.1",
        "DSAGENT_WEB_PORT": str(port),
        "DSAGENT_ENV_PATH": str(workspace / ".env"),
        "DSAGENT_NO_AUDIT": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    })
    proc = subprocess.Popen([sys.executable, "-m", "dsagent.webapp"],
                            cwd=str(workspace), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 30
        ready = False
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(base + "/api/tab/info", timeout=1.5) as resp:
                    resp.read(200)
                ready = True
                break
            except Exception:
                time.sleep(0.4)
        check("E2E 临时服务启动", ready, base)
        if not ready:
            return
        with sync_playwright() as play:
            browser = play.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/", wait_until="load", timeout=25000)
            page.wait_for_timeout(2200)
            check("浏览器里出现预设下拉框（不是隐形/未挂载）",
                  page.locator("#presetSelect").count() == 1)
            box = page.locator("#presetSelect").bounding_box()
            check("预设下拉框可见（有宽高）", bool(box) and box.get("width", 0) > 30
                  and box.get("height", 0) > 15, str(box))
            check("出现「存为预设」按钮", page.locator("#btnPresetSave").count() == 1)

            page.select_option("#presetSelect", "严谨")
            page.wait_for_timeout(1500)
            selected = page.eval_on_selector("#presetSelect", "el => el.value")
            status = page.locator("#status").inner_text()
            check("选中「严谨」后下拉框保持选中（不再跳回空）", selected == "严谨", selected)
            check("状态栏给出可见反馈", "已应用预设" in status and "严谨" in status, status[:120])
            with urllib.request.urlopen(base + "/api/model/params", timeout=5) as resp:
                params = json.loads(resp.read().decode("utf-8"))
            check("服务端参数真的变了", params.get("max_tokens") == 16000
                  and params.get("max_steps") == 120, str(params))
            env_text = (workspace / ".env").read_text(encoding="utf-8")
            check("浏览器点击触发 .env 持久化", "DSAGENT_MAX_TOKENS=16000" in env_text)

            page.reload(wait_until="load", timeout=25000)
            page.wait_for_timeout(2200)
            after_reload = page.eval_on_selector("#presetSelect", "el => el.value")
            check("刷新后下拉框仍显示「严谨」（刷新保持）", after_reload == "严谨", after_reload)
            model_chip = page.locator("#modelChip").inner_text()
            check("顶部模型标签显示当前预设", "预设:严谨" in model_chip, model_chip)
            check("浏览器无 JS 异常", not errors, str(errors[:2]))
            page.screenshot(path=str(ROOT / "output" / "preset-v67-e2e.png"))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(workspace, ignore_errors=True)


def main() -> int:
    print("=" * 64)
    print("v67 预设按钮测试（可选中 / 保存生效 / 刷新保持）")
    print("=" * 64)
    test_api()
    test_frontend()
    test_browser_e2e()
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
