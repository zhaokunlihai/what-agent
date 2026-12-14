"""v68 集中限额配置（借鉴 nengyong-bot 的 `shared/limits.ts`）。

背景：v67 的阈值散落在 loop.py / anti_spin.py / config.py，各自读环境变量、各自 clamp，
调参要靠 grep；参考项目把"一个 Bot 的工作限额"集中成一个 schema + 默认值对象，
设置页/调试模式改一处、全链路生效。

这里先收拢"单轮 agent 循环"相关的限额（其余模块的 env 保持原位，后续再迁）：
- 步数/自动接力/自动推进；
- 重复失败、重复成功、目录遍历、同一调用、无进展检测；
- 单轮工具预算与单轮超时。

读取方式：``load_limits()`` 每次按当前环境变量构造（便于测试/热调），
所有值都有安全 clamp；``0`` 表示关闭对应防护。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, asdict
from typing import Any


def _env_off(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(low, min(value, high))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = (os.getenv(name) or "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        value = default
    if value <= 0:
        return 0.0
    return max(low, min(value, high))


@dataclass(frozen=True)
class Limits:
    """单轮 agent 循环的全部限额（不可变快照）。"""

    max_steps: int
    auto_continue: int
    auto_advance: int
    # 防打转
    tool_fail_limit: int
    dup_call_limit: int
    traversal_limit: int
    same_call_limit: int
    no_progress_steps: int
    no_progress_abort_after: int
    max_tool_calls: int
    turn_timeout_minutes: float

    @classmethod
    def from_env(cls) -> "Limits":
        return cls(
            max_steps=_env_int("DSAGENT_MAX_STEPS", 60, 1, 200),
            auto_continue=_env_int("DSAGENT_AUTO_CONTINUE", 3, 0, 10),
            auto_advance=_env_int("DSAGENT_AUTO_ADVANCE", 3, 0, 10),
            tool_fail_limit=_env_int("DSAGENT_TOOL_FAIL_LIMIT", 2, 1, 5),
            dup_call_limit=_env_int("DSAGENT_DUP_CALL_LIMIT", 2, 1, 5),
            traversal_limit=_env_int("DSAGENT_MAX_TRAVERSAL_CALLS", 15, 0, 200),
            same_call_limit=_env_int("DSAGENT_SAME_CALL_LIMIT", 3, 0, 10),
            no_progress_steps=_env_int("DSAGENT_NO_PROGRESS_STEPS", 4, 0, 20),
            no_progress_abort_after=_env_int("DSAGENT_NO_PROGRESS_ABORT_AFTER", 2, 1, 10),
            max_tool_calls=_env_int("DSAGENT_MAX_TOOL_CALLS", 120, 0, 2000),
            turn_timeout_minutes=_env_float("DSAGENT_TURN_TIMEOUT_MINUTES", 15.0, 0.05, 240.0),
        )

    # ---- 开关判定（统一在这里，避免各模块各写一遍）----
    @property
    def repeat_breaker_on(self) -> bool:
        return not _env_off("DSAGENT_NO_REPEAT_BREAKER")

    @property
    def dup_breaker_on(self) -> bool:
        return not _env_off("DSAGENT_NO_DUP_BREAKER")

    @property
    def same_call_breaker_on(self) -> bool:
        return not _env_off("DSAGENT_NO_SAME_CALL_BREAKER")

    @property
    def no_progress_breaker_on(self) -> bool:
        return not _env_off("DSAGENT_NO_PROGRESS_BREAKER")

    @property
    def tool_budget_on(self) -> bool:
        return not _env_off("DSAGENT_NO_TOOL_BUDGET")

    @property
    def turn_timeout_on(self) -> bool:
        return not _env_off("DSAGENT_NO_TURN_TIMEOUT")

    # ---- 生效值（把开关算进去，调用方直接用）----
    def effective_tool_fail_limit(self) -> int:
        return self.tool_fail_limit if self.repeat_breaker_on else 0

    def effective_dup_call_limit(self) -> int:
        return self.dup_call_limit if self.dup_breaker_on else 0

    def effective_same_call_limit(self) -> int:
        return self.same_call_limit if self.same_call_breaker_on else 0

    def effective_no_progress_steps(self) -> int:
        return self.no_progress_steps if self.no_progress_breaker_on else 0

    def effective_max_tool_calls(self) -> int:
        return self.max_tool_calls if self.tool_budget_on else 0

    def effective_turn_timeout_minutes(self) -> float:
        return self.turn_timeout_minutes if self.turn_timeout_on else 0.0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def describe(self) -> str:
        """一行可读摘要（日志/自检/排障用）。"""
        parts = [
            f"steps={self.max_steps}",
            f"auto_continue={self.auto_continue}",
            f"auto_advance={self.auto_advance}",
            f"fail={self.effective_tool_fail_limit()}",
            f"dup={self.effective_dup_call_limit()}",
            f"traversal={self.traversal_limit}",
            f"same_call={self.effective_same_call_limit()}",
            f"no_progress={self.effective_no_progress_steps()}"
            f"/+{self.no_progress_abort_after}",
            f"tool_budget={self.effective_max_tool_calls()}",
            f"turn_timeout={self.effective_turn_timeout_minutes():g}min",
        ]
        return " ".join(parts)


def load_limits(cfg: Any = None) -> Limits:
    """按环境变量构造当前限额；``cfg`` 存在时用它的显式值覆盖（CLI 参数优先）。"""
    base = Limits.from_env()
    if cfg is None:
        return base
    overrides: dict[str, Any] = {}
    for field_name, cfg_attr in (
        ("max_steps", "max_steps"),
        ("auto_continue", "auto_continue"),
        ("auto_advance", "auto_advance"),
    ):
        value = getattr(cfg, cfg_attr, None)
        if isinstance(value, int):
            overrides[field_name] = value
    if not overrides:
        return base
    data = base.as_dict()
    data.update(overrides)
    return Limits(**data)


def limits_summary(cfg: Any = None) -> str:
    return load_limits(cfg).describe()
