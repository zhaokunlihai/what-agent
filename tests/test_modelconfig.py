"""换模型 / 模型配置测试。

用本地假 HTTP 服务器模拟 OpenAI 兼容接口，不联网、不花钱。
用法：python tests/test_modelconfig.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import is_intranet_url  # noqa: E402
from what.modelconfig import (  # noqa: E402
    apply_model_config,
    list_models,
    mask_key,
    normalize_base_url,
    read_env_file,
    test_chat,
    test_tools,
    update_env_file,
)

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


class FakeHandler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.rstrip("/").endswith("/v1/models"):
            if self.headers.get("Authorization") != "Bearer good-key":
                self._send(401, {"error": {"message": "bad key"}})
                return
            self._send(200, {"data": [{"id": "qwen3-27b"}, {"id": "qwen3-32b"}]})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            payload = {}
        if payload.get("tools"):
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c1", "type": "function",
                     "function": {"name": "get_time", "arguments": "{}"}}
                ],
            }
        else:
            message = {"role": "assistant", "content": "就绪"}
        self._send(200, {
            "model": payload.get("model"),
            "choices": [{"message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        })

    def log_message(self, *args) -> None:  # 安静
        pass


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}/v1"
    print(f"假模型服务: {base}")

    print("\n== 1. 工具函数 ==")
    check("mask_key 短", mask_key("abc") == "ab***", mask_key("abc"))
    check("mask_key 长", mask_key("sk-1234567890abcdef").startswith("sk-12") and "..." in mask_key("sk-1234567890abcdef"))
    check("空 key", mask_key("") == "（空）")

    check("补 http 和 /v1", normalize_base_url("10.0.0.5:8000") == "http://10.0.0.5:8000/v1",
          normalize_base_url("10.0.0.5:8000"))
    check("已带 /v1 不变", normalize_base_url("http://x:8000/v1/") == "http://x:8000/v1")
    check("保留 https", normalize_base_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1")

    print("\n== 2. 内网判断 ==")
    for url in ("http://127.0.0.1:8000/v1", "http://localhost:11434/v1",
                "http://10.0.0.20:8000/v1", "http://192.168.1.5/v1", "http://gpu01:8000/v1"):
        check(f"内网 {url}", is_intranet_url(url))
    for url in ("https://api.deepseek.com/v1", "http://8.8.8.8/v1", "http://example.com/v1"):
        check(f"公网 {url}", not is_intranet_url(url))

    print("\n== 3. 拉模型列表 ==")
    models = list_models(base, "good-key")
    check("拿到模型列表", models == ["qwen3-27b", "qwen3-32b"], str(models))
    try:
        list_models(base, "bad-key")
        check("错误 key 报错", False)
    except RuntimeError as e:
        check("错误 key 报错", "鉴权失败" in str(e), str(e)[:60])
    try:
        list_models("http://127.0.0.1:9/v1", "k", timeout=2)
        check("连不上时报错", False)
    except RuntimeError as e:
        check("连不上时报错", "连不上" in str(e), str(e)[:60])

    print("\n== 4. 测试对话 / 工具调用 ==")
    result = test_chat(base, "good-key", "qwen3-27b")
    check("对话回复正常", result["reply"] == "就绪", result["reply"])
    check("工具调用被识别", test_tools(base, "good-key", "qwen3-27b") is True)

    print("\n== 5. .env 更新 ==")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_model_"))
    env_file = tmp / ".env"
    env_file.write_text(
        "# 顶部注释\nDEEPSEEK_API_KEY=old-key\n\n# 中间注释\nDSAGENT_MAX_STEPS=25\nOTHER=keep\n",
        encoding="utf-8",
    )
    update_env_file(
        {"DEEPSEEK_API_KEY": "new-key", "DEEPSEEK_BASE_URL": "http://10.0.0.20:8000/v1",
         "DEEPSEEK_MODEL": "Qwen3-27B"},
        path=env_file,
    )
    text = env_file.read_text(encoding="utf-8")
    values = read_env_file(env_file)
    check("注释保留", "# 顶部注释" in text and "# 中间注释" in text)
    check("其他键保留", values.get("OTHER") == "keep" and values.get("DSAGENT_MAX_STEPS") == "25")
    check("已有键被替换", values.get("DEEPSEEK_API_KEY") == "new-key", str(values.get("DEEPSEEK_API_KEY")))
    check("新键被追加", values.get("DEEPSEEK_MODEL") == "Qwen3-27B")
    check("没有重复键", text.count("DEEPSEEK_API_KEY=") == 1)

    print("\n== 6. 应用配置（含离线模式判定） ==")
    saved = {k: os.environ.get(k) for k in ("DEEPSEEK_BASE_URL", "DEEPSEEK_API_KEY",
                                            "DEEPSEEK_MODEL", "DSAGENT_OFFLINE")}
    try:
        summary = apply_model_config(base, "good-key", "qwen3-27b", persist=True, env_path=env_file)
        check("返回摘要完整", summary["model"] == "qwen3-27b" and summary["intranet"] is True)
        check("key 不以明文返回", "good-key" not in json.dumps(
            {k: v for k, v in summary.items() if k != "api_key"}, ensure_ascii=False))
        check("环境变量已更新", os.environ.get("DEEPSEEK_MODEL") == "qwen3-27b")
        check("内网自动开离线", os.environ.get("DSAGENT_OFFLINE") == "1")
        check(".env 已写入", read_env_file(env_file).get("DEEPSEEK_BASE_URL") == base)

        summary2 = apply_model_config("https://api.deepseek.com/v1", "sk-x", "deepseek-flash",
                                      persist=False, env_path=env_file)
        check("公网地址不开离线", summary2["intranet"] is False)
        check("不写盘时文件不变", read_env_file(env_file).get("DEEPSEEK_BASE_URL") == base)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    server.shutdown()
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
