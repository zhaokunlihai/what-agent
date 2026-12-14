"""模型配置：探测 OpenAI 兼容服务、切换模型、写回 .env。

典型用途（内网 Qwen）：
    python -m what.modelconfig
    然后按提示输入 URL 和 token key，会自动拉模型列表并测试连通。

也支持非交互：
    python -m what.modelconfig --url http://10.0.0.20:8000/v1 --key EMPTY --model Qwen3-27B
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from .config import PROJECT_ROOT, is_intranet_url

ENV_PATH = PROJECT_ROOT / ".env"
KEYS = {
    "base_url": "DEEPSEEK_BASE_URL",
    "api_key": "DEEPSEEK_API_KEY",
    "model": "DEEPSEEK_MODEL",
    "offline": "DSAGENT_OFFLINE",
}


# ---------------------------------------------------------------- 小工具
def mask_key(key: str) -> str:
    if not key:
        return "（空）"
    if len(key) <= 8:
        return key[:2] + "***"
    return key[:5] + "..." + key[-4:]


def read_env_file(path: Path = ENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def update_env_file(updates: dict[str, str], path: Path = ENV_PATH) -> Path:
    """更新 .env：已存在的键就地替换，不存在的追加；保留注释和其他键。"""
    path = Path(path)
    existing_lines: list[str] = []
    if path.is_file():
        existing_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    remaining = dict(updates)
    out: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        replaced = False
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                out.append(f"{key}={remaining.pop(key)}")
                replaced = True
        if not replaced:
            out.append(line)
    for key, value in remaining.items():
        out.append(f"{key}={value}")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out).rstrip("\n") + "\n", encoding="utf-8")
    return path


def normalize_base_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        raise ValueError("URL 不能为空")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    # 用户经常只填到 host:port，自动补 /v1
    if not url.endswith("/v1") and not url.endswith("/compatible-mode/v1"):
        url = url + "/v1"
    return url


# ---------------------------------------------------------------- 探测
def _request_json(url: str, api_key: str, timeout: float = 15.0,
                  payload: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload else None
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(200_000).decode("utf-8", "replace")
        return json.loads(body)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read(500).decode("utf-8", "replace")
        except Exception:
            pass
        if e.code in (401, 403):
            raise RuntimeError(
                f"鉴权失败（HTTP {e.code}）：token key 不对或没有权限。{detail[:120]}"
            ) from e
        raise RuntimeError(f"HTTP {e.code} {e.reason}：{detail[:200]}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(
            f"连不上 {url}：{e.reason}。请检查地址/端口/防火墙，以及模型服务是否已启动。"
        ) from e
    except json.JSONDecodeError as e:
        raise RuntimeError(f"接口返回的不是 JSON（地址可能不是 OpenAI 兼容接口）：{e}") from e


def list_models(base_url: str, api_key: str, timeout: float = 15.0) -> list[str]:
    """GET {base_url}/models，返回模型 id 列表。"""
    url = normalize_base_url(base_url).rstrip("/") + "/models"
    data = _request_json(url, api_key, timeout=timeout)
    models = []
    for item in data.get("data") or []:
        if isinstance(item, dict) and item.get("id"):
            models.append(str(item["id"]))
    return models


def test_chat(base_url: str, api_key: str, model: str, timeout: float = 90.0) -> dict:
    """发一次最小对话，验证模型真的能响应。"""
    url = normalize_base_url(base_url).rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "回复两个字：就绪"}],
        "max_tokens": 256,
        "temperature": 0,
    }
    data = _request_json(url, api_key, timeout=timeout, payload=payload)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"接口返回异常（没有 choices）：{str(data)[:200]}")
    message = choices[0].get("message") or {}
    content = (message.get("content") or "").strip()
    reasoning = (message.get("reasoning_content") or "").strip()
    return {
        "reply": content or reasoning[:80] or "（空回复）",
        "model": data.get("model") or model,
        "usage": data.get("usage") or {},
    }


def test_tools(base_url: str, api_key: str, model: str, timeout: float = 90.0) -> bool:
    """验证模型是否支持 function calling（agent 能不能调工具的关键）。"""
    url = normalize_base_url(base_url).rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "用 get_time 工具查一下当前时间"}],
        "max_tokens": 512,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_time",
                    "description": "查询当前时间",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
        "tool_choice": "auto",
    }
    data = _request_json(url, api_key, timeout=timeout, payload=payload)
    for choice in data.get("choices") or []:
        message = choice.get("message") or {}
        if message.get("tool_calls"):
            return True
    return False


# ---------------------------------------------------------------- 应用配置
def apply_model_config(
    base_url: str,
    api_key: str,
    model: str,
    persist: bool = True,
    env_path: Path = ENV_PATH,
) -> dict:
    """把模型配置写进当前进程环境变量（可选写 .env）。返回摘要。"""
    base_url = normalize_base_url(base_url)
    intranet = is_intranet_url(base_url)
    updates = {
        KEYS["base_url"]: base_url,
        KEYS["api_key"]: api_key or "EMPTY",
        KEYS["model"]: model,
        KEYS["offline"]: "1" if intranet else "0",
    }
    for key, value in updates.items():
        os.environ[key] = value
    if persist:
        update_env_file(updates, path=env_path)
    return {
        "base_url": base_url,
        "model": model,
        "api_key": api_key or "EMPTY",
        "key_masked": mask_key(api_key or "EMPTY"),
        "intranet": intranet,
        "persisted": bool(persist),
        "env_path": str(env_path),
    }


# ---------------------------------------------------------------- 交互式向导
def _ask(prompt: str, default: str = "", secret: bool = False) -> str:
    hint = f"（默认 {default}）" if default else ""
    import getpass

    while True:
        if secret:
            value = getpass.getpass(f"{prompt}{hint}: ")
        else:
            value = input(f"{prompt}{hint}: ")
        value = value.strip() or default
        if value:
            return value
        print("  不能为空，请重新输入。")


def interactive_wizard(args: argparse.Namespace) -> int:
    from .config import load_config

    print("=" * 62)
    print("dsagent 换模型向导（OpenAI 兼容接口，支持内网 Qwen / vLLM / Ollama）")
    print("=" * 62)

    env = read_env_file()
    default_url = args.url or env.get(KEYS["base_url"], "http://127.0.0.1:8000/v1")
    default_key = args.key or env.get(KEYS["api_key"], "EMPTY")
    default_model = args.model or env.get(KEYS["model"], "")

    print("\n[1/4] 模型服务地址（OpenAI 兼容，例如 http://10.0.0.20:8000/v1）")
    url = args.url or _ask("  URL", default_url)
    url = normalize_base_url(url)
    print(f"  → 使用 {url}")

    print("\n[2/4] token key（内网 vLLM/Ollama 通常填 EMPTY 或任意值）")
    key = args.key or _ask("  Key", default_key, secret=not args.key)
    print(f"  → 使用 {mask_key(key)}")

    print("\n[3/4] 连接测试：获取模型列表…")
    try:
        models = list_models(url, key)
    except RuntimeError as e:
        print(f"  ✗ {e}")
        print("\n请确认：① 模型服务已启动 ② 地址端口正确 ③ 防火墙放行 ④ key 正确")
        return 1
    if not models:
        print("  ⚠ 服务可达，但没有返回任何模型（部分内网网关会隐藏 /models）")
    else:
        print("  ✓ 可用模型：")
        for i, name in enumerate(models, 1):
            print(f"     {i}. {name}")

    print("\n[4/4] 选择模型")
    if args.model:
        model = args.model
    elif models:
        default_choice = default_model if default_model in models else models[0]
        raw = _ask("  模型名（可直接输入名字或序号）", default_choice)
        if raw.isdigit() and 1 <= int(raw) <= len(models):
            model = models[int(raw) - 1]
        else:
            model = raw
    else:
        model = _ask("  模型名", default_model or "Qwen3-27B")
    print(f"  → 使用 {model}")

    print("\n测试一次真实对话…")
    try:
        result = test_chat(url, key, model)
        print(f"  ✓ 对话正常，模型返回：{result['reply'][:60]!r}")
    except RuntimeError as e:
        print(f"  ✗ 对话失败：{e}")
        return 1

    print("\n测试 function calling（agent 调工具的关键能力）…")
    try:
        if test_tools(url, key, model):
            print("  ✓ 支持工具调用，agent 可以正常使用所有工具")
        else:
            print("  ⚠ 这次没触发工具调用。若模型本身支持，请检查服务端是否开启工具解析：")
            print("     vLLM 启动参数需要：--enable-auto-tool-choice --tool-call-parser hermes")
    except RuntimeError as e:
        print(f"  ⚠ 工具调用测试失败：{e}")

    summary = apply_model_config(url, key, model, persist=not args.no_write)
    print("\n" + "=" * 62)
    print("配置已生效" + ("，并写入 .env（下次启动仍生效）" if summary["persisted"] else "（仅本次生效，未写 .env）"))
    print(f"  地址：{summary['base_url']}")
    print(f"  模型：{summary['model']}")
    print(f"  Key ：{summary['key_masked']}")
    print(f"  内网：{'是（已自动开启离线模式）' if summary['intranet'] else '否'}")
    if summary["persisted"]:
        print(f"  文件：{summary['env_path']}")
    print("=" * 62)
    print("下一步：start-cli.cmd 或 run-web.cmd 启动；也可以在交互里用 /model 临时切换。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="what.modelconfig",
        description="配置/切换 OpenAI 兼容模型（内网 Qwen、vLLM、Ollama 等）",
    )
    parser.add_argument("--url", help="模型服务地址，如 http://10.0.0.20:8000/v1")
    parser.add_argument("--key", help="token key（内网通常 EMPTY）")
    parser.add_argument("--model", help="模型名；不填则从服务端列表里选")
    parser.add_argument("--no-write", action="store_true", help="不写入 .env，仅本次生效")
    parser.add_argument("--check", action="store_true", help="只做连通性检查，不修改配置")
    args = parser.parse_args(argv)

    if args.check:
        from .config import load_config

        try:
            cfg = load_config()
        except SystemExit as e:
            print(f"✗ 配置加载失败：{e}")
            return 1
        print(f"当前配置：{cfg.model} @ {cfg.base_url}（key {mask_key(cfg.api_key)}）")
        try:
            models = list_models(cfg.base_url, cfg.api_key)
            print(f"✓ 可达，模型：{', '.join(models) or '（服务未返回列表）'}")
            return 0
        except RuntimeError as e:
            print(f"✗ {e}")
            return 1

    if not args.url or (not args.key and args.url):
        # 缺参数就进交互向导
        return interactive_wizard(args)
    return interactive_wizard(args)


if __name__ == "__main__":
    raise SystemExit(main())
