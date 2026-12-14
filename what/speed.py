"""v67 提速辅助模块（不直接改 loop.py，接线由后续任务完成）。

包含五块纯函数 / 进程内缓存能力：

1. ``cached_static_prompt`` / ``cached_tool_schemas``：静态提示词与 tool schema 缓存，
   带命中统计（``cache_stats``），减少每步重复拼装；key 里不含工作区路径，
   因此静态前缀天然跨会话一致，配合 prompt.py 的「静态前缀 + 动态尾部」提升
   vLLM prefix cache 命中率。
2. ``trim_old_tool_outputs``：每轮软裁剪旧工具输出（>max_items 条时只留最近
   keep_recent 条全文，其余转短摘要占位），不删除消息，因此不破坏
   assistant.tool_calls 与 tool.tool_call_id 的配对。
3. ``plain_answer_budget``：普通问答（无工具需求）的 max_tokens 预算，
   默认 min(cfg.max_tokens, 2048)，可用 DSAGENT_PLAIN_MAX_TOKENS 覆盖、
   DSAGENT_NO_PLAIN_BUDGET=1 关闭。
4. ``select_tool_schemas``：工具 schema 按需暴露（首轮核心集，step≥2 或命中
   关键词时扩展），减少首轮请求体积。
5. ``default_thinking_for_model`` 在 config.py（这里不再重复实现）。
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any, Callable, Hashable

from .config import Config

# ================================================================ 缓存基础设施
_CACHE_LOCK = threading.Lock()
_PROMPT_CACHE: dict[Hashable, str] = {}
_SCHEMA_CACHE: dict[Hashable, Any] = {}
_CACHE_STATS: dict[str, int] = {
    "prompt_hits": 0,
    "prompt_misses": 0,
    "schema_hits": 0,
    "schema_misses": 0,
}


def _freeze_key(key: Any) -> Hashable:
    """把不可哈希的 key（list/dict 等）转成稳定的可哈希表示。"""
    try:
        hash(key)
        return key
    except TypeError:
        return repr(key)


def cached_static_prompt(
    cfg: Config | None = None,
    *,
    depth: int = 0,
    has_subagent: bool = False,
    mcp_servers: list[str] | None = None,
    style: str = "",
    builder: Callable[[], str] | None = None,
) -> str:
    """静态系统提示前缀缓存。

    key 只由「影响静态前缀的配置」组成（depth / has_subagent / mcp 服务器集合 / 回答排版风格，
    已排序归一化），不含工作区路径、快照、记忆、todo 等易变内容 —— 同一 key
    每次返回完全相同的字符串，这正是 prefix cache 需要的。
    ``builder`` 不传时延迟导入 prompt.static_prefix（避免循环依赖）。
    """
    key: Hashable = (
        "static_prompt",
        int(depth),
        bool(has_subagent),
        tuple(sorted(str(name) for name in (mcp_servers or ()))),
        str(style),
    )
    with _CACHE_LOCK:
        cached = _PROMPT_CACHE.get(key)
        if cached is not None:
            _CACHE_STATS["prompt_hits"] += 1
            return cached
    if builder is None:
        from .prompt import static_prefix  # 延迟导入：prompt 会反过来 import 本模块

        builder = lambda: static_prefix(  # noqa: E731
            depth=depth, has_subagent=has_subagent, mcp_servers=mcp_servers
        )
    value = builder()
    with _CACHE_LOCK:
        existing = _PROMPT_CACHE.get(key)
        if existing is not None:
            _CACHE_STATS["prompt_hits"] += 1
            return existing
        _PROMPT_CACHE[key] = value
        _CACHE_STATS["prompt_misses"] += 1
    return value


def cached_tool_schemas(
    key: Hashable,
    builder: Callable[[], list[dict]],
) -> list[dict]:
    """tool schema 列表缓存：同一 key 只构建一次；返回浅拷贝，防止调用方 append 污染缓存。"""
    frozen = _freeze_key(key)
    with _CACHE_LOCK:
        cached = _SCHEMA_CACHE.get(frozen)
        if cached is not None:
            _CACHE_STATS["schema_hits"] += 1
            return list(cached)
    value = list(builder())
    with _CACHE_LOCK:
        existing = _SCHEMA_CACHE.get(frozen)
        if existing is not None:
            _CACHE_STATS["schema_hits"] += 1
            return list(existing)
        _SCHEMA_CACHE[frozen] = value
        _CACHE_STATS["schema_misses"] += 1
    return list(value)


def cache_stats() -> dict[str, int]:
    """缓存命中统计（prompt / schema 的 hits、misses 与当前条目数）。"""
    with _CACHE_LOCK:
        return {
            "prompt_hits": _CACHE_STATS["prompt_hits"],
            "prompt_misses": _CACHE_STATS["prompt_misses"],
            "prompt_size": len(_PROMPT_CACHE),
            "schema_hits": _CACHE_STATS["schema_hits"],
            "schema_misses": _CACHE_STATS["schema_misses"],
            "schema_size": len(_SCHEMA_CACHE),
        }


def prompt_cache_stats() -> dict[str, int]:
    stats = cache_stats()
    return {
        "hits": stats["prompt_hits"],
        "misses": stats["prompt_misses"],
        "size": stats["prompt_size"],
    }


def schema_cache_stats() -> dict[str, int]:
    stats = cache_stats()
    return {
        "hits": stats["schema_hits"],
        "misses": stats["schema_misses"],
        "size": stats["schema_size"],
    }


def reset_caches() -> None:
    """清空缓存与统计（测试 / 配置热切换用）。"""
    with _CACHE_LOCK:
        _PROMPT_CACHE.clear()
        _SCHEMA_CACHE.clear()
        for name in _CACHE_STATS:
            _CACHE_STATS[name] = 0


# ================================================================ 旧工具输出软裁剪
TRIM_PLACEHOLDER_PREFIX = "[早期工具输出已裁剪，原 "

# 默认参数与 v67 交接文档一致：工具结果总数 >24 时，只保留最近 6 条全文
TRIM_KEEP_RECENT = 6
TRIM_MAX_ITEMS = 24


def _trim_placeholder(original_chars: int) -> str:
    return f"{TRIM_PLACEHOLDER_PREFIX}{original_chars} 字]"


def trim_old_tool_outputs(
    messages: list[dict],
    keep_recent: int = TRIM_KEEP_RECENT,
    max_items: int = TRIM_MAX_ITEMS,
    *,
    in_place: bool = False,
) -> tuple[list[dict], int]:
    """软裁剪旧工具输出，返回 ``(messages, removed_count)``。

    规则：
    - tool 消息总数 ``<= max_items`` → 原样返回（同一个 list 对象，removed=0）；
    - 超过时：最近 ``keep_recent`` 条 tool 消息保留全文，更早的 tool 消息 content
      替换成 ``[早期工具输出已裁剪，原 N 字]``；
    - 不删除/不重排任何消息，因此 assistant.tool_calls 与 tool.tool_call_id 配对不变；
    - 已经裁剪过的占位不重复裁剪（幂等）；非字符串 content（多模态）不动；
    - 默认返回新 list（不改入参），``in_place=True`` 时就地修改并返回原 list。
    """
    tool_positions = [
        index
        for index, message in enumerate(messages)
        if isinstance(message, dict) and message.get("role") == "tool"
    ]
    if len(tool_positions) <= max_items:
        return messages, 0

    keep_count = max(0, int(keep_recent))
    kept_positions = set(tool_positions[-keep_count:]) if keep_count else set()

    result = messages if in_place else list(messages)
    removed = 0
    for index in tool_positions:
        if index in kept_positions:
            continue
        message = messages[index]
        content = message.get("content")
        if not isinstance(content, str) or content.startswith(TRIM_PLACEHOLDER_PREFIX):
            continue
        placeholder = _trim_placeholder(len(content))
        # 太短的内容替换成占位反而更长，不动它
        if len(placeholder) >= len(content):
            continue
        replaced = dict(message)
        replaced["content"] = placeholder
        result[index] = replaced
        removed += 1
    return result, removed


# ================================================================ 普通问答预算
PLAIN_MAX_TOKENS_DEFAULT = 2048


def _env_flag(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        value = int(float(raw)) if raw else default
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def plain_answer_budget(cfg: Config) -> int:
    """普通问答（不需要工具的简单问题）的 max_tokens 预算。

    - 默认 ``min(cfg.max_tokens, 2048)``；
    - ``DSAGENT_PLAIN_MAX_TOKENS`` 可改上限（写坏/空值回退 2048）；
    - ``DSAGENT_NO_PLAIN_BUDGET=1`` 关闭限制，直接返回 ``cfg.max_tokens``。
    """
    total = int(getattr(cfg, "max_tokens", 0) or 0)
    if total <= 0:
        total = 8192
    if _env_flag("DSAGENT_NO_PLAIN_BUDGET"):
        return total
    cap = _env_int("DSAGENT_PLAIN_MAX_TOKENS", PLAIN_MAX_TOKENS_DEFAULT, 1, 1_000_000)
    return min(total, cap)


# ================================================================ 工具 schema 按需暴露
# 首轮/简单问答只暴露核心工具；顺序即优先级（截断 max_initial 时按它取前 N 个）
CORE_TOOL_NAMES: tuple[str, ...] = (
    "read_file",
    "write_file",
    "edit_file",
    "list_files",
    "grep",
    "run_shell",
    "todo_write",
    "find_files",
    "append_file",
    "remember",
)

# 关键词 → 需要追加暴露的工具；键会做小写子串匹配，英文单词加词边界防误伤
_KEYWORD_TOOL_GROUPS: dict[str, tuple[str, ...]] = {
    "pdf": ("read_pdf", "pdf_tables", "pdf_merge"),
    "ocr": ("ocr", "read_image"),
    "识别": ("ocr", "read_image"),
    "扫描": ("read_pdf", "ocr"),
    "image": ("read_image", "ocr"),
    "图片": ("read_image", "ocr"),
    "图像": ("read_image", "ocr"),
    "office": ("read_office",),
    "excel": ("read_office",),
    "word": ("read_office",),
    "docx": ("read_office",),
    "pptx": ("read_office",),
    "幻灯片": ("read_office",),
    "文档": ("read_office",),
    "表格": ("read_office", "pdf_tables"),
    "template": ("fill_template",),
    "模板": ("fill_template",),
    "merge": ("merge_files",),
    "合并": ("merge_files",),
    "archive": ("read_archive",),
    "压缩包": ("read_archive",),
    "解压": ("read_archive",),
    "skill": ("load_skill", "list_skills"),
    "技能": ("load_skill", "list_skills"),
    "history": ("history_search",),
    "历史": ("history_search",),
}

# v67.6：用户说"读整个项目/很多文件"时，首轮就放开批量读工具
_KEYWORD_TOOL_GROUPS.update({
    "项目": ("project_overview", "read_many"),
    "工程": ("project_overview", "read_many"),
    "代码库": ("project_overview", "read_many"),
    "整个": ("project_overview", "read_many"),
    "repo": ("project_overview", "read_many"),
    "project": ("project_overview", "read_many"),
    "overview": ("project_overview", "read_many"),
    "概览": ("project_overview", "read_many"),
    "全部文件": ("read_many",),
    "所有文件": ("read_many",),
    "很多文件": ("read_many",),
    "多个文件": ("read_many",),
    "多文件": ("read_many",),
    "批量读": ("read_many",),
})

_REMOTE_TOOL_HINTS = ("remote", "ssh")


def _schema_name(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    function = schema.get("function")
    if isinstance(function, dict) and isinstance(function.get("name"), str):
        return function["name"]
    name = schema.get("name")
    return name if isinstance(name, str) else ""


def _keyword_matches(keyword: str, text: str) -> bool:
    if not keyword:
        return False
    if keyword.isascii() and keyword.isalpha():
        return re.search(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])", text) is not None
    return keyword in text


def select_tool_schemas(
    all_schemas: list[dict],
    step: int = 1,
    user_text: str = "",
    max_initial: int = 8,
) -> list[dict]:
    """按需暴露工具 schema（返回的始终是 ``all_schemas`` 里真实条目的子集）。

    - ``step >= 2``：返回全量（已开始干活，允许调用任何工具）；
    - 首轮（step<=1）命中关键词（pdf/ocr/office/template/merge/archive/image/
      skill/history/remote 等，含中文同义词）：核心集 + 对应扩展工具；
    - 首轮未命中：只给核心工具集，按 ``CORE_TOOL_NAMES`` 优先级截断到
      ``max_initial`` 条；
    - 输出顺序永远是 ``all_schemas`` 的相对顺序（稳定，便于断言/缓存）。
    """
    schemas = list(all_schemas or [])
    names = [_schema_name(schema) for schema in schemas]
    if step >= 2:
        return schemas

    text = (user_text or "").lower()
    extras: set[str] = set()
    matched = False
    for keyword, tool_names in _KEYWORD_TOOL_GROUPS.items():
        if _keyword_matches(keyword, text):
            matched = True
            extras.update(tool_names)
    if "remote" in text or "远程" in (user_text or ""):
        matched = True
        extras.update(
            name
            for name in names
            if name.startswith("mcp__")
            or any(hint in name.lower() for hint in _REMOTE_TOOL_HINTS)
        )

    available = set(names)
    if matched and extras:
        selected = set(CORE_TOOL_NAMES) | (extras & available)
        return [schema for schema, name in zip(schemas, names) if name in selected]

    limit = max(0, int(max_initial))
    core_present = [name for name in CORE_TOOL_NAMES if name in available]
    chosen = set(core_present[:limit])
    return [schema for schema, name in zip(schemas, names) if name in chosen]
