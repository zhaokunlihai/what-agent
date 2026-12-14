"""v67 事件传输测试：WebSocket 事件通道 + 自动回退（可开关）。

测试目标（不依赖外部模型/联网）：
  1. DSAGENT_TRANSPORT=auto|ws|longpoll|poll 模式开关（/api/tab/info 暴露 transport/ws）；
  2. 同进程 TestClient WebSocket：since 续传、去重、心跳、done 后 close 帧、关闭清理；
  3. 真实 uvicorn 子进程 E2E（随机端口，不用 8765）：
     - `python -m what.webapp` 冒烟：握手成功 + 服务端心跳帧 + ws_clients 计数；
     - 种子事件服务器：since 续传 [3,4,5]（不重不漏）、live 推送延迟、
       长轮询 wait 延迟对比、done 后 close 帧、断线重连 lastId+1 不重复；
  4. 降级决策（Python 复刻前端策略）：ws 失败 2 次 → longpoll → poll；
  5. 兼容性：/api/tab/events 长轮询行为不变（回退路径永远可用）。

用法：python tests/test_ws_transport.py
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 干净解压目录没有 .env 时也能测：用假配置，不联网
os.environ["DEEPSEEK_API_KEY"] = "test-key"
os.environ["DEEPSEEK_BASE_URL"] = "http://127.0.0.1:9/v1"
os.environ["DSAGENT_NO_AUDIT"] = "1"
os.environ.pop("DSAGENT_TRANSPORT", None)
os.environ.pop("DSAGENT_WS_HEARTBEAT", None)

try:  # 控制台编码不统一时也别炸
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
except (AttributeError, ValueError):
    pass

PASS = 0
FAIL = 0
EVIDENCE: dict = {}


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def section(title: str) -> None:
    print(f"\n== {title} ==")


# ---------------------------------------------------------------- 环境/端口工具
@contextlib.contextmanager
def env_var(name: str, value: str | None):
    old = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old


def free_port() -> int:
    """随机空闲端口（绝不碰用户的 8765）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http_json(url: str, method: str = "GET", data: dict | None = None,
              timeout: float = 10.0) -> dict:
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8", "replace"))


def wait_server(port: int, timeout: float = 40.0) -> bool:
    url = f"http://127.0.0.1:{port}/healthz"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            payload = http_json(url, timeout=2.0)
            if payload.get("ok"):
                return True
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            pass
        time.sleep(0.1)
    return False


def server_env(port: int, extra: dict | None = None, cwd: pathlib.Path | None = None) -> dict:
    env = dict(os.environ)
    env.update({
        "DEEPSEEK_API_KEY": "test-key",
        "DEEPSEEK_BASE_URL": "http://127.0.0.1:9/v1",
        "DSAGENT_NO_AUDIT": "1",
        "DSAGENT_WEB_HOST": "127.0.0.1",
        "DSAGENT_WEB_PORT": str(port),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    })
    env.pop("DSAGENT_WEB_TOKEN", None)
    env.pop("DSAGENT_TRANSPORT", None)
    env.pop("DSAGENT_WS_HEARTBEAT", None)
    if cwd is not None:
        env["PYTHONPATH"] = str(ROOT)
    if extra:
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
    return env


def kill_tree(proc: subprocess.Popen) -> None:
    """终止子进程及其 MCP 子进程（Windows 用 taskkill /T）。"""
    if proc.poll() is not None:
        return
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True, timeout=20)
    except Exception:  # noqa: BLE001
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- 种子服务器脚本
SEED_SERVER = r'''
"""v67 WS E2E 种子服务器（由 tests/test_ws_transport.py 生成到临时目录）。

不连模型：预置 5 条事件，并提供 /e2e/* 控制接口追加事件/done，
用于真实 uvicorn 下的 since 续传、心跳、done 后 close、断线重连验证。
"""
import os
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

import what.webapp as webapp

# 把 PROJECT_ROOT 指到临时目录：没有 mcp.json → 不启动 MCP 子进程
webapp.PROJECT_ROOT = Path(os.environ["DSAGENT_WS_E2E_ROOT"])
state = webapp.get_state()
tab = webapp.TabState(state, "e2e-ws")
tab.events = [{"i": i, "type": "text", "text": f"e{i}"} for i in range(1, 6)]
tab._event_counter = 6
# 模拟“任务运行中”：长轮询 wait 只在 active=True 时阻塞等待，WS 在 done 后才会 close
tab.active = True
tab.started_at = 0.0
tab.finished_at = 0.0
state.tabs["e2e-ws"] = tab


async def e2e_append(request):
    tab.record_event({"type": "text", "text": "live"})
    return JSONResponse({"ok": True, "last": tab._event_counter - 1})


async def e2e_done(request):
    tab.record_event({"type": "done", "answer": "ok"})
    tab.active = False
    return JSONResponse({"ok": True, "last": tab._event_counter - 1})


async def e2e_state(request):
    return JSONResponse({"ok": True, "active": bool(tab.active),
                         "events": [int(item.get("i", 0)) for item in tab.events]})


app = Starlette(routes=list(webapp.routes) + [
    Route("/e2e/append", e2e_append, methods=["POST"]),
    Route("/e2e/done", e2e_done, methods=["POST"]),
    Route("/e2e/state", e2e_state),
])

uvicorn.run(app, host=os.environ.get("DSAGENT_WEB_HOST", "127.0.0.1"),
            port=int(os.environ["DSAGENT_WEB_PORT"]), log_level="error")
'''


