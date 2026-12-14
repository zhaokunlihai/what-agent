"""LLM 调用层：OpenAI 兼容接口 + 流式 + 工具调用累积 + 重试。"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Iterator

import openai
import httpx
from openai import OpenAI

from .config import Config

RETRYABLE = (
    openai.RateLimitError,
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.InternalServerError,
)

# 内网常见坑：Qwen3 把工具调用写在正文 <tool_call> 里，而 vLLM 服务端没开工具调用解析器，
# 于是 tool_calls 恒为空、工具永远不执行。部署时必须加这两个启动参数：
#   vllm serve ... --enable-auto-tool-choice --tool-call-parser hermes
VLLM_TOOL_PARSER_HINT = (
    "内网 vLLM 部署 Qwen3 时请加启动参数 --enable-auto-tool-choice "
    "--tool-call-parser hermes，否则模型写在正文 <tool_call> 里的工具调用不会被服务端解析。"
)

# Qwen 正文工具调用块：<tool_call>{"name": "...", "arguments": {...}}</tool_call>
_QWEN_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)


# 常见错误的简短中文标签（用于重试提示）
_ERROR_LABELS = (
    (openai.APIConnectionError, "连不上模型服务"),
    (openai.APITimeoutError, "模型响应超时"),
    (openai.RateLimitError, "模型服务限流"),
    (openai.InternalServerError, "模型服务内部错误"),
)


def error_label(exc: Exception) -> str:
    for cls, label in _ERROR_LABELS:
        if isinstance(exc, cls):
            return label
    return type(exc).__name__


def _normalize_argument_string(arguments: Any) -> str:
    """把 <tool_call> 里的 arguments 规范成**一定合法**的 JSON 字符串。"""
    if arguments is None:
        return "{}"
    if isinstance(arguments, str):
        text = arguments.strip()
        if not text:
            return "{}"
        try:
            return json.dumps(json.loads(text), ensure_ascii=False)
        except json.JSONDecodeError:
            from .tools import repair_arguments

            repaired = repair_arguments(text)
            return json.dumps(repaired if repaired is not None else {}, ensure_ascii=False)
    try:
        return json.dumps(arguments, ensure_ascii=False)
    except (TypeError, ValueError):
        return "{}"


def parse_qwen_tool_calls(content: str) -> tuple[str, list[dict[str, str]]]:
    """解析正文里的 <tool_call> 块（Qwen3 + vLLM 未开 hermes 解析器时的兜底）。

    返回 (去掉工具块后的正文, 规范化后的 tool_calls)。支持多个块，参数允许 JSON 或伪 JSON。
    """
    if not content or "<tool_call>" not in content:
        return content or "", []
    calls: list[dict[str, str]] = []
    for index, block in enumerate(_QWEN_TOOL_CALL_RE.findall(content)):
        block = block.strip()
        if not block:
            continue
        data: Any
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            from .tools import repair_arguments

            data = repair_arguments(block)
        if not isinstance(data, dict):
            continue
        name = data.get("name") or data.get("tool") or data.get("tool_name") or ""
        arguments = data.get("arguments")
        if arguments is None:
            arguments = data.get("args", data.get("parameters"))
        if not name:
            continue
        calls.append(
            {
                "id": f"call_qwen_{index + 1}",
                "name": str(name),
                "arguments": _normalize_argument_string(arguments),
            }
        )
    cleaned = _QWEN_TOOL_CALL_RE.sub("", content).strip()
    return cleaned, calls


def friendly_llm_error(exc: Exception, cfg: Config) -> str:
    """把模型调用异常翻译成用户能看懂、能行动的中文提示。"""
    name = type(exc).__name__
    if isinstance(exc, LLMStreamError):
        if exc.partial:
            return (
                "模型输出被中断（服务端或网关提前关闭了连接）。\n"
                "  已输出的内容可能不完整；直接输入“继续”可接着写，长文档建议分块写。\n"
                "  排查三处：① 模型服务是否重启/OOM ② 网关超时（nginx 需 proxy_read_timeout 600s、"
                "proxy_buffering off）③ 网络是否抖动。\n"
                f"  （{exc}）"
            )
        return (
            "模型流式连接多次被中断，本次请求已放弃。\n"
            "  排查：模型服务稳定性 / 网关超时 / 网络；也可以降低输出长度后重试。\n"
            f"  （{exc}）"
        )
    if isinstance(exc, STREAM_INTERRUPTS) and not isinstance(
        exc, (openai.APIConnectionError, openai.APITimeoutError)
    ):
        return (
            "和模型服务的连接被中断。\n"
            "  检查：模型服务是否在运行、网关超时设置、网络是否稳定；稍后重试即可。\n"
            f"  （{name}）"
        )
    if isinstance(exc, openai.APITimeoutError):
        return (
            f"模型响应超时：{cfg.base_url}\n"
            "    可能模型服务过载或网络慢；稍后重试，或换个更小的任务。\n"
            f"    （{name}）"
        )
    if isinstance(exc, openai.APIConnectionError):
        return (
            f"连不上模型服务：{cfg.base_url}\n"
            "    检查三件事：① 模型服务是否已启动  "
            "② 地址/端口是否正确  ③ 防火墙是否放行\n"
            f"    （{name}）"
        )
    if isinstance(exc, openai.AuthenticationError):
        return (
            "模型鉴权失败（401）：token key 不对或没有权限。\n"
            "    内网 vLLM/Ollama 的 key 一般填 EMPTY；过网关就填网关发的 key。\n"
            "    重新配置：start-cli.cmd model\n"
            f"    （{name}）"
        )
    if isinstance(exc, openai.NotFoundError):
        return (
            f"接口或模型名不对（404）：{cfg.base_url} 上找不到模型 {cfg.model!r}。\n"
            "    运行 start-cli.cmd model 重新选一个模型。\n"
            f"    （{name}）"
        )
    if isinstance(exc, openai.RateLimitError):
        return f"模型服务限流（429）：请求太频繁，等一会儿再试。（{name}）"
    if isinstance(exc, openai.InternalServerError):
        return f"模型服务内部错误（5xx）：需要看模型服务端的日志。（{name}）"
    if isinstance(exc, openai.BadRequestError):
        text = str(exc)
        if "insufficient tool messages" in text or "must be followed by tool messages" in text:
            return (
                "会话历史里有未完成的工具调用（上次会话中断/异常导致），"
                "服务端拒绝了这个请求。\n"
                "    程序已尝试自动补齐/清理历史并重试；如果仍报错：\n"
                "    ① 输入 /compact 压缩上下文；② 或新开会话，把任务重发一遍。\n"
                f"    （{name}）"
            )
        return (
            f"请求被模型服务拒绝（400）：{exc}\n"
            "    如果提到 Invalid control character / tool_calls / arguments："
            "模型输出的工具参数不合法（可能模板或解析器不匹配），程序已尝试自动清洗历史；"
            "再试一次通常可用。\n"
            f"    {VLLM_TOOL_PARSER_HINT}\n"
            "    其他常见原因：模型名不对、max_tokens 超出限制、服务端不支持工具调用。\n"
            f"    （{name}）"
        )
    return f"{name}: {exc}"


class LLMStreamError(Exception):
    """流式请求中断（服务端/网关提前关闭连接）。

    partial=True 表示已经向用户输出过部分内容（重试会重复输出，所以交给上层续写）。
    """

    def __init__(self, message: str, partial: bool = False) -> None:
        super().__init__(message)
        self.partial = partial


# 流式过程中连接被掐断的典型异常（httpx 层 / openai 包装层）
STREAM_INTERRUPTS = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.ReadTimeout,
    httpx.StreamError,
    httpx.ConnectError,
    openai.APIConnectionError,
)


def _is_intranet_host(host: str) -> bool:
    """v68.5：判断是否内网/localhost 地址（这些地址不应走系统代理）。

    背景（E2E 实测发现）：Windows 系统代理开着但代理进程没运行时，httpx 默认
    ``trust_env=True`` 会把 127.0.0.1 / 内网模型请求也交给代理 → 直接连不上。
    内网模型/本地假服务应绕过系统代理；公网 API 仍沿用系统代理。
    """
    import ipaddress

    name = (host or "").strip().lower().strip("[]")
    if not name:
        return False
    if name in ("localhost", "::1", "0.0.0.0"):
        return True
    if name.startswith("127.") or name.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(name)
        return bool(ip.is_private or ip.is_loopback or ip.is_link_local)
    except ValueError:
        # 单段主机名（如 vllm-server）视为内网；带点的域名按公网处理
        return "." not in name


class LLM:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        try:
            from urllib.parse import urlparse

            host = urlparse(cfg.base_url or "").hostname or ""
        except Exception:  # noqa: BLE001
            host = ""
        # 内网地址绕过系统代理（见 _is_intranet_host 注释）；公网地址沿用系统代理
        self.trust_env = not _is_intranet_host(host)
        try:
            http_client = httpx.Client(timeout=300.0, trust_env=self.trust_env)
        except Exception:  # noqa: BLE001
            http_client = None
        self.client = OpenAI(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            timeout=300.0,
            max_retries=0,  # 重试自己控制，方便打印状态
            **({"http_client": http_client} if http_client is not None else {}),
        )
        self._use_stream_options = True
        extra = dict(cfg.extra_body or {})
        template = extra.get("chat_template_kwargs") or {}
        self._thinking_sent = bool(
            cfg.enable_thinking is not None
            or extra
            or (isinstance(template, dict) and "enable_thinking" in template)
        )
        self.last_usage: dict[str, int] = {}
        # v68 模型降级（nengyong-bot modelCatalog/fallbackFrom 思路）：
        # 内网模型名配错/下线时，按 DSAGENT_MODEL_FALLBACK 逗号列表依次降级，避免整轮直接失败。
        self._fallback_models = [
            item.strip()
            for item in (os.getenv("DSAGENT_MODEL_FALLBACK") or "").split(",")
            if item.strip()
        ]
        self.fallback_from = ""

    def _switch_fallback_model(self) -> str:
        """切到下一个备用模型；没有可用备用时返回空串。"""
        current = str(getattr(self.cfg, "model", "") or "")
        while self._fallback_models:
            candidate = self._fallback_models.pop(0)
            if candidate and candidate != current:
                self.fallback_from = current
                try:
                    setattr(self.cfg, "model", candidate)
                except Exception:  # noqa: BLE001
                    return ""
                return candidate
        return ""

    @staticmethod
    def _looks_like_model_error(text: str) -> bool:
        lowered = (text or "").lower()
        return any(
            key in lowered
            for key in (
                "model_not_found",
                "model not found",
                "does not exist",
                "unknown model",
                "invalid model",
                "no such model",
                "未找到模型",
                "模型不存在",
            )
        )

    # ------------------------------------------------------------------
    def _request_extra(self) -> dict[str, Any]:
        """思考模式/自定义请求体：适配内网 Qwen（vLLM/SGLang）等服务端。"""
        if not self._thinking_sent:
            return {}
        params: dict[str, Any] = {}
        for key, value in (self.cfg.extra_body or {}).items():
            params[key] = value
        if self.cfg.enable_thinking is not None:
            template = dict(params.get("chat_template_kwargs") or {})
            template.setdefault("enable_thinking", bool(self.cfg.enable_thinking))
            params["chat_template_kwargs"] = template
        return params

    # ------------------------------------------------------------------
    def stream(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        max_tokens: int | None = None,
    ) -> Iterator[dict]:
        """产出事件：

        {"type": "thinking", "text": ...}   思维链增量（是否显示由 UI 决定）
        {"type": "text",     "text": ...}   正文增量
        {"type": "retry",    "message": ...}
        {"type": "final", "content": str, "tool_calls": [...], "finish_reason": str}

        max_tokens=None 时用 cfg.max_tokens（老调用 stream(messages, tools) 完全兼容）；
        传了则只对这一轮请求生效（普通问答首步可用更小的输出预算）。
        """
        attempt = 0
        emitted = False
        while True:
            try:
                for event in self._stream_once(messages, tools, max_tokens=max_tokens):
                    emitted = True
                    yield event
                return
            except openai.BadRequestError as e:
                text = str(e).lower()
                # 某些兼容接口不认 stream_options，降级重试一次
                if self._use_stream_options and "stream_options" in text:
                    self._use_stream_options = False
                    yield {"type": "retry", "message": "接口不支持 stream_options，已降级重试"}
                    continue
                # 某些服务端不认思考开关/额外请求体参数：去掉再试一次
                if self._thinking_sent and any(
                    key in text
                    for key in (
                        "chat_template_kwargs",
                        "enable_thinking",
                        "extra_body",
                        "unknown field",
                        "unrecognized",
                        "extra inputs",
                        "not permitted",
                    )
                ):
                    self._thinking_sent = False
                    yield {
                        "type": "retry",
                        "message": "接口不支持思考开关/额外参数，已去掉该参数重试",
                    }
                    continue
                if self._fallback_models and self._looks_like_model_error(text):
                    new_model = self._switch_fallback_model()
                    if new_model:
                        yield {
                            "type": "retry",
                            "message": f"模型 {self.fallback_from} 不可用，已自动降级到 "
                            f"{new_model} 重试",
                        }
                        continue
                raise
            except openai.NotFoundError as e:
                # v68：模型被下线/名字配错（404）→ 有备用模型就降级重试
                if self._fallback_models:
                    new_model = self._switch_fallback_model()
                    if new_model:
                        yield {
                            "type": "retry",
                            "message": f"模型 {self.fallback_from} 不存在（HTTP 404），已自动降级到 "
                            f"{new_model} 重试",
                        }
                        continue
                raise
            except RETRYABLE as e:
                attempt += 1
                if attempt > 3:
                    raise
                delay = min(30, 2 ** attempt)
                yield {"type": "retry", "message": f"{error_label(e)}，{delay}s 后重试（{attempt}/3）"}
                time.sleep(delay)
            except STREAM_INTERRUPTS as e:
                # 流式连接被服务端/网关提前关闭（RemoteProtocolError 等）
                if emitted:
                    raise LLMStreamError(
                        f"模型输出被中断：{type(e).__name__}: {e}", partial=True
                    ) from e
                attempt += 1
                if attempt > 3:
                    raise LLMStreamError(
                        f"模型流式连接连续中断：{type(e).__name__}: {e}", partial=False
                    ) from e
                delay = min(20, 2 ** attempt)
                yield {
                    "type": "retry",
                    "message": f"流式连接被中断，{delay}s 后重试（{attempt}/3）",
                }
                time.sleep(delay)

    # ------------------------------------------------------------------
    def complete(
        self,
        messages: list[dict],
        max_tokens: int = 4096,
        temperature: float = 0.2,
    ) -> str:
        """非流式调用（不带工具），用于摘要等内部任务。"""
        attempt = 0
        while True:
            try:
                request: dict[str, Any] = {
                    "model": self.cfg.model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "stream": False,
                }
                extra = self._request_extra()
                if extra:
                    request["extra_body"] = extra
                response = self.client.chat.completions.create(**request)
                message = response.choices[0].message
                content = message.content or ""
                if not content:
                    # 某些推理模型会把 token 全花在思考上，兜底取思考内容
                    content = getattr(message, "reasoning_content", None) or ""
                return content
            except RETRYABLE as e:
                attempt += 1
                if attempt > 2:
                    raise
                time.sleep(min(10, 2 ** attempt))
            except openai.BadRequestError:
                raise

    # ------------------------------------------------------------------
    def _stream_once(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        max_tokens: int | None = None,
    ) -> Iterator[dict]:
        kwargs: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens if max_tokens is None else int(max_tokens),
            "stream": True,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if self._use_stream_options:
            kwargs["stream_options"] = {"include_usage": True}
        extra = self._request_extra()
        if extra:
            kwargs["extra_body"] = extra

        stream = self.client.chat.completions.create(**kwargs)

        content_parts: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        finish_reason = ""
        usage: Any = None

        for chunk in stream:
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            choices = getattr(chunk, "choices", None)
            if not choices:
                continue
            choice = choices[0]
            delta = choice.delta

            reasoning = getattr(delta, "reasoning_content", None)
            if reasoning is None and getattr(delta, "model_extra", None):
                reasoning = delta.model_extra.get("reasoning_content")
            if reasoning:
                yield {"type": "thinking", "text": reasoning}

            if delta.content:
                content_parts.append(delta.content)
                yield {"type": "text", "text": delta.content}

            for tc in (delta.tool_calls or []):
                idx = tc.index if tc.index is not None else 0
                slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                fn = tc.function
                if fn is not None:
                    if fn.name:
                        slot["name"] += fn.name
                    if fn.arguments:
                        slot["arguments"] += fn.arguments

            if choice.finish_reason:
                finish_reason = choice.finish_reason

        if usage is not None:
            self.last_usage = {
                "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
                "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
                "total_tokens": getattr(usage, "total_tokens", 0) or 0,
            }

        tool_calls = [calls[i] for i in sorted(calls) if calls[i]["name"]]
        content = "".join(content_parts)
        if not tool_calls and "<tool_call>" in content:
            # Qwen3 把工具调用写进正文（服务端没开 --tool-call-parser hermes）→ 本地兜底解析
            cleaned, parsed = parse_qwen_tool_calls(content)
            if parsed:
                tool_calls = parsed
                content = cleaned
                yield {
                    "type": "retry",
                    "message": "检测到正文里的 <tool_call>，已本地解析为工具调用。" + VLLM_TOOL_PARSER_HINT,
                }
        yield {
            "type": "final",
            "content": content,
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }
