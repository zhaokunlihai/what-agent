"""v68 弱模型防打转（anti spin）：参数归一化判重 + 步内去重 + 无信息增量检测 + 每轮预算。

针对内网小模型的两个真实毛病：
1. **换写法绕过熔断**：v67 的签名是"工具 + 原始参数"，`./a.txt`、`a.txt`、`"a.txt"`、`A.TXT`
   在 Windows 上是同一个文件，却被当成不同调用 → 模型反复读同一个文件/跑同一条命令；
2. **无信息增量硬耗**：模型不断换工具/换参数，但拿到的还是同样的内容，直到步数上限。

本模块借鉴参考项目思路（来源：GitHub `zhukunpenglinyutong` 的 nengyong-bot / desktop-cc-gui /
dsh-ccgui），逐条对应关系：

| 参考实现（已核对源码） | 本模块对应 |
|---|---|
| nengyong-bot `shared/limits.ts`：`chatSteps=30`、`taskTimeoutMinutes=15` | 单轮工具预算 + 单轮超时（``DSAGENT_MAX_TOOL_CALLS`` / ``DSAGENT_TURN_TIMEOUT_MINUTES``） |
| nengyong-bot `harness/turn.ts`：`silenceSeconds` 超时 → 抛可读错误；`finishReason=tool-calls` 用尽步数 → `outOfSteps` 可读收口 | 无进展连击 → 先强制提醒再收口；步数用尽给可读说明 |
| nengyong-bot `harness/agent.ts`：`turnNote` 放每轮变量、固定规则在前（命中前缀缓存） | prompt.py 的硬规则与"每轮变量放末尾"约定 |
| desktop-cc-gui：统一事件信封 `{runId,seq,kind,data,ts}` + 状态规范化 | 签名归一化 + loop 里统一的 `guard` 事件（含 kind/reason/sig/count/streak/ts） |
| dsh-ccgui：能力边界写明"禁止什么/允许哪些下一步" | 拦截消息统一给"禁止项 + 允许的下一步（备选工具/做法）" |

提供：
- ``call_signature``：归一化签名（路径/大小写/引号/空白/数字与布尔字符串/列表顺序）；
- ``SpinGuard``：一轮内的调用计数、工作区变更计数、结果去重与无进展连击、调用预算、单轮超时。

环境变量（都可关闭）：
- ``DSAGENT_SAME_CALL_LIMIT``（默认 3，0=关）：同一归一化调用在工作区没变化时最多执行几次；
- ``DSAGENT_NO_SAME_CALL_BREAKER=1``：关闭上面的硬拦截；
- ``DSAGENT_NO_INSTEP_DUP=1``：关闭"同一步内重复调用只执行第一次"；
- ``DSAGENT_NO_PROGRESS_STEPS``（默认 4，0=关）：连续几步没有新信息后强制提醒；
- ``DSAGENT_NO_PROGRESS_ABORT_AFTER``（默认 2）：提醒后继续无进展几步就中止本轮；
- ``DSAGENT_NO_PROGRESS_BREAKER=1``：关闭无进展检测；
- ``DSAGENT_MAX_TOOL_CALLS``（默认 120，0=关）：单轮工具调用总预算；
- ``DSAGENT_NO_TOOL_BUDGET=1``：关闭预算；
- ``DSAGENT_TURN_TIMEOUT_MINUTES``（默认 15，0=关）：单轮最长运行时间（对齐 nengyong-bot 的 taskTimeoutMinutes）；
- ``DSAGENT_NO_TURN_TIMEOUT=1``：关闭单轮超时。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any

# 参数里哪些 key 按"路径"归一化（跨 Windows 写法差异）
_PATH_KEYS = frozenset({
    "path", "paths", "file", "files", "dir", "directory", "cwd", "workdir",
    "source", "target", "src", "dst", "from", "to", "root", "base",
    "save_to", "output_path", "input_path", "output_dir", "workdir",
})

# 会真正改变工作区的工具：成功后同一调用的计数清零（允许"改完再看"）
_MUTATING_TOOLS = frozenset({
    "write_file", "append_file", "edit_file", "merge_files", "fill_template", "pdf_merge",
})

# 结果里跟"内容"无关的易变片段：做无进展指纹前先抹掉
_VOLATILE_TS = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{1,2}:\d{2}:\d{2}(?:\.\d+)?")
_VOLATILE_DURATION = re.compile(
    r"(?:耗时|用时|elapsed|took)[^\n]{0,24}?\d+(?:\.\d+)?\s*(?:ms|s|秒|毫秒)", re.IGNORECASE
)


def _env_off(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


def same_call_limit() -> int:
    """同一归一化调用（工作区无变化）的单轮执行上限；0=关闭。"""
    from .limits import load_limits  # 延迟导入，避免模块循环依赖

    return load_limits().effective_same_call_limit()


def in_step_dedupe_enabled() -> bool:
    """同一步内重复调用只执行第一次。"""
    return not _env_off("DSAGENT_NO_INSTEP_DUP")


def no_progress_steps() -> int:
    """连续几步没有新信息后触发强制提醒；0=关闭。"""
    from .limits import load_limits

    return load_limits().effective_no_progress_steps()


def no_progress_abort_after() -> int:
    """提醒后继续无进展几步后中止本轮（默认 2）。"""
    from .limits import load_limits

    return load_limits().no_progress_abort_after


def tool_budget() -> int:
    """单轮工具调用总预算（含被拦截的尝试）；0=关闭。"""
    from .limits import load_limits

    return load_limits().effective_max_tool_calls()


def turn_timeout_minutes() -> float:
    """单轮最长运行分钟数（对齐 nengyong-bot 的 taskTimeoutMinutes）；0=关闭。"""
    from .limits import load_limits

    return load_limits().effective_turn_timeout_minutes()


def _strip_wrapping_quotes(text: str) -> str:
    text = str(text).strip()
    if len(text) >= 2 and text[0] in ("'", '"') and text[-1] == text[0]:
        return text[1:-1].strip()
    return text


def normalize_path(value: Any, workspace: Any = None) -> str:
    """把路径归一化：引号、分隔符、./、相对路径、Windows 大小写差异全部统一。"""
    text = _strip_wrapping_quotes(str(value))
    if not text:
        return ""
    raw = text.replace("\\", "/")
    try:
        if re.match(r"^[A-Za-z]:/", raw) or raw.startswith("//"):
            normalized = os.path.normpath(raw)
        else:
            base = str(workspace) if workspace else ""
            normalized = os.path.normpath(os.path.join(base, raw)) if base else os.path.normpath(raw)
    except (OSError, ValueError):
        return raw.lower()
    return normalized.replace("\\", "/").lower()


def _coerce_scalar(value: Any) -> Any:
    """字符串形式的数字/布尔归一（模型有时把 5 写成 "5"、true 写成 "true"）。"""
    if not isinstance(value, str):
        return value
    text = _strip_wrapping_quotes(value)
    if not text:
        return ""
    low = text.lower()
    if low in ("true", "false"):
        return low == "true"
    if re.fullmatch(r"-?\d+", text):
        try:
            return int(text)
        except ValueError:
            return text
    if re.fullmatch(r"-?\d+\.\d+", text):
        try:
            return float(text)
        except ValueError:
            return text
    return text


def normalize_arguments(data: Any, workspace: Any = None) -> Any:
    """递归归一化工具参数（dict/list/scalar），用于生成稳定签名。"""
    if isinstance(data, dict):
        normalized: dict[str, Any] = {}
        for key in sorted(data.keys()):
            normalized[str(key)] = normalize_arguments(data[key], workspace)
        return normalized
    if isinstance(data, list):
        items = [normalize_arguments(item, workspace) for item in data]
        if items and all(isinstance(item, str) for item in items):
            try:
                return sorted(items)
            except TypeError:
                return items
        return items
    if isinstance(data, str):
        # command 类参数：空白差异不改变命令语义
        return re.sub(r"[ \t]+", " ", data.strip())
    return _coerce_scalar(data)


def _normalize_for_paths(data: Any, workspace: Any) -> Any:
    """只对路径类参数做路径归一化；其他参数保持类型语义。"""
    if isinstance(data, dict):
        result: dict[str, Any] = {}
        for key, value in data.items():
            name = str(key)
            if name in _PATH_KEYS:
                if isinstance(value, list):
                    result[name] = sorted(
                        normalize_path(item, workspace) for item in value
                    )
                elif isinstance(value, str):
                    result[name] = normalize_path(value, workspace)
                else:
                    result[name] = value
            elif name == "command" and isinstance(value, str):
                # 同一条 shell 命令的空格/制表符差异不算不同命令
                result[name] = re.sub(r"[ \t]+", " ", _strip_wrapping_quotes(value))
            else:
                result[name] = _coerce_scalar(value) if not isinstance(value, (dict, list)) \
                    else _normalize_for_paths(value, workspace)
        return result
    if isinstance(data, list):
        return [_normalize_for_paths(item, workspace) for item in data]
    return _coerce_scalar(data)


def call_signature(tool_name: str, raw_args: Any, workspace: Any = None) -> str:
    """归一化调用签名：工具名 + 归一化后的参数 JSON。

    归一化规则：
    - 路径类参数：去引号、统一 `/`、`./`/`../`、相对路径按 workspace 解析、Windows 大小写；
    - 字符串：去首尾空白，数字/布尔字符串转成对应类型；
    - 列表参数：路径列表按排序（read_many 的 paths 顺序无关）；
    - 其它 dict/list 递归处理。
    """
    try:
        if isinstance(raw_args, str):
            data = json.loads(raw_args) if raw_args.strip() else {}
        else:
            data = raw_args
        if isinstance(data, dict):
            normalized = _normalize_for_paths(data, workspace)
            return str(tool_name) + ":" + json.dumps(
                normalized, ensure_ascii=False, sort_keys=True, default=str
            )
    except (ValueError, TypeError):
        pass
    return str(tool_name) + ":" + re.sub(r"\s+", " ", str(raw_args)).strip()


def normalize_result_text(text: Any) -> str:
    """结果文本去掉易变噪声（时间戳/耗时），压空白，供无进展指纹使用。"""
    value = str(text).replace("\r\n", "\n").replace("\r", "\n")
    value = _VOLATILE_TS.sub("<ts>", value)
    value = _VOLATILE_DURATION.sub("<duration>", value)
    value = re.sub(r"[ \t]+", " ", value)
    return "\n".join(line.rstrip() for line in value.splitlines()).strip()


def result_digest(text: Any, limit: int = 8000) -> str:
    normalized = normalize_result_text(text)[:limit]
    return hashlib.sha1(normalized.encode("utf-8", "replace")).hexdigest()


def _excerpt(text: Any, limit: int = 240) -> str:
    one = " ".join(normalize_result_text(text).split())
    return one if len(one) <= limit else one[:limit] + "…"


class SpinGuard:
    """一轮对话内的"防打转"状态机。

    职责：
    - 同一归一化调用（工作区无变化）执行次数达到上限 → 拦截；
    - 同一步内重复调用 → 只执行第一次（由 loop 侧跳过，本类只提供判定）；
    - 工具结果去重，检测"连续多步没有新信息"；
    - 单轮工具调用总预算。
    """

    def __init__(
        self,
        workspace: Any = None,
        *,
        same_limit: int | None = None,
        progress_steps: int | None = None,
        abort_after: int | None = None,
        budget: int | None = None,
        timeout_minutes: float | None = None,
    ) -> None:
        self.workspace = str(workspace) if workspace else ""
        self.same_limit = same_call_limit() if same_limit is None else max(0, int(same_limit))
        self.progress_steps = (
            no_progress_steps() if progress_steps is None else max(0, int(progress_steps))
        )
        self.abort_after = (
            no_progress_abort_after() if abort_after is None else max(1, int(abort_after))
        )
        self.budget = tool_budget() if budget is None else max(0, int(budget))
        self.timeout_minutes = (
            turn_timeout_minutes() if timeout_minutes is None else max(0.0, float(timeout_minutes))
        )
        self._started_at = time.monotonic()
        self._counts: dict[str, dict[str, Any]] = {}
        self._mut_seq = 0
        self._seen_results: set[str] = set()
        self._no_progress = 0
        self._nudged = False
        self._total_attempts = 0
        self._excerpts: list[str] = []
        self.blocks = 0

    # ---------------------------------------------------------------- 签名
    def signature(self, tool_name: str, raw_args: Any) -> str:
        return call_signature(tool_name, raw_args, self.workspace)

    # ---------------------------------------------------------------- 同一调用
    def check_same_call(self, tool_name: str, raw_args: Any) -> dict[str, Any] | None:
        """同一归一化调用在当前工作区状态下已执行够次数 → 返回拦截信息。"""
        if not self.same_limit:
            return None
        info = self._counts.get(self.signature(tool_name, raw_args))
        if not info:
            return None
        if info["mut_seq"] != self._mut_seq:
            # 工作区变过：旧计数作废（允许"改完再看"）
            info["count"] = 0
            info["mut_seq"] = self._mut_seq
            return None
        if info["count"] >= self.same_limit:
            return {
                "sig": info["sig"],
                "count": info["count"],
                "excerpt": info["excerpt"],
            }
        return None

    def note_blocked(self, signature: str) -> int:
        """记录一次拦截，返回该调用被拦截的累计次数。"""
        self.blocks += 1
        info = self._counts.get(signature)
        if info is None:
            self._counts[signature] = {
                "sig": signature, "count": 0, "excerpt": "", "blocks": 1, "mut_seq": self._mut_seq,
            }
            return 1
        info["blocks"] = int(info.get("blocks", 0)) + 1
        return int(info["blocks"])

    def note_reused(self, tool_name: str, raw_args: Any) -> None:
        """复用了上次结果（没有真正执行）：仍然算一次相同调用。"""
        sig = self.signature(tool_name, raw_args)
        info = self._counts.get(sig)
        if info is None:
            self._counts[sig] = {
                "sig": sig, "count": 1, "excerpt": "", "blocks": 0, "mut_seq": self._mut_seq,
            }
        else:
            info["count"] = int(info.get("count", 0)) + 1
            info["mut_seq"] = self._mut_seq

    # ---------------------------------------------------------------- 执行
    def note_attempts(self, count: int) -> None:
        """记录本步模型发起的工具调用数（含被拦截/复用的）。"""
        if count > 0:
            self._total_attempts += int(count)

    def note_executed(self, tool_name: str, raw_args: Any, ok: bool, result: Any) -> dict[str, Any]:
        """登记一次真实执行：更新同调用计数、结果指纹与无进展连击。"""
        sig = self.signature(tool_name, raw_args)
        digest = result_digest(result)
        info = self._counts.get(sig)
        if info is None:
            info = {"sig": sig, "count": 0, "excerpt": "", "blocks": 0, "mut_seq": self._mut_seq}
            self._counts[sig] = info
        if info["mut_seq"] != self._mut_seq and info["count"]:
            info["count"] = 0
        info["mut_seq"] = self._mut_seq
        if ok:
            info["count"] = int(info.get("count", 0)) + 1
            info["excerpt"] = _excerpt(result)
        new_info = digest not in self._seen_results
        if new_info:
            self._seen_results.add(digest)
            self._no_progress = 0
            self._nudged = False
            if ok:
                excerpt = _excerpt(result)
                if excerpt and excerpt not in self._excerpts:
                    self._excerpts.append(excerpt)
                    del self._excerpts[:-4]
        else:
            self._no_progress += 1
        if ok and tool_name in _MUTATING_TOOLS:
            self._mut_seq += 1
        return {"new_info": new_info, "streak": self._no_progress, "digest": digest}

    # ---------------------------------------------------------------- 预算 / 无进展
    def budget_exceeded(self) -> bool:
        return bool(self.budget) and self._total_attempts >= self.budget

    def check_timeout(self) -> dict[str, Any] | None:
        """单轮超时检查（对齐 nengyong-bot 的 taskTimeoutMinutes）。"""
        if not self.timeout_minutes:
            return None
        elapsed = time.monotonic() - self._started_at
        limit = self.timeout_minutes * 60.0
        if elapsed >= limit:
            return {
                "kind": "abort",
                "reason": "turn_timeout",
                "elapsed_seconds": round(elapsed, 1),
                "limit_seconds": round(limit, 1),
                "excerpts": list(self._excerpts[-2:]),
            }
        return None

    @property
    def elapsed_seconds(self) -> float:
        return time.monotonic() - self._started_at

    def after_step(self) -> dict[str, Any] | None:
        """每步执行结束后检查无进展连击：返回 nudge（提醒）或 abort（收口）。"""
        if not self.progress_steps:
            return None
        if self._no_progress >= self.progress_steps + self.abort_after:
            return {
                "kind": "abort",
                "streak": self._no_progress,
                "excerpts": list(self._excerpts[-2:]),
            }
        if self._no_progress >= self.progress_steps and not self._nudged:
            self._nudged = True
            return {"kind": "nudge", "streak": self._no_progress}
        return None

    # ---------------------------------------------------------------- 只读属性
    @property
    def no_progress_streak(self) -> int:
        return self._no_progress

    @property
    def total_attempts(self) -> int:
        return self._total_attempts

    @property
    def known_excerpts(self) -> list[str]:
        return list(self._excerpts)