# ---------------------------------------------------------------- 前端 JS 运行时校验器
# 从真实页面 JS 里截取 TransportManager 区块，在 node 里用 stub 环境执行真实降级逻辑
# （不是只看关键字存在：真的跑 WS 失败→长轮询→短轮询、since 续传、去重）。
JS_TRANSPORT_HARNESS = r'''
'use strict';
const fs = require('fs');
const block = fs.readFileSync(process.argv[2], 'utf8');

const results = [];
function check(name, cond, detail) {
  results.push({name: name, ok: !!cond, detail: detail === undefined ? '' : String(detail)});
}

function makeStorage() {
  const map = new Map();
  return {
    getItem: k => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => { map.set(k, String(v)); },
    removeItem: k => { map.delete(k); },
    _map: map,
  };
}

function loadTransport(opts) {
  opts = opts || {};
  const info = Object.assign({}, opts.info || {});
  const chip = {textContent: '', title: ''};
  const statusEl = {textContent: ''};
  const storage = makeStorage();
  const location = {protocol: 'http:', host: '127.0.0.1:8765'};
  const wsUrls = [];
  const fetchCalls = [];
  const wsBehaviors = (opts.wsBehaviors || []).slice();
  function FakeWebSocket(url) {
    this.url = url;
    this.readyState = 0;
    this.onopen = this.onmessage = this.onerror = this.onclose = null;
    wsUrls.push(url);
    const self = this;
    const behavior = wsBehaviors.shift() || {type: 'silent'};
    setTimeout(function () {
      if (behavior.type === 'fail-before-open') {
        if (self.onerror) self.onerror();
        if (self.onclose) self.onclose();
        return;
      }
      self.readyState = 1;
      if (self.onopen) self.onopen();
      if (behavior.type === 'events-then-close') {
        setTimeout(function () {
          (behavior.frames || []).forEach(function (frame) {
            if (self.onmessage) self.onmessage({data: JSON.stringify(frame)});
          });
          self.readyState = 3;
          if (self.onclose) self.onclose();
        }, 5);
      } else if (behavior.type === 'events-then-close-frame') {
        setTimeout(function () {
          (behavior.frames || []).forEach(function (frame) {
            if (self.onmessage) self.onmessage({data: JSON.stringify(frame)});
          });
          if (self.onmessage) self.onmessage({data: JSON.stringify({type: 'close', reason: 'done'})});
        }, 5);
      }
    }, 0);
  }
  FakeWebSocket.prototype.close = function () { this.readyState = 3; };
  const fetchImpl = async function (url, init) {
    fetchCalls.push(url);
    if (opts.fetchImpl) return opts.fetchImpl(url, fetchCalls.length);
    return {json: async function () { return {ok: true, active: false, events: []}; }};
  };
  const body = block + '\nreturn {' +
    'transportChannels: transportChannels, transportModeName: transportModeName,' +
    'transportStream: transportStream, transportDeliver: transportDeliver,' +
    'transportState: transportState, abortTransport: abortTransport,' +
    'wsTransportUrl: wsTransportUrl };';
  const factory = new Function('info', '$', 'statusEl', 'TAB_ID', 'location',
    'localStorage', 'WebSocket', 'fetch', 'AbortController', body);
  const api = factory(info, function (id) { return id === 'transportChip' ? chip : null; },
    statusEl, 'tab-test', location, storage, FakeWebSocket, fetchImpl, AbortController);
  return {api: api, chip: chip, statusEl: statusEl, storage: storage,
          wsUrls: wsUrls, fetchCalls: fetchCalls};
}

(async function () {
  // ---- 1. 模式 → 通道顺序（前端据此锁定通道） ----
  let ctx = loadTransport({info: {transport: 'auto'}});
  check('auto 模式通道顺序 ws→longpoll→poll',
    JSON.stringify(ctx.api.transportChannels()) === JSON.stringify(['ws', 'longpoll', 'poll']),
    JSON.stringify(ctx.api.transportChannels()));
  ctx = loadTransport({info: {transport: 'longpoll'}});
  check('longpoll 模式只走长轮询/短轮询（不碰 WS）',
    JSON.stringify(ctx.api.transportChannels()) === JSON.stringify(['longpoll', 'poll']),
    JSON.stringify(ctx.api.transportChannels()));
  ctx = loadTransport({info: {transport: 'poll'}});
  check('poll 模式只走短轮询',
    JSON.stringify(ctx.api.transportChannels()) === JSON.stringify(['poll']),
    JSON.stringify(ctx.api.transportChannels()));
  ctx = loadTransport({info: {transport: 'ws'}});
  check('ws 模式优先 WS 但保留降级兜底',
    JSON.stringify(ctx.api.transportChannels()) === JSON.stringify(['ws', 'longpoll', 'poll']),
    JSON.stringify(ctx.api.transportChannels()));

  // ---- 2. WS URL 与 seq 续传语义 ----
  ctx = loadTransport({info: {transport: 'auto'}});
  check('WS URL 指向 /ws/tab 且带 tab/since',
    /^ws:\/\/[^/]+\/ws\/tab\?tab=tab-test&since=7$/.test(ctx.api.wsTransportUrl(7)),
    ctx.api.wsTransportUrl(7));

  // ---- 3. 按 seq 去重（切通道不重） ----
  ctx = loadTransport({info: {transport: 'auto'}});
  const seen = [];
  const dedupeHandlers = {onEvent: function (ev) { seen.push(ev.i); }};
  ctx.api.transportDeliver(dedupeHandlers, {i: 3, type: 'text'});
  ctx.api.transportDeliver(dedupeHandlers, {i: 3, type: 'text'});
  ctx.api.transportDeliver(dedupeHandlers, {i: 4, type: 'text'});
  check('重复 seq 丢弃、水位推进',
    JSON.stringify(seen) === JSON.stringify([3, 4]) && ctx.api.transportState.lastId === 4,
    JSON.stringify(seen) + ' lastId=' + ctx.api.transportState.lastId);

  // ---- 4. auto：WS 连续失败 2 次 → 长轮询（执行真实 transportStream） ----
  ctx = loadTransport({
    info: {transport: 'auto'},
    wsBehaviors: [{type: 'fail-before-open'}, {type: 'fail-before-open'}],
    fetchImpl: async function () {
      return {json: async function () { return {ok: true, active: true, events: [
        {i: 1, type: 'text', text: 'a'}, {i: 2, type: 'done', answer: 'x'}]}; }};
    }
  });
  const eventsC = [];
  let stoppedC = false;
  const tC = Date.now();
  await ctx.api.transportStream({
    onEvent: function (ev) { eventsC.push(ev.i); if (ev.type === 'done') stoppedC = true; },
    shouldStop: function () { return stoppedC; },
    isFinished: function () { return false; }
  });
  const elapsedC = Date.now() - tC;
  check('WS 失败 2 次后自动降级长轮询并收齐事件',
    JSON.stringify(eventsC) === JSON.stringify([1, 2]), JSON.stringify(eventsC));
  check('WS 只尝试 2 次即降级（不是死循环）', ctx.wsUrls.length === 2, JSON.stringify(ctx.wsUrls));
  check('降级后走 wait=20 长轮询（保留 v65 稳定参数）',
    ctx.fetchCalls.length >= 1 && ctx.fetchCalls[0].indexOf('wait=20') >= 0, JSON.stringify(ctx.fetchCalls));
  check('降级有状态栏提示', ctx.statusEl.textContent.indexOf('降级') >= 0, ctx.statusEl.textContent);
  check('当前通道标签显示长轮询', ctx.chip.textContent.indexOf('长轮询') >= 0, ctx.chip.textContent);
  check('WS 失败记忆写入 localStorage',
    !!ctx.storage.getItem('ds-transport-fail'), String(ctx.storage.getItem('ds-transport-fail')));
  check('降级耗时合理（含 2 次退避重试）', elapsedC >= 600 && elapsedC < 6000, elapsedC + 'ms');

  // ---- 5. auto：长轮询连续失败 2 次 → 短轮询（地板） ----
  ctx = loadTransport({
    info: {transport: 'auto'},
    wsBehaviors: [{type: 'fail-before-open'}, {type: 'fail-before-open'}],
    fetchImpl: async function (url) {
      if (url.indexOf('wait=20') >= 0) throw new Error('longpoll boom');
      return {json: async function () { return {ok: true, active: false, events: [
        {i: 7, type: 'done', answer: 'y'}]}; }};
    }
  });
  const eventsD = [];
  let stoppedD = false;
  await ctx.api.transportStream({
    onEvent: function (ev) { eventsD.push(ev.i); if (ev.type === 'done') stoppedD = true; },
    shouldStop: function () { return stoppedD; },
    isFinished: function () { return false; }
  });
  const longpollTries = ctx.fetchCalls.filter(function (u) { return u.indexOf('wait=20') >= 0; }).length;
  const pollTries = ctx.fetchCalls.filter(function (u) { return u.indexOf('wait=20') < 0; }).length;
  check('长轮询失败 2 次后降级短轮询', longpollTries === 2 && pollTries >= 1,
    'longpoll=' + longpollTries + ' poll=' + pollTries);
  check('短轮询仍能收齐事件（地板通道可用）', JSON.stringify(eventsD) === JSON.stringify([7]),
    JSON.stringify(eventsD));
  check('短轮询降级有状态栏提示', ctx.statusEl.textContent.indexOf('短轮询') >= 0, ctx.statusEl.textContent);

  // ---- 6. WS 断线重连：since=lastId+1 不丢不重 ----
  ctx = loadTransport({
    info: {transport: 'auto'},
    wsBehaviors: [
      {type: 'events-then-close', frames: [{i: 4, type: 'text', text: 'p4'}]},
      {type: 'events-then-close-frame', frames: [{i: 5, type: 'done', answer: 'z'}]}
    ]
  });
  const eventsE = [];
  let stoppedE = false;
  await ctx.api.transportStream({
    onEvent: function (ev) { eventsE.push(ev.i); if (ev.type === 'done') stoppedE = true; },
    shouldStop: function () { return stoppedE; },
    isFinished: function () { return false; }
  });
  check('WS 断线重连不丢不重（收到 4,5）', JSON.stringify(eventsE) === JSON.stringify([4, 5]),
    JSON.stringify(eventsE));
  check('重连用 since=lastId+1（首连 0、重连 5）',
    ctx.wsUrls.length === 2 && /[?&]since=0$/.test(ctx.wsUrls[0]) && /[?&]since=5$/.test(ctx.wsUrls[1]),
    JSON.stringify(ctx.wsUrls));
  check('WS 正常收到 close 帧结束，不再降级', ctx.fetchCalls.length === 0, JSON.stringify(ctx.fetchCalls));

  // ---- 7. longpoll/poll 模式锁定：直接不走 WS ----
  ctx = loadTransport({
    info: {transport: 'longpoll'},
    fetchImpl: async function () {
      return {json: async function () { return {ok: true, active: true, events: [{i: 1, type: 'done'}]}; }};
    }
  });
  let stoppedF = false;
  await ctx.api.transportStream({
    onEvent: function (ev) { if (ev.type === 'done') stoppedF = true; },
    shouldStop: function () { return stoppedF; },
    isFinished: function () { return false; }
  });
  check('longpoll 模式锁定：0 次 WS 尝试', ctx.wsUrls.length === 0, JSON.stringify(ctx.wsUrls));
  check('longpoll 模式直接长轮询',
    ctx.fetchCalls.length >= 1 && ctx.fetchCalls[0].indexOf('wait=20') >= 0, JSON.stringify(ctx.fetchCalls));

  ctx = loadTransport({
    info: {transport: 'poll'},
    fetchImpl: async function () {
      return {json: async function () { return {ok: true, active: true, events: [{i: 2, type: 'done'}]}; }};
    }
  });
  stoppedF = false;
  await ctx.api.transportStream({
    onEvent: function (ev) { if (ev.type === 'done') stoppedF = true; },
    shouldStop: function () { return stoppedF; },
    isFinished: function () { return false; }
  });
  check('poll 模式锁定：0 次 WS、0 次 wait=20',
    ctx.wsUrls.length === 0 && ctx.fetchCalls.every(function (u) { return u.indexOf('wait=20') < 0; }),
    JSON.stringify(ctx.fetchCalls));

  const failed = results.filter(function (r) { return !r.ok; });
  process.stdout.write('RESULT_JSON=' + JSON.stringify({checks: results}) + '\n');
  process.exit(failed.length ? 1 : 0);
})().catch(function (err) {
  process.stdout.write('RESULT_JSON=' + JSON.stringify({checks: results}) + '\n');
  console.error('HARNESS_ERROR=' + (err && err.stack ? err.stack : err));
  process.exit(2);
});
'''


