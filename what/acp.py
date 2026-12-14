"""v68 外部 Agent CLI / ACP 适配层骨架（借鉴 dsh-ccgui：把外部 CLI 注册成"模型提供方"）。

参考项目用 ACP（Agent Client Protocol）把 Claude Code / Codex 等 CLI 接进 DSH，核心原则：
- **不改主 agent loop**：外部 CLI 只是另一种"模型回合"；
- 启动 CLI 前**剥离敏感环境变量**（KEY/PASSWORD/SECRET/TOKEN），不碰登录态；
- 协议用 stdio JSON-RPC（每行一个 JSON 对象），便于内网/离线下自建 CLI。
- 能力边界写清楚：外部 CLI 的工具调用/审批/沙箱由 CLI 自己负责，主程序只管转发与展示。

本模块提供最小可用客户端与探测函数，供后续 `/api/acp/*` 与设置页使用。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from typing import Any

ACP_PROTOCOL_VERSION = "1"
SENSITIVE_ENV_MARKERS = ("KEY", "PASSWORD", "SECRET", "TOKEN", "CREDENTIAL")
DEFAULT_CLIENT_COMMANDS = ("claude", "codex", "kimi", "grok", "opencode", "qwen")


class ACPError(RuntimeError):
    """ACP 客户端可预期错误。"""


def sanitize_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """剥掉敏感环境变量（只保留安全变量），对齐参考项目"不碰登录态"的做法。"""
    source = dict(os.environ if env is None else env)
    cleaned: dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        if any(marker in upper for marker in SENSITIVE_ENV_MARKERS):
            continue
        cleaned[key] = value
    return cleaned


def detect_clients(commands: tuple[str, ...] = DEFAULT_CLIENT_COMMANDS) -> list[dict[str, Any]]:
    """探测本机装了哪些外部 Agent CLI（不启动它们）。"""
    found: list[dict[str, Any]] = []
    for name in commands:
        path = shutil.which(name)
        found.append({"name": name, "command": name, "path": path or "", "available": bool(path)})
    return found


class ACPClient:
    """最小 ACP 客户端：stdio + 行式 JSON-RPC。

    用法::

        client = ACPClient(["my-agent", "--acp"])
        client.start()
        result = client.request("initialize", {"protocolVersion": "1"})
        ...
        client.stop()
    """

    def __init__(self, command: list[str], cwd: str | None = None, timeout: float = 20.0) -> None:
        if not command:
            raise ACPError("command 不能为空")
        self.command = [str(item) for item in command]
        self.cwd = cwd
        self.timeout = float(timeout)
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 0
        self.last_error = ""

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        if self.running:
            return
        try:
            self._proc = subprocess.Popen(
                self.command,
                cwd=self.cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=sanitize_env(),
                bufsize=1,
            )
        except FileNotFoundError as exc:
            raise ACPError(f"找不到外部 CLI：{self.command[0]}（{exc}）") from exc
        except OSError as exc:
            raise ACPError(f"启动外部 CLI 失败：{exc}") from exc

    def _ensure(self) -> subprocess.Popen:
        if not self.running:
            self.start()
        assert self._proc is not None
        return self._proc

    def send(self, payload: dict[str, Any]) -> None:
        proc = self._ensure()
        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise ACPError(f"写入 ACP 请求失败：{exc}") from exc

    def read_message(self, timeout: float | None = None) -> dict[str, Any]:
        proc = self._ensure()
        assert proc.stdout is not None
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    stderr = ""
                    if proc.stderr is not None:
                        try:
                            stderr = proc.stderr.read()[-500:]
                        except Exception:  # noqa: BLE001
                            stderr = ""
                    raise ACPError(
                        f"外部 CLI 已退出（code={proc.returncode}）：{stderr.strip()[:300]}"
                    )
                time.sleep(0.02)
                continue
            text = line.strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                # 非 JSON 输出（日志）忽略，继续读协议帧
                continue
            if isinstance(message, dict):
                return message
        raise ACPError("等待 ACP 响应超时")

    def request(self, method: str, params: dict[str, Any] | None = None,
                timeout: float | None = None) -> Any:
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            self.send({
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params or {},
            })
            deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
            while time.monotonic() < deadline:
                message = self.read_message(timeout=max(0.1, deadline - time.monotonic()))
                if message.get("id") != request_id:
                    continue
                if "error" in message:
                    error = message.get("error") or {}
                    raise ACPError(str(error.get("message") or error))
                self.last_error = ""
                return message.get("result")
            raise ACPError("ACP 请求超时")

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self) -> "ACPClient":
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


def probe_acp_clients(commands: tuple[str, ...] = DEFAULT_CLIENT_COMMANDS) -> dict[str, Any]:
    """给 API/设置页用：本机可用的外部 CLI + 会话协议说明。"""
    clients = detect_clients(commands)
    return {
        "ok": True,
        "protocol": "acp/stdio-jsonrpc",
        "protocolVersion": ACP_PROTOCOL_VERSION,
        "clients": clients,
        "available": [item["name"] for item in clients if item["available"]],
        "note": "外部 CLI 的登录态/沙箱/审批由 CLI 自己负责；dsagent 只转发消息并展示结果。",
    }
