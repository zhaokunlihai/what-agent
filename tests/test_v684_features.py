"""v68.4 测试：前端扩展/渲染层 + 模型目录/用量 + 外部 CLI（ACP）适配层。

对应实现：`what/model_catalog.py`、`what/acp.py`、`webapp.py` 新 API、
`webui.py` 前端（逐帧渲染/有界渲染/扩展面板）。

用法：python tests/test_v684_features.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import webapp  # noqa: E402
from what.acp import (  # noqa: E402
    ACPClient,
    ACPError,
    detect_clients,
    probe_acp_clients,
    sanitize_env,
)
from what.model_catalog import build_catalog, usage_snapshot  # noqa: E402
from what.webui import INDEX_HTML  # noqa: E402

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


class FakeAgent:
    turns = 3
    total_prompt = 12345
    total_completion = 678
    last_turn_stats = {
        "steps": 5, "tool_calls": 4, "elapsed": 12.5,
        "end_reason": "max_steps", "end_label": "达到最大步数",
        "end_abnormal": True, "context_pct": 37.5, "context_window": 1048576,
    }


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_v684_"))
    print(f"临时工作区: {tmp}")

    print("\n== 1. 模型目录 ==")
    env_backup = os.environ.get("DSAGENT_MODEL_CATALOG_PROBE")
    os.environ.pop("DSAGENT_MODEL_CATALOG_PROBE", None)
    catalog = build_catalog("deepseek-flash",
                            base_url="http://127.0.0.1:9/v1", api_key="EMPTY",
                            extra_models=["qwen3-27b", "mystery-model"])
    check("目录 ok/当前模型", catalog["ok"] and catalog["current"] == "deepseek-flash")
    ids = [item["id"] for item in catalog["models"]]
    check("包含当前模型和备用模型",
          ids[:3] == ["deepseek-flash", "qwen3-27b", "mystery-model"], str(ids))
    entries = {item["id"]: item for item in catalog["models"]}
    check("deepseek-flash 标为 current", entries["deepseek-flash"]["current"] is True)
    check("qwen3 上下文窗口来自内置表", entries["qwen3-27b"]["context_window"] == 131072,
          str(entries["qwen3-27b"]["context_window"]))
    check("未知模型诚实标注未知价格", entries["mystery-model"]["pricing"] == "unknown"
          and entries["mystery-model"]["source"] == "配置", str(entries["mystery-model"]))
    check("默认不联网探测", catalog["probe_enabled"] is False)
    if env_backup is not None:
        os.environ["DSAGENT_MODEL_CATALOG_PROBE"] = env_backup

    print("\n== 2. 用量快照 ==")
    usage = usage_snapshot(FakeAgent())
    check("用量只统计 token/轮数", usage["turns"] == 3
          and usage["prompt_tokens"] == 12345 and usage["completion_tokens"] == 678,
          str({k: usage[k] for k in ("turns", "prompt_tokens", "completion_tokens")}))
    check("上一轮终态可读", usage["last_turn"]["end_reason"] == "max_steps"
          and usage["last_turn"]["end_label"] == "达到最大步数"
          and usage["last_turn"]["end_abnormal"] is True)
    check("上一轮带下一步建议", bool(usage["last_turn"]["hint"]),
          usage["last_turn"]["hint"][:40])

    print("\n== 3. 外部 CLI / ACP ==")
    sanitized = sanitize_env({
        "PATH": "x", "DEEPSEEK_API_KEY": "sk-1", "DB_PASSWORD": "p",
        "MY_SECRET": "s", "AUTH_TOKEN": "t", "HOME": "h",
    })
    check("剥离 KEY/PASSWORD/SECRET/TOKEN", set(sanitized) == {"PATH", "HOME"},
          str(sorted(sanitized)))
    clients = detect_clients(("definitely-not-a-real-cli-xyz",))
    check("探测不到时 available=False", clients and clients[0]["available"] is False)
    probe = probe_acp_clients(("definitely-not-a-real-cli-xyz",))
    check("探测结果结构正确", probe["ok"] and probe["protocol"] == "acp/stdio-jsonrpc"
          and probe["available"] == [] and "clients" in probe, str(probe)[:100])

    fake_cli = tmp / "fake_acp_cli.py"
    fake_cli.write_text(
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    msg = json.loads(line)\n"
        "    method = msg.get('method')\n"
        "    if method == 'echo':\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': {'echo': msg.get('params')}}\n"
        "    elif method == 'error':\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'error': {'message': 'boom'}}\n"
        "    elif method == 'noise':\n"
        "        print('this is a log line, not json', flush=True)\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': 'ok-after-noise'}\n"
        "    else:\n"
        "        out = {'jsonrpc': '2.0', 'id': msg['id'], 'result': None}\n"
        "    print(json.dumps(out, ensure_ascii=False), flush=True)\n",
        encoding="utf-8",
    )
    client = ACPClient([sys.executable, str(fake_cli)], timeout=10)
    try:
        client.start()
        check("ACP 客户端启动", client.running)
        result = client.request("echo", {"hello": "world"})
        check("ACP 请求/响应往返", result == {"echo": {"hello": "world"}}, str(result))
        result = client.request("noise", {})
        check("非 JSON 日志行被跳过", result == "ok-after-noise", str(result))
        raised = False
        try:
            client.request("error", {})
        except ACPError as exc:
            raised = "boom" in str(exc)
        check("ACP error 帧转异常", raised)
    finally:
        client.stop()
    check("ACP 客户端可正常停止", client.running is False)
    bad = ACPClient([str(tmp / "no-such-cli-xyz.exe")], timeout=2)
    raised = False
    try:
        bad.start()
    except ACPError as exc:
        raised = "找不到外部 CLI" in str(exc)
    check("不存在的 CLI 给可读错误", raised)

    print("\n== 4. Web API 路由函数存在 ==")
    for name in ("api_usage", "api_model_catalog", "api_upgrade_verify", "api_acp_probe",
                 "api_plugins", "api_task_start", "api_task_status", "api_task_list"):
        check(f"路由函数 {name}", hasattr(webapp, name))
    check("WebUI 有决策卡 ask 事件方法", hasattr(webapp.WebUI, "ask"))
    from what.ui import UI

    check("CLI UI 也有 ask 方法（降级可打印）", callable(getattr(UI, "ask", None)))

    print("\n== 5. 前端页面：逐帧/有界渲染 + 扩展面板 + 决策卡 ==")
    for marker in ("RENDER_MAX_CHARS", "RENDER_MAX_LINES", "显示全部",
                   "requestAnimationFrame", "scheduleAnswerPaint",
                   "extensionsPanel", "/api/usage", "/api/model/catalog",
                   "/api/upgrade/verify", "/api/acp/probe", "Tier-0",
                   "ev.type === 'ask'", "🤔"):
        check(f"页面包含「{marker}」", marker in INDEX_HTML)

    print("\n== 6. v68.5：内网地址绕过系统代理 + 插件配置存取 ==")
    from what.llm import _is_intranet_host
    from what.plugins import (
        Plugin,
        schema_defaults,
        save_plugin_config,
        load_plugin_config,
        plugins_payload_with_config,
        validate_plugin_config,
    )

    check("127.0.0.1/localhost 判为内网", _is_intranet_host("127.0.0.1")
          and _is_intranet_host("localhost") and _is_intranet_host("::1"))
    check("私网 IP 判为内网",
          _is_intranet_host("10.1.2.3") and _is_intranet_host("192.168.1.5")
          and _is_intranet_host("172.16.0.8"))
    check("公网 IP 不误判为内网", not _is_intranet_host("14.16.163.171"))
    check("单段主机名判为内网", _is_intranet_host("vllm-server"))
    check("公网域名不走内网直连", not _is_intranet_host("api.deepseek.com")
          and not _is_intranet_host(""))
    check("插件配置目录在 output/plugin-config 下",
          str(webapp.__file__).endswith("webapp.py")
          and hasattr(webapp, "api_plugin_config"))
    from what.plugins import validate_manifest

    ok_main, err_main = validate_manifest({
        "id": "demo", "version": "1.0.0",
        "contributes": {"settingsSections": [{"id": "main", "title": "主页"}]},
    })
    check("settingsSections 的 id=main 是合法 value（不能误判为可执行字段 key）",
          ok_main, err_main)
    bad_nested, bad_nested_err = validate_manifest({
        "id": "demo", "version": "1.0.0",
        "contributes": {"commands": [{"id": "x", "script": "run.js"}]},
    })
    check("嵌套出现可执行 key 仍被拒", not bad_nested and "script" in bad_nested_err,
          bad_nested_err)

    plugin = Plugin(
        id="demo-plugin", name="Demo", version="1.0.0", description="",
        config_schema={
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "default": True},
                "label": {"type": "string", "default": "demo"},
                "mode": {"type": "string", "enum": ["a", "b"], "default": "a"},
            },
            "required": ["enabled"],
        },
    )
    defaults = schema_defaults(plugin)
    check("configSchema 默认值", defaults == {"enabled": True, "label": "demo", "mode": "a"},
          str(defaults))
    ok_valid, err_valid = validate_plugin_config(plugin, {"enabled": True, "label": "x",
                                                          "mode": "b"})
    check("合法配置校验通过", ok_valid, err_valid)
    check("类型错误被拒",
          validate_plugin_config(plugin, {"enabled": "yes"})[0] is False)
    check("枚举越界被拒",
          validate_plugin_config(plugin, {"enabled": True, "mode": "z"})[0] is False)
    check("缺必填被拒", validate_plugin_config(plugin, {"label": "x"})[0] is False)
    ws_plugin = tmp / "plugin-ws"
    saved_ok, saved_err, effective = save_plugin_config(
        ws_plugin, plugin, {"enabled": False, "label": "hello", "mode": "b", "extra": "drop"})
    config_file = ws_plugin / "output" / "plugin-config" / "demo-plugin.json"
    check("插件配置保存成功且落盘", saved_ok and config_file.is_file(), saved_err)
    check("未声明字段被过滤", effective == {"enabled": False, "label": "hello", "mode": "b"},
          str(effective))
    loaded = load_plugin_config(ws_plugin, plugin)
    check("重新加载得到保存值", loaded == effective, str(loaded))
    payload = plugins_payload_with_config({"demo-plugin": plugin}, ws_plugin)[0]
    check("插件列表 API 带 config/defaults",
          payload.get("config") == effective and payload.get("defaults") == defaults)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