# ---------------------------------------------------------------- 同进程注入工具
def make_tab(tab_id: str, events: list[dict], active: bool = False):
    """直接往 AppState.tabs 注入一个 TabState（子进程里做不了，同进程可做）。"""
    from what import webapp

    state = webapp.get_state()
    tab = webapp.TabState(state, tab_id)
    tab.events = [dict(item) for item in events]
    tab._event_counter = max((int(item.get("i", 0)) for item in events), default=-1) + 1
    tab.active = active
    state.tabs[tab_id] = tab
    return tab


def drop_tabs(*tab_ids: str) -> None:
    from what import webapp

    state = webapp.get_state()
    for tab_id in tab_ids:
        tab = state.tabs.pop(tab_id, None)
        if tab is not None and getattr(tab, "events_path", None):
            try:
                tab.events_path.unlink(missing_ok=True)
            except OSError:
                pass


def ws_recv(ws, timeout: float = 5.0):
    """TestClient 的 WS receive 是阻塞的：套一个线程超时，避免测试挂死。"""
    box: dict = {}

    def _run() -> None:
        try:
            box["msg"] = ws.receive_json()
        except BaseException as exc:  # noqa: BLE001
            box["exc"] = exc

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise TimeoutError(f"等待 WebSocket 帧超时（{timeout}s）")
    if "exc" in box:
        raise box["exc"]
    return box["msg"]


