"""配置加载：CLI 参数 > 环境变量 > .env 文件。"""

from __future__ import annotations

import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-flash"

# 离线模式下允许的模型地址：本机 / 私有网段 / 单标签主机名 / 内网域名后缀
_INTRANET_SUFFIXES = (".local", ".internal", ".lan", ".intranet", ".localdomain", ".corp")


def is_intranet_url(url: str) -> bool:
    """判断 URL 是否指向本机/内网（用于离线模式和换模型提示）。"""
    host = (urlparse(url).hostname or "").strip().lower()
    if not host:
        return False
    if host in ("localhost", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return ip.is_loopback or ip.is_private
    # 单标签主机名（如 gpu01）或内网域名后缀
    return "." not in host or host.endswith(_INTRANET_SUFFIXES)


def check_offline_endpoint(base_url: str) -> None:
    """离线模式：模型地址必须是本机或内网地址，防止误连公网。"""
    host = (urlparse(base_url).hostname or "").strip().lower()
    if not host:
        raise SystemExit(f"离线模式：模型地址不合法：{base_url}")
    if is_intranet_url(base_url):
        return
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        raise SystemExit(
            f"离线模式：模型地址 {base_url} 是公网 IP，已被拒绝。\n"
            "内网部署请指向本地模型服务（vLLM: http://127.0.0.1:8000/v1，"
            "Ollama: http://127.0.0.1:11434/v1），或去掉 DSAGENT_OFFLINE=1。"
        )
    raise SystemExit(
        f"离线模式：模型地址 {base_url} 看起来是公网域名，已被拒绝。\n"
        "内网部署请指向本地模型服务，例如：\n"
        "  http://127.0.0.1:8000/v1   （vLLM）\n"
        "  http://127.0.0.1:11434/v1  （Ollama）\n"
        "  http://gpu01:8000/v1       （单标签内网主机名）\n"
        "如果确实需要连公网模型，请去掉 DSAGENT_OFFLINE=1。"
    )


def load_dotenv_file(path: Path) -> None:
    """极简 .env 解析器（避免为了一个功能多装一个依赖）。

    兼容 Windows 记事本保存的 UTF-8 BOM 文件（否则第一个键名会带隐藏字符）。
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.lstrip("\ufeff").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lstrip("\ufeff")
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class Config:
    api_key: str = ""
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    offline: bool = False
    max_tokens: int = 8192
    max_steps: int = 60
    auto_continue: int = 3
    auto_advance: int = 3
    multi_question_hint: bool = True
    show_stats: bool = False
    temperature: float = 0.3
    workspace: Path = field(default_factory=Path.cwd)
    auto_approve: bool = False
    allow_outside: bool = False
    show_thinking: bool = False
    # None=不干预（服务端默认）；True/False=主动开启/关闭思考模式
    enable_thinking: bool | None = None
    # 高级：额外请求体（JSON），用于适配不同 OpenAI 兼容服务器
    extra_body: dict[str, Any] = field(default_factory=dict)
    max_tool_output: int = 20000
    max_subagent_depth: int = 2
    read_chunk_lines: int = 300
    read_large_lines: int = 500
    compact_enabled: bool = True
    compact_at: int = 150_000
    context_window: int = 0
    compact_keep: int = 12
    parallel_reads: bool = True
    # 审计日志（本地 JSONL，默认开启；DSAGENT_NO_AUDIT=1 关闭）
    audit_enabled: bool = True
    audit_path: str = ""
    # Web 单条消息图片数 / 附件上传大小上限（可由环境变量改）
    max_images: int = 4
    max_upload_mb: int = 100

    def __post_init__(self) -> None:
        # 程序化构造 Config 时也做窗口自适应（显式 compact_at 不会被覆盖）
        if self.context_window and self.compact_at == 150_000:
            self.compact_at = max(2000, int(self.context_window * 0.55))


def _env_int(name: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    """读取整数环境变量；值写错时用默认值，不让一个笔误把启动搞崩。"""
    raw = (os.getenv(name) or "").strip()
    if raw:
        try:
            value = int(float(raw)) if raw.replace(".", "", 1).replace("-", "", 1).isdigit() else int(raw)
        except (TypeError, ValueError):
            value = default
    else:
        value = default
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def _env_float(name: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
    raw = (os.getenv(name) or "").strip()
    try:
        value = float(raw) if raw else default
    except (TypeError, ValueError):
        value = default
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def default_thinking_for_model(model: str) -> bool | None:
    """未显式配置 DSAGENT_ENABLE_THINKING 时，按模型名给默认思考开关。

    - Qwen3 系列 → False（v67 提速：内网 Qwen3 开 thinking 会明显拖慢首 token 且多耗 token）；
    - 其他模型 → None（不干预，交给服务端默认，保持原有行为）。
    显式配置（环境变量 / CLI 参数）永远优先，不会被这个默认值覆盖。
    """
    name = (model or "").strip().lower()
    if not name:
        return None
    if re.search(r"qwen[\s._\-]?3(?!\d)", name):
        return False
    return None


def load_config(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    max_tokens: int | None = None,
    max_steps: int | None = None,
    auto_continue: int | None = None,
    auto_advance: int | None = None,
    multi_question_hint: bool = True,
    show_stats: bool = False,
    workspace: str | None = None,
    auto_approve: bool = False,
    allow_outside: bool = False,
    show_thinking: bool = False,
    thinking: bool | None = None,
    extra_body: dict[str, Any] | None = None,
    compact_at: int | None = None,
    context_window: int | None = None,
    compact_enabled: bool = True,
    parallel_reads: bool = True,
    offline: bool = False,
) -> Config:
    load_dotenv_file(PROJECT_ROOT / ".env")

    key = api_key or os.getenv("DEEPSEEK_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    if not key:
        raise SystemExit(
            "没有找到模型配置（API Key）。\n"
            "  最快方式：运行 start-cli.cmd model，按提示填 URL + token key\n"
            "            （内网 vLLM / Ollama 的 key 直接填 EMPTY）\n"
            "  或者：把 .env.intranet.example 复制成 .env，改地址和 key\n"
            "  或者：设置环境变量 DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL"
        )

    resolved_model = model or os.getenv("DEEPSEEK_MODEL") or DEFAULT_MODEL

    thinking_raw = (os.getenv("DSAGENT_ENABLE_THINKING") or "").strip().lower()
    env_thinking: bool | None = None
    if thinking_raw in ("0", "false", "off", "no", "disabled"):
        env_thinking = False
    elif thinking_raw in ("1", "true", "on", "yes", "enabled"):
        env_thinking = True
    # 优先级：显式参数 > 环境变量 > 按模型默认（Qwen3 默认关，其他不干预）
    explicit_thinking = thinking if thinking is not None else env_thinking
    enable_thinking = (
        explicit_thinking
        if explicit_thinking is not None
        else default_thinking_for_model(resolved_model)
    )

    parsed_extra: dict[str, Any] = {}
    raw_extra = (os.getenv("DSAGENT_EXTRA_BODY") or "").strip()
    if raw_extra:
        try:
            candidate = json.loads(raw_extra)
            if isinstance(candidate, dict):
                parsed_extra = candidate
        except json.JSONDecodeError:
            parsed_extra = {}
    merged_extra = dict(parsed_extra)
    if extra_body:
        merged_extra.update(extra_body)

    # 上下文窗口自适应：知道模型窗口就按 55% 设压缩阈值，避免小窗口模型先撞墙
    window = (
        context_window
        if context_window is not None
        else _env_int("DSAGENT_CONTEXT_WINDOW", 0, 0)
    )
    explicit_compact = (
        compact_at if compact_at is not None else _env_int("DSAGENT_COMPACT_AT", 0, 0)
    )
    if explicit_compact:
        resolved_compact_at = explicit_compact
    elif window:
        resolved_compact_at = max(2000, int(window * 0.55))
    else:
        resolved_compact_at = 150_000

    cfg = Config(
        api_key=key,
        base_url=(base_url or os.getenv("DEEPSEEK_BASE_URL") or DEFAULT_BASE_URL).rstrip("/"),
        model=resolved_model,
        offline=bool(offline)
        or os.getenv("DSAGENT_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on"),
        max_tokens=max_tokens or _env_int("DSAGENT_MAX_TOKENS", 8192, 256),
        max_steps=max_steps or _env_int("DSAGENT_MAX_STEPS", 60, 1, 500),
        auto_continue=max(0, min(
            auto_continue if auto_continue is not None
            else _env_int("DSAGENT_AUTO_CONTINUE", 3),
            10,
        )),
        auto_advance=max(0, min(
            auto_advance if auto_advance is not None
            else _env_int("DSAGENT_AUTO_ADVANCE", 3),
            5,
        )),
        show_stats=show_stats
        or os.getenv("DSAGENT_SHOW_STATS", "").strip().lower() in ("1", "true", "yes", "on"),
        multi_question_hint=multi_question_hint
        and os.getenv("DSAGENT_NO_MULTI_HINT", "").strip().lower() not in ("1", "true", "yes", "on"),
        temperature=_env_float("DSAGENT_TEMPERATURE", 0.3, 0.0, 2.0),
        workspace=Path(workspace).expanduser().resolve() if workspace else Path.cwd().resolve(),
        auto_approve=auto_approve,
        allow_outside=allow_outside,
        show_thinking=show_thinking,
        enable_thinking=enable_thinking,
        extra_body=merged_extra,
        max_tool_output=_env_int("DSAGENT_MAX_TOOL_OUTPUT", 20000, 1000),
        max_subagent_depth=_env_int("DSAGENT_MAX_SUBAGENT_DEPTH", 2, 0, 2),
        read_chunk_lines=_env_int("DSAGENT_READ_CHUNK_LINES", 300, 20, 800),
        read_large_lines=_env_int("DSAGENT_READ_LARGE_LINES", 500, 100, 5000),
        compact_enabled=compact_enabled and os.getenv("DSAGENT_NO_COMPACT", "").lower() not in ("1", "true", "yes"),
        compact_at=resolved_compact_at,
        context_window=window,
        compact_keep=_env_int("DSAGENT_COMPACT_KEEP", 12, 2, 40),
        parallel_reads=parallel_reads and os.getenv("DSAGENT_NO_PARALLEL", "").lower() not in ("1", "true", "yes"),
        audit_enabled=os.getenv("DSAGENT_NO_AUDIT", "").strip().lower() not in ("1", "true", "yes", "on"),
        audit_path=(os.getenv("DSAGENT_AUDIT_PATH") or "").strip(),
        max_images=_env_int("DSAGENT_MAX_IMAGES", 4, 1, 16),
        max_upload_mb=_env_int("DSAGENT_MAX_UPLOAD_MB", 100, 1, 500),
    )
    if not cfg.workspace.is_dir():
        raise SystemExit(f"工作目录不存在: {cfg.workspace}")
    if cfg.offline:
        check_offline_endpoint(cfg.base_url)
    return cfg