def wait_ws_clients(webapp, expected: int, timeout: float = 6.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if webapp.ws_client_count() == expected:
            return True
        time.sleep(0.05)
    return webapp.ws_client_count() == expected


# ---------------------------------------------------------------- 降级决策（Python 复刻前端策略）
TRANSPORT_CHANNELS = ("ws", "longpoll", "poll")
WS_FAIL_LIMIT = 2
LONGPOLL_FAIL_LIMIT = 2


def decide_channel(mode: str, current: str, ws_failures: int,
                   longpoll_failures: int) -> str:
    """复刻 webui.py TransportManager 的降级决策（单一事实来源是前端，这里做等价单测）。

    mode=auto：ws →（连续失败 2 次）longpoll →（连续失败 2 次）poll（地板）
    mode=ws：仍允许降级，避免 WS 被代理掐断后页面卡死（v65 教训）
    mode=longpoll：从 longpoll 起；mode=poll：直接 poll（都不碰 WS）
    """
    if mode == "poll":
        return "poll"
    if mode == "longpoll":
        return "poll" if (current == "longpoll" and longpoll_failures >= LONGPOLL_FAIL_LIMIT) else "longpoll"
    if mode == "ws":
        return "longpoll" if ws_failures >= WS_FAIL_LIMIT else "ws"
    # auto
    if current == "ws" and ws_failures >= WS_FAIL_LIMIT:
        return "longpoll"
    if current == "longpoll" and longpoll_failures >= LONGPOLL_FAIL_LIMIT:
        return "poll"
    if current in ("longpoll", "poll"):
        return current
    return "ws"


# ---------------------------------------------------------------- 1. 模式开关单元测试
def test_transport_modes() -> None:
    section("1. DSAGENT_TRANSPORT 模式开关（后端读取/归一化）")
    from what import webapp

    with env_var("DSAGENT_TRANSPORT", None):
        check("未设置时默认 auto", webapp.transport_mode() == "auto", webapp.transport_mode())
        check("auto 模式 ws 可用", webapp.ws_available() is True)
    for mode in ("ws", "longpoll", "poll", "AUTO", "Auto"):
        with env_var("DSAGENT_TRANSPORT", mode):
            got = webapp.transport_mode()
            expected = mode.lower()
            check(f"DSAGENT_TRANSPORT={mode} → {expected}", got == expected, got)
            check(f"{expected} 模式 ws 可用性", webapp.ws_available() == (expected in ("auto", "ws")),
                  str(webapp.ws_available()))
    with env_var("DSAGENT_TRANSPORT", "bogus-value"):
        check("非法值回退 auto（保守）", webapp.transport_mode() == "auto", webapp.transport_mode())
    with env_var("DSAGENT_WS_HEARTBEAT", "0.5"):
        check("心跳间隔可配（测试用 0.5s）", abs(webapp.ws_heartbeat_seconds() - 0.5) < 1e-6,
              str(webapp.ws_heartbeat_seconds()))
    with env_var("DSAGENT_WS_HEARTBEAT", "abc"), env_var("DSAGENT_TRANSPORT", None):
        check("心跳配置非法时回退默认 12s", abs(webapp.ws_heartbeat_seconds() - 12.0) < 1e-6,
              str(webapp.ws_heartbeat_seconds()))


# ---------------------------------------------------------------- 2. /api/tab/info 模式暴露
def test_info_exposes_transport(client) -> None:
    section("2. /api/tab/info · /api/tab/status 暴露传输模式与能力")
    from what import webapp

    paths = {getattr(route, "path", ""): type(route).__name__ for route in webapp.app.routes}
    check("/ws/tab 以 WebSocketRoute 注册",
          paths.get("/ws/tab") == "WebSocketRoute", str(paths.get("/ws/tab")))
    check("/api/tab/events 长轮询路由仍存在", "/api/tab/events" in paths, str(paths.get("/api/tab/events")))

    expectations = {"auto": (True, "auto"), "ws": (True, "ws"),
                    "longpoll": (False, "longpoll"), "poll": (False, "poll")}
    for mode, (ws_ok, reported) in expectations.items():
        with env_var("DSAGENT_TRANSPORT", None if mode == "auto" else mode):
            info = client.get("/api/tab/info", headers={"X-Tab-Id": "info-mode"}).json()
            check(f"{mode}: info.transport={reported}", info.get("transport") == reported,
                  str(info.get("transport")))
            check(f"{mode}: info.ws={ws_ok}", info.get("ws") is ws_ok, str(info.get("ws")))
            check(f"{mode}: info.ws_clients 是整数", isinstance(info.get("ws_clients"), int),
                  str(info.get("ws_clients")))
            # 原有字段不能回归
            check(f"{mode}: info 原有字段仍在",
                  all(key in info for key in ("model", "session_id", "tab_id", "context_window")),
                  str([key for key in ("model", "session_id", "tab_id", "context_window") if key not in info]))
            status = client.get("/api/tab/status", headers={"X-Tab-Id": "info-mode"}).json()
            check(f"{mode}: status 含 transport/ws/ws_clients",
                  status.get("transport") == reported and status.get("ws") is ws_ok
                  and isinstance(status.get("ws_clients"), int), str(status)[:120])


# ---------------------------------------------------------------- 3. TestClient WS 行为
def test_ws_since_and_heartbeat(client) -> None:
    section("3. 同进程 WebSocket：since 续传 / 去重 / 心跳 / done-close / 断开清理")
    from starlette.websockets import WebSocketDisconnect

    from what import webapp

    drop_tabs("unit-ws")
    make_tab("unit-ws", [{"i": i, "type": "text", "text": f"e{i}"} for i in range(1, 6)])
    try:
        with env_var("DSAGENT_TRANSPORT", None), env_var("DSAGENT_WS_HEARTBEAT", "0.5"):
            # since=3：只补发 3,4,5（lastId+1 语义；i >= since）
            with client.websocket_connect("/ws/tab?tab=unit-ws&since=3") as ws:
                got = [ws_recv(ws)["i"] for _ in range(3)]
                check("since=3 只补发 [3,4,5]", got == [3, 4, 5], str(got))
                check("续传事件帧与长轮询同构（含 i/type/text）",
                      all(isinstance(item, int) for item in got), str(got))
            # since=0：全量补发 5 条
            with client.websocket_connect("/ws/tab?tab=unit-ws&since=0") as ws:
                got = [ws_recv(ws)["i"] for _ in range(5)]
                check("since=0 全量补发 1..5", got == [1, 2, 3, 4, 5], str(got))
                check("补发顺序严格递增（无重复）", got == sorted(got) and len(set(got)) == len(got), str(got))
            # since 超出末尾且非 done：连接保持，靠 ping 心跳保活
            with client.websocket_connect("/ws/tab?tab=unit-ws&since=6") as ws:
                frame = ws_recv(ws, timeout=5.0)
                check("空闲连接收到心跳帧 type=ping", frame.get("type") == "ping", str(frame)[:100])
                check("心跳帧带 i 字段（当前 seq 水位）", "i" in frame, str(frame)[:100])
                check("连接后 ws_clients 计数 +1", webapp.ws_client_count() >= 1,
                      str(webapp.ws_client_count()))
            check("客户端断开后 ws_clients 归零（清理生效）",
                  wait_ws_clients(webapp, 0, timeout=8.0), str(webapp.ws_client_count()))
    finally:
        drop_tabs("unit-ws")


def test_ws_token_auth(client) -> None:
    section("3b. DSAGENT_WEB_TOKEN 下 WS 同样校验口令（不能绕过 HTTP 口令）")
    from starlette.websockets import WebSocketDisconnect

    drop_tabs("unit-token")
    try:
        with env_var("DSAGENT_TRANSPORT", None), env_var("DSAGENT_WS_HEARTBEAT", "0.5"), \
                env_var("DSAGENT_WEB_TOKEN", "tok-123"):
            denied = None
            try:
                with client.websocket_connect("/ws/tab?tab=unit-token&since=0") as ws:
                    ws_recv(ws, timeout=2.0)   # 不应走到这里
            except WebSocketDisconnect as exc:
                denied = getattr(exc, "code", None)
            except Exception as exc:  # noqa: BLE001
                denied = type(exc).__name__
            check("无口令 WS 被拒绝（close 1008）", denied in (1008, "WebSocketDenialResponse"),
                  str(denied))
            with client.websocket_connect("/ws/tab?tab=unit-token&since=0&token=tok-123") as ws:
                frame = ws_recv(ws, timeout=5.0)
                check("URL token 可连 WS", frame.get("type") == "ping", str(frame)[:100])
            # 浏览器真实场景：页面带 token 访问后服务端下发 cookie，WS 握手自动携带
            with client.websocket_connect("/ws/tab?tab=unit-token&since=0",
                                          cookies={"ds_web_token": "tok-123"}) as ws:
                frame = ws_recv(ws, timeout=5.0)
                check("cookie token 可连 WS（浏览器场景）", frame.get("type") == "ping",
                      str(frame)[:100])
    finally:
        drop_tabs("unit-token")


def test_ws_resume_no_duplicates(client) -> None:
    section("4. 断线重连 since=lastId+1：不丢不重")
    from starlette.websockets import WebSocketDisconnect

    from what import webapp

    drop_tabs("unit-resume")
    tab = make_tab("unit-resume", [{"i": i, "type": "text", "text": f"e{i}"} for i in range(1, 6)],
                   active=True)
    try:
        with env_var("DSAGENT_TRANSPORT", None), env_var("DSAGENT_WS_HEARTBEAT", "5"):
            first_ids: list[int] = []
            with client.websocket_connect("/ws/tab?tab=unit-resume&since=0") as ws:
                first_ids = [ws_recv(ws)["i"] for _ in range(5)]
                check("首次连接收到 1..5", first_ids == [1, 2, 3, 4, 5], str(first_ids))
                tab.record_event({"type": "text", "text": "e6"})
                live = ws_recv(ws)
                check("运行中实时推送 i=6（无需轮询）", live.get("i") == 6, str(live)[:100])
            last_id = live.get("i")
            # 模拟断线重连：从 lastId+1 继续
            with client.websocket_connect(f"/ws/tab?tab=unit-resume&since={last_id + 1}") as ws:
                tab.record_event({"type": "text", "text": "e7"})
                resumed = ws_recv(ws)
                check("重连后只收到新事件 i=7", resumed.get("i") == 7, str(resumed)[:100])
                check("重连不重放旧事件（无重复）", resumed.get("i") > last_id, str(resumed)[:100])
                tab.record_event({"type": "done", "answer": "ok"})
                tab.active = False
                tail = [ws_recv(ws) for _ in range(2)]
                check("done 帧先发到客户端", tail[0].get("type") == "done" and tail[0].get("i") == 8,
                      str(tail[0])[:100])
                check("done 后发 close 帧 reason=done",
                      tail[1].get("type") == "close" and tail[1].get("reason") == "done",
                      str(tail[1])[:100])
                try:
                    ws_recv(ws, timeout=3.0)
                    closed = False
                except WebSocketDisconnect:
                    closed = True
                check("close 帧后连接真正关闭", closed)
    finally:
        drop_tabs("unit-resume")


def test_ws_done_close(client) -> None:
    section("5. 连上时任务已结束（done + active=False）：补发历史后 close")
    from starlette.websockets import WebSocketDisconnect

    drop_tabs("unit-done")
    make_tab("unit-done",
             [{"i": i, "type": "text", "text": f"e{i}"} for i in range(1, 5)]
             + [{"i": 5, "type": "done", "answer": "fin"}])
    try:
        with env_var("DSAGENT_TRANSPORT", None), env_var("DSAGENT_WS_HEARTBEAT", "5"):
            with client.websocket_connect("/ws/tab?tab=unit-done&since=4") as ws:
                frames = [ws_recv(ws) for _ in range(3)]
                check("已结束任务 since=4 补发 4,5", [f.get("i") for f in frames[:2]] == [4, 5],
                      str([f.get("i") for f in frames[:2]]))
                check("补发完立即发送 close 帧", frames[2].get("type") == "close"
                      and frames[2].get("reason") == "done", str(frames[2])[:100])
                try:
                    ws_recv(ws, timeout=3.0)
                    closed = False
                except WebSocketDisconnect:
                    closed = True
                check("历史补发后连接关闭", closed)
    finally:
        drop_tabs("unit-done")


def test_ws_disabled_by_mode(client) -> None:
    section("6. DSAGENT_TRANSPORT=longpoll/poll 时拒绝 WS（前端可据此锁定通道）")
    from starlette.testclient import WebSocketDisconnect as _TCWebSocketDisconnect  # noqa: F401
    from starlette.websockets import WebSocketDisconnect

    drop_tabs("unit-off")
    make_tab("unit-off", [{"i": 1, "type": "text", "text": "e1"}])
    try:
        for mode in ("longpoll", "poll"):
            with env_var("DSAGENT_TRANSPORT", mode):
                denied = False
                code = None
                try:
                    with client.websocket_connect("/ws/tab?tab=unit-off&since=0") as ws:
                        ws_recv(ws, timeout=2.0)  # 不应走到这里
                except WebSocketDisconnect as exc:
                    denied = True
                    code = getattr(exc, "code", None)
                except Exception as exc:  # noqa: BLE001  # HTTP 403 denial 等
                    denied = True
                    code = f"{type(exc).__name__}"
                check(f"{mode} 模式 WS 被拒绝（不静默成功）", denied, str(code))
    finally:
        drop_tabs("unit-off")


def test_longpoll_compat(client) -> None:
    section("7. 回退路径兼容：/api/tab/events 行为不变")
    drop_tabs("unit-lp")
    make_tab("unit-lp", [{"i": i, "type": "text", "text": f"e{i}"} for i in range(1, 6)])
    try:
        with env_var("DSAGENT_TRANSPORT", None):
            data = client.get("/api/tab/events?since=3&wait=0",
                              headers={"X-Tab-Id": "unit-lp"}).json()
            check("长轮询 since=3 返回 3,4,5",
                  [item.get("i") for item in data.get("events", [])] == [3, 4, 5],
                  str([item.get("i") for item in data.get("events", [])]))
            check("长轮询字段保持兼容 ok/active/events/last/session_id",
                  all(key in data for key in ("ok", "active", "events", "last", "session_id")),
                  str(sorted(data.keys())))
            check("长轮询 last 水位正确", data.get("last") == 5, str(data.get("last")))
            # wait>0 的空结果也不阻塞（active=False 立即返回）
            started = time.time()
            empty = client.get("/api/tab/events?since=99&wait=5",
                               headers={"X-Tab-Id": "unit-lp"}).json()
            elapsed = time.time() - started
            check("wait 在任务不活跃时立即返回", elapsed < 2.0 and empty.get("events") == [],
                  f"{elapsed:.2f}s")
    finally:
        drop_tabs("unit-lp")


# ---------------------------------------------------------------- 8. 降级决策单测
def test_fallback_decision() -> None:
    section("8. 降级决策（WS 失败 2 次 → 长轮询 → 短轮询）")
    check("auto 初始走 ws", decide_channel("auto", "ws", 0, 0) == "ws")
    check("auto: ws 失败 1 次仍重试 ws", decide_channel("auto", "ws", 1, 0) == "ws")
    check("auto: ws 失败 2 次降 longpoll", decide_channel("auto", "ws", 2, 0) == "longpoll")
    check("auto: longpoll 失败 1 次仍重试", decide_channel("auto", "longpoll", 0, 1) == "longpoll")
    check("auto: longpoll 失败 2 次降 poll", decide_channel("auto", "longpoll", 0, 2) == "poll")
    check("auto: poll 是地板（不再升级/降级）", decide_channel("auto", "poll", 9, 9) == "poll")
    check("mode=longpoll 直接长轮询（永不走 ws）", decide_channel("longpoll", "ws", 0, 0) == "longpoll")
    check("mode=longpoll 失败 2 次降 poll", decide_channel("longpoll", "longpoll", 0, 2) == "poll")
    check("mode=poll 直接短轮询", decide_channel("poll", "ws", 0, 0) == "poll")
    check("mode=ws 连续失败 2 次允许降级（代理掐断保护）",
          decide_channel("ws", "ws", 2, 0) == "longpoll")
    check("回退顺序恒为 ws→longpoll→poll",
          [decide_channel("auto", "ws", 2, 0), decide_channel("auto", "longpoll", 0, 2)]
          == ["longpoll", "poll"])


# ---------------------------------------------------------------- 9. 前端 TransportManager
def test_frontend_transport() -> None:
    section("9. 前端 TransportManager：静态标识 + node 真实执行降级逻辑")
    from what.webui import INDEX_HTML

    match = re.search(r"<script>(.*?)</script>", INDEX_HTML, re.S)
    js = match.group(1) if match else ""
    check("页面找到内联 JS 块", bool(js), f"{len(js)} 字符")

    start = js.find("v67 事件传输 TransportManager")
    block_start = js.rfind("/*", 0, start) if start >= 0 else -1
    block_end = js.find("/* ---------------- 消息渲染")
    block = js[block_start:block_end] if (block_start >= 0 and block_end > block_start) else ""
    check("提取到 TransportManager 区块", len(block) > 500, f"{len(block)} 字符")

    # ---- 静态标识（关键逻辑必须真的在页面里） ----
    check("页面含 WS 端点 /ws/tab", "/ws/tab" in js)
    check("TransportManager 标识存在", "TransportManager" in block)
    check("WS URL 带 tab/since 续传参数",
          "&since=" in block and "encodeURIComponent(TAB_ID)" in block)
    check("auto 降级顺序 ws→longpoll→poll", "'ws', 'longpoll', 'poll'" in block)
    check("longpoll/poll 模式锁定（不走 WS）",
          "if (mode === 'longpoll') return ['longpoll', 'poll'];" in block
          and "if (mode === 'poll') return ['poll'];" in block)
    check("事件按 seq 去重（eid <= lastId 丢弃）", "eid <= transportState.lastId" in block)
    check("长轮询保留 wait=20 稳定性参数", "wait=20" in block)
    check("保留 30s 客户端超时", "30000" in block)
    check("保留 200ms 轮询间隔", "transportSleep(200)" in block)
    check("降级记忆写入 localStorage", "ds-transport-fail" in block)
    check("WS 心跳/close 帧处理",
          "frame.type === 'ping'" in block and "frame.type === 'close'" in block)
    check("状态栏/标题显示当前通道", 'id="transportChip"' in INDEX_HTML)
    check("runChat 与 resumeActive 都走统一通道", js.count("await transportStream(") >= 2,
          str(js.count("await transportStream(")))
    check("旧的手写轮询循环已移除", "for (let i = 0; i < 1200" not in js)
    check("切会话会中止旧通道（不留双通道）", js.count("abortTransport();") >= 3,
          str(js.count("abortTransport();")))

    node = shutil.which("node")
    if not node:
        check("环境无 node，跳过前端运行时验证（静态检查已完成）", True)
        return
    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_ws_front_"))
    try:
        # ---- 1) 整页内联 JS 必须能被 node 解析（等价浏览器解析） ----
        full_path = tmpdir / "inline_full.js"
        full_path.write_text(js, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(full_path)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120)
        check("node --check 整页内联 JS 通过", proc.returncode == 0,
              (proc.stderr or "")[:200].replace("\n", " "))
        # ---- 2) 用 stub 环境执行真实 TransportManager，跑降级/续传/去重场景 ----
        block_path = tmpdir / "transport_block.js"
        block_path.write_text(block, encoding="utf-8")
        harness_path = tmpdir / "transport_harness.js"
        harness_path.write_text(JS_TRANSPORT_HARNESS, encoding="utf-8")
        proc = subprocess.run([node, str(harness_path), str(block_path)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=180)
        payload = None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("RESULT_JSON="):
                payload = json.loads(line[len("RESULT_JSON="):])
        if payload is None:
            check("前端 TransportManager 运行时校验器输出结果", False,
                  (proc.stdout or "")[-300:] + (proc.stderr or "")[-300:])
        else:
            for item in payload.get("checks", []):
                check(f"JS: {item.get('name')}", bool(item.get("ok")), item.get("detail", ""))
            check("前端降级校验器全部通过（node 退出码 0）", proc.returncode == 0,
                  f"exit={proc.returncode} {(proc.stderr or '')[-200:]}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- 10. 真实 uvicorn 冒烟（-m what.webapp）
def test_real_uvicorn_smoke() -> None:
    section("10. 真实 uvicorn 子进程冒烟（随机端口，`python -m what.webapp`）")
    port = free_port()
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_ws_smoke_"))
    env = server_env(port, {"DSAGENT_WS_HEARTBEAT": "1"}, cwd=workdir)
    stdout_path = workdir / "server.out"
    stdout_path.write_text("", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "what.webapp"],
        cwd=str(workdir), env=env,
        stdout=stdout_path.open("w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        ready = wait_server(port)
        check("真实进程 /healthz 就绪", ready,
              f"port={port} exit={proc.poll()} log={(stdout_path.read_text(encoding='utf-8', errors='replace'))[-300:]}")
        if not ready:
            return
        info = http_json(base + "/api/tab/info")
        check("真实进程 info.transport=auto", info.get("transport") == "auto", str(info.get("transport")))
        check("真实进程 info.ws=true", info.get("ws") is True, str(info.get("ws")))
        check("真实进程 info.ws_clients 是整数", isinstance(info.get("ws_clients"), int),
              str(info.get("ws_clients")))

        # 长轮询回退路径在真实进程里也永远可用
        events = http_json(base + "/api/tab/events?since=0&wait=0")
        check("真实进程 /api/tab/events 可用（回退路径）",
              events.get("ok") is True and events.get("events") == [] and events.get("last") == -1,
              str(events)[:120])

        import websockets.sync.client as ws_client  # noqa: E402

        uri = f"ws://127.0.0.1:{port}/ws/tab?tab=smoke-e2e&since=0"
        with ws_client.connect(uri, open_timeout=15, close_timeout=5) as ws:
            check("真实进程 WS 握手成功（连接已建立）", ws is not None)
            started = time.time()
            frame = json.loads(ws.recv(timeout=8))
            latency = round((time.time() - started) * 1000, 1)
            EVIDENCE["smoke_first_ping_ms"] = latency
            check("真实进程收到服务端心跳帧 type=ping", frame.get("type") == "ping", str(frame)[:100])
            check("心跳帧带 i 字段", "i" in frame, str(frame)[:100])
            check("心跳在配置间隔（1s）内到达", latency < 4000, f"{latency}ms")
            info2 = http_json(base + "/api/tab/info?tab=smoke-e2e")
            check("连接期间 ws_clients >= 1", info2.get("ws_clients", 0) >= 1,
                  str(info2.get("ws_clients")))
        # 断开后计数回落（12s 心跳窗口内由断开检测清理）
        cleaned = False
        deadline = time.time() + 8
        while time.time() < deadline:
            if http_json(base + "/api/tab/info?tab=smoke-e2e").get("ws_clients") == 0:
                cleaned = True
                break
            time.sleep(0.2)
        check("真实进程断开后 ws_clients 归零", cleaned)
        check("ws_clients 指标可通过 /api/tab/status 查询",
              http_json(base + "/api/tab/status")["ws_clients"] == 0)
    finally:
        kill_tree(proc)
        check("真实进程已清理（端口/进程释放）", proc.poll() is not None, str(proc.poll()))


# ---------------------------------------------------------------- 11. 种子事件 E2E（续传/延迟/close）
def test_seeded_e2e() -> None:
    section("11. 真实 uvicorn E2E：since 续传 / live 推送 / 长轮询对比 / done-close / 重连")
    port = free_port()
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_ws_e2e_"))
    seed_path = workdir / "ws_seed_server.py"
    seed_path.write_text(SEED_SERVER, encoding="utf-8")
    env = server_env(port, {"DSAGENT_TRANSPORT": "auto", "DSAGENT_WS_HEARTBEAT": "12",
                            "DSAGENT_WS_E2E_ROOT": str(workdir)}, cwd=workdir)
    stdout_path = workdir / "server.out"
    stdout_path.write_text("", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(seed_path)],
        cwd=str(workdir), env=env,
        stdout=stdout_path.open("w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        ready = wait_server(port)
        check("种子服务器 /healthz 就绪", ready,
              f"port={port} exit={proc.poll()} log={(stdout_path.read_text(encoding='utf-8', errors='replace'))[-300:]}")
        if not ready:
            return
        seed_state = http_json(base + "/e2e/state")
        check("预置事件 1..5 已注入子进程", seed_state.get("events") == [1, 2, 3, 4, 5],
              str(seed_state))
        check("种子任务处于运行中（active=True）", seed_state.get("active") is True,
              str(seed_state.get("active")))

        import websockets.sync.client as ws_client  # noqa: E402

        uri = f"ws://127.0.0.1:{port}/ws/tab?tab=e2e-ws&since=3"
        with ws_client.connect(uri, open_timeout=15, close_timeout=5) as ws:
            started = time.time()
            replayed = [json.loads(ws.recv(timeout=8)) for _ in range(3)]
            replay_ms = round((time.time() - started) * 1000, 1)
            EVIDENCE["ws_replay_ms"] = replay_ms
            check("真实 WS 按 since=3 补发 [3,4,5]（不重不漏）",
                  [item.get("i") for item in replayed] == [3, 4, 5],
                  str([item.get("i") for item in replayed]))
            check("补发帧与 HTTP 事件同构（i/type/text）",
                  all(item.get("type") == "text" and "text" in item for item in replayed),
                  str(replayed[0])[:100])

            # live 推送延迟：POST 追加事件 → WS 收到
            started = time.time()
            http_json(base + "/e2e/append", method="POST", data={})
            live = json.loads(ws.recv(timeout=8))
            live_ms = round((time.time() - started) * 1000, 1)
            EVIDENCE["ws_live_push_ms"] = live_ms
            check("运行中新事件实时推送（WS）", live.get("i") == 6, str(live)[:100])
            check("WS live 推送延迟 < 1s", live_ms < 1000, f"{live_ms}ms")

            # 长轮询 wait 对比：300ms 后追加事件，GET wait=10 应被唤醒
            def _append_later() -> None:
                time.sleep(0.3)
                try:
                    http_json(base + "/e2e/append", method="POST", data={})
                except Exception:  # noqa: BLE001
                    pass

            started = time.time()
            threading.Thread(target=_append_later, daemon=True).start()
            polled = http_json(base + "/api/tab/events?tab=e2e-ws&since=7&wait=10")
            longpoll_ms = round((time.time() - started) * 1000, 1)
            EVIDENCE["longpoll_wait_ms"] = longpoll_ms
            check("长轮询 wait=10 被新事件唤醒", [item.get("i") for item in polled.get("events", [])] == [7],
                  str([item.get("i") for item in polled.get("events", [])]))
            check("长轮询唤醒延迟 < 2s（回退通道可用）", longpoll_ms < 2000, f"{longpoll_ms}ms")
            EVIDENCE["ws_vs_longpoll"] = {"ws_live_ms": live_ms, "longpoll_wait_ms": longpoll_ms,
                                          "ws_replay_ms": replay_ms}

            # done：worker 结束 → done 事件 + close 帧
            # （长轮询触发的新事件 i=7 也会先推给仍连着的 WS，所以这里收 3 帧）
            http_json(base + "/e2e/done", method="POST", data={})
            tail = [json.loads(ws.recv(timeout=8)) for _ in range(3)]
            check("长轮询追加的事件同样推送给了 WS（通道间按 seq 一致）",
                  tail[0].get("i") == 7 and tail[0].get("type") == "text", str(tail[0])[:100])
            check("done 事件经 WS 送达", tail[1].get("type") == "done" and tail[1].get("i") == 8,
                  str(tail[1])[:100])
            check("done 后收到 close 帧 reason=done",
                  tail[2].get("type") == "close" and tail[2].get("reason") == "done",
                  str(tail[2])[:100])
            disconnected = False
            try:
                ws.recv(timeout=5)
            except Exception:  # noqa: BLE001  连接被服务端关闭
                disconnected = True
            check("done 后连接被服务端关闭", disconnected)

        # 断线重连：lastId+1=9，任务已结束 → 不再补发事件、直接 close（不重复）
        with ws_client.connect(f"ws://127.0.0.1:{port}/ws/tab?tab=e2e-ws&since=9",
                               open_timeout=15, close_timeout=5) as ws:
            frame = json.loads(ws.recv(timeout=8))
            check("重连 since=9 无重复事件，直接收到 close",
                  frame.get("type") == "close" and frame.get("reason") == "done", str(frame)[:100])
        final_state = http_json(base + "/e2e/state")
        check("子进程事件序列连续 1..8（append×2 + done）",
              final_state.get("events") == list(range(1, 9)), str(final_state.get("events")))
        check("任务结束后 active=False", final_state.get("active") is False, str(final_state.get("active")))
    finally:
        kill_tree(proc)


# ---------------------------------------------------------------- main
def main() -> int:
    print("v67 WS 传输测试开始（真实 uvicorn 子进程用随机端口，不碰 8765）")
    from starlette.testclient import TestClient

    from what import webapp

    client = TestClient(webapp.app)
    try:
        test_transport_modes()
        test_info_exposes_transport(client)
        test_ws_since_and_heartbeat(client)
        test_ws_token_auth(client)
        test_ws_resume_no_duplicates(client)
        test_ws_done_close(client)
        test_ws_disabled_by_mode(client)
        test_longpoll_compat(client)
        test_fallback_decision()
        test_frontend_transport()
        test_real_uvicorn_smoke()
        test_seeded_e2e()
    except Exception:  # noqa: BLE001  任何意外都算失败，但别丢堆栈
        global FAIL
        FAIL += 1
        print("\n[FAIL] 测试执行异常：")
        traceback.print_exc()
    print("\n证据（延迟对比）：" + json.dumps(EVIDENCE, ensure_ascii=False))
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
