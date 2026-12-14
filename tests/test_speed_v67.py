"""v67 提速项测试（TDD：先红后绿）。

覆盖：
1) system prompt 稳定化：静态前缀固定 / 动态尾部变化（vLLM prefix cache 友好）
2) workspace_snapshot TTL 缓存 + 显式失效 + 并发安全
3) Qwen3 默认关 thinking（显式 0/1 优先，非 Qwen3 保持自动）
4) 旧工具输出软裁剪（保留 tool_calls 配对 / 幂等 / 字符缩减）
5) 提示词与 tool schema 缓存（命中统计 / key 区分 / 防污染）
6) 普通问答 max_tokens 预算
7) 工具 schema 按需暴露（核心集 / 关键词扩展 / 稳定顺序）

用法：python tests/test_speed_v67.py
"""

from __future__ import annotations

import hashlib
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
from contextlib import contextmanager

# Windows 控制台默认 GBK，打印 ✓/中文断言名会崩；统一成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import config as config_mod  # noqa: E402
from what import context as context_mod  # noqa: E402
from what.config import (  # noqa: E402
    Config,
    default_thinking_for_model,
    load_config,
)
from what.context import (  # noqa: E402
    invalidate_workspace_snapshot,
    reset_snapshot_cache,
    snapshot_cache_stats,
    workspace_snapshot,
)
from what.prompt import (  # noqa: E402
    build_prompt_parts,
    build_system_prompt,
    static_prefix,
)
from what.speed import (  # noqa: E402
    CORE_TOOL_NAMES,
    cache_stats,
    cached_static_prompt,
    cached_tool_schemas,
    plain_answer_budget,
    prompt_cache_stats,
    reset_caches,
    schema_cache_stats,
    select_tool_schemas,
    trim_old_tool_outputs,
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


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@contextmanager
def env_vars(**values):
    """临时改环境变量；值为 None 表示删除该变量。退出时完整还原。"""
    saved = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


# ---------------------------------------------------------------- 工具构造
def make_schemas(names: list[str]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": f"{name} tool",
                "parameters": {"type": "object", "properties": {}},
            },
        }
        for name in names
    ]


ALL_NAMES = [
    "read_file", "write_file", "edit_file", "append_file", "list_files",
    "find_files", "grep", "run_shell", "todo_write", "remember",
    "read_pdf", "pdf_tables", "pdf_merge", "read_office", "read_archive",
    "ocr", "read_image", "load_skill", "list_skills", "history_search",
    "fill_template", "merge_files", "remote_exec", "mcp__db__query",
]


def schema_names(schemas: list[dict]) -> list[str]:
    out = []
    for item in schemas:
        fn = item.get("function") or {}
        out.append(fn.get("name") or item.get("name") or "")
    return out


def make_conversation(tool_count: int = 30, content_size: int = 300) -> list[dict]:
    """每 3 条工具结果对应 1 个带 3 个 tool_calls 的 assistant 消息。"""
    messages: list[dict] = [{"role": "system", "content": "系统提示"}]
    per_batch = 3
    batch = 0
    made = 0
    while made < tool_count:
        ids = [f"call_{batch}_{index}" for index in range(per_batch)]
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": "read_file", "arguments": "{}"},
                    }
                    for call_id in ids
                ],
            }
        )
        for call_id in ids:
            body = ("X" * max(1, content_size - len(call_id) - 1)) + "#" + call_id
            messages.append({"role": "tool", "tool_call_id": call_id, "content": body})
            made += 1
            if made >= tool_count:
                break
        batch += 1
    messages.append({"role": "user", "content": "继续"})
    return messages


def tool_chars(messages: list[dict]) -> int:
    return sum(
        len(message.get("content") or "")
        for message in messages
        if message.get("role") == "tool"
    )


# ---------------------------------------------------------------- 1. prompt 稳定化
def section_prompt(tmp: pathlib.Path) -> None:
    print("\n== 1. system prompt 稳定化（静态前缀 / 动态尾部） ==")
    cfg = Config(workspace=tmp, api_key="test")
    todos_a = [
        {"task": "写周报", "status": "in_progress"},
        {"task": "复核数据", "status": "pending"},
    ]
    static_a, dyn_a = build_prompt_parts(
        cfg,
        env_snapshot="SNAP-AAA 工作区：a.py",
        memory="MEM-AAA 用户偏好：结论先行",
        skill_catalog="SKILL-AAA 可用技能：alpha",
        todos=todos_a,
    )
    static_b, dyn_b = build_prompt_parts(
        cfg,
        env_snapshot="SNAP-BBB 完全不同的快照：b.py c.py",
        memory="",
        skill_catalog="",
        todos=[],
    )

    check("两次不同动态内容生成相同静态前缀", static_a == static_b)
    check("静态前缀 hash 完全相同", sha(static_a) == sha(static_b), sha(static_a)[:16])
    check("动态尾部随内容变化", dyn_a != dyn_b and sha(dyn_a) != sha(dyn_b))
    check("静态前缀以身份介绍开头", static_a.startswith("你是 dsagent"))
    check("静态前缀包含行为准则", "## 行为准则" in static_a)
    check("静态前缀包含工具使用要点", "## 工具使用要点" in static_a)
    check("静态前缀包含结束约定", "## 结束" in static_a)
    check("静态前缀包含历史细节", "## 历史细节" in static_a)
    check("静态前缀不含工作区路径", str(tmp) not in static_a)
    check("静态前缀不含环境事实（已移到动态尾部）", "## 环境" not in static_a)
    check("静态前缀不含快照内容", "SNAP-AAA" not in static_a)
    check("静态前缀不含记忆内容", "MEM-AAA" not in static_a)
    check("静态前缀不含技能目录", "SKILL-AAA" not in static_a)
    check("静态前缀不含 todo 内容", "写周报" not in static_a)
    check("静态前缀不含日期", "2026-" not in static_a and "2025-" not in static_a)
    check("静态前缀不含时分时间", re.search(r"\d{1,2}:\d{2}", static_a) is None)
    check("动态尾部包含工作区快照", "## 工作区快照" in dyn_a and "SNAP-AAA" in dyn_a)
    check("动态尾部包含长期记忆", "## 长期记忆" in dyn_a and "MEM-AAA" in dyn_a)
    check("动态尾部包含技能目录", "SKILL-AAA" in dyn_a)
    check("动态尾部包含任务清单", "## 当前任务清单" in dyn_a and "写周报" in dyn_a)
    check("动态尾部包含环境信息（含工作目录）", "## 环境" in dyn_a and str(tmp) in dyn_a)
    check("静态前缀足够长（确实承载了规则主体）", len(static_a) >= 2000, f"{len(static_a)} 字")

    prompt_a = build_system_prompt(
        cfg, env_snapshot="SNAP-AAA 工作区：a.py", memory="MEM-AAA 用户偏好：结论先行",
        skill_catalog="SKILL-AAA 可用技能：alpha", todos=todos_a,
    )
    prompt_b = build_system_prompt(
        cfg, env_snapshot="SNAP-BBB 完全不同的快照：b.py c.py", memory="",
        skill_catalog="", todos=[],
    )
    check("完整 prompt 以静态前缀开头（A）", prompt_a.startswith(static_a))
    check("完整 prompt 以静态前缀开头（B）", prompt_b.startswith(static_b))
    check("两个 prompt 的公共前缀恰好是静态前缀",
          prompt_a[: len(static_a)] == prompt_b[: len(static_b)] == static_a)
    check("两个 prompt 动态尾部确实不同", prompt_a != prompt_b)
    check("prompt A 含自己的快照", "SNAP-AAA" in prompt_a and "SNAP-BBB" not in prompt_a)
    check("prompt B 含自己的快照", "SNAP-BBB" in prompt_b and "SNAP-AAA" not in prompt_b)
    check("子 agent 角色块只在 depth>0 时出现",
          "## 你现在的角色" in static_prefix(depth=2)
          and "## 你现在的角色" not in static_prefix(depth=0))
    print(f"  证据: 静态前缀 {len(static_a)} 字符 / 64 位 sha256={sha(static_a)}")
    print(f"  证据: 动态尾部 A sha256={sha(dyn_a)[:16]}… B sha256={sha(dyn_b)[:16]}…（不同）")


# ---------------------------------------------------------------- 2. snapshot 缓存
def section_snapshot(tmp: pathlib.Path) -> None:
    print("\n== 2. workspace_snapshot TTL 缓存 ==")
    ws = tmp / "snap_workspace"
    ws.mkdir()
    (ws / "a.txt").write_text("a", encoding="utf-8")
    (ws / "b.txt").write_text("b", encoding="utf-8")
    (ws / "README.md").write_text("# demo\n", encoding="utf-8")
    (ws / "sub").mkdir()
    (ws / "sub" / "c.py").write_text("print(1)\n", encoding="utf-8")
    cfg = Config(workspace=ws, api_key="test")

    reset_snapshot_cache()
    with env_vars(DSAGENT_SNAPSHOT_TTL=None):
        original_walk = context_mod._walk_files
        walk_calls = {"count": 0}

        def slow_walk(workspace, limit=3000):
            walk_calls["count"] += 1
            time.sleep(0.04)  # 模拟大工作区全量扫描成本
            yield from original_walk(workspace, limit)

        context_mod._walk_files = slow_walk
        try:
            start = time.perf_counter()
            first = workspace_snapshot(cfg)
            cold_ms = (time.perf_counter() - start) * 1000
            start = time.perf_counter()
            second = workspace_snapshot(cfg)
            hit_ms = (time.perf_counter() - start) * 1000
        finally:
            context_mod._walk_files = original_walk
        stats = snapshot_cache_stats()
        check("冷启动记一次 miss", stats["misses"] == 1, str(stats))
        check("第二次调用命中缓存", stats["hits"] == 1, str(stats))
        check("命中返回内容与冷计算结果一致", first == second)
        check("命中时不再遍历工作区", walk_calls["count"] == 1, str(walk_calls))
        check("冷计算确实走了慢路径（≥30ms）", cold_ms >= 30.0, f"{cold_ms:.2f}ms")
        check("缓存命中耗时显著低于冷计算", hit_ms < cold_ms * 0.5 and hit_ms < 5.0,
              f"冷 {cold_ms:.2f}ms → 热 {hit_ms:.3f}ms")
        check("默认 TTL 为 5s", stats["ttl"] == 5.0, str(stats["ttl"]))
        check("缓存 key 含工作区且只有一条", stats["size"] == 1)
        print(f"  证据: snapshot 冷计算 {cold_ms:.2f}ms → 命中 {hit_ms:.3f}ms"
              f"（{cold_ms / max(hit_ms, 0.0001):.0f}x）")

    # TTL 用可控时钟验证，避免真实 sleep
    reset_snapshot_cache()
    clock = {"now": 100.0}
    original_clock = context_mod._snapshot_clock
    context_mod._snapshot_clock = lambda: clock["now"]
    try:
        with env_vars(DSAGENT_SNAPSHOT_TTL="5"):
            workspace_snapshot(cfg)
            stats = snapshot_cache_stats()
            check("TTL 内首次查询是 miss", stats["misses"] == 1 and stats["hits"] == 0)
            clock["now"] = 104.9
            workspace_snapshot(cfg)
            stats = snapshot_cache_stats()
            check("TTL 内（4.9s）再次查询命中", stats["hits"] == 1 and stats["misses"] == 1)
            clock["now"] = 105.5
            workspace_snapshot(cfg)
            stats = snapshot_cache_stats()
            check("TTL 过期（5.5s）后重新计算", stats["misses"] == 2 and stats["hits"] == 1)
    finally:
        context_mod._snapshot_clock = original_clock

    # TTL=0 等价于禁用缓存
    reset_snapshot_cache()
    with env_vars(DSAGENT_SNAPSHOT_TTL="0"):
        workspace_snapshot(cfg)
        workspace_snapshot(cfg)
        stats = snapshot_cache_stats()
        check("TTL=0 时两次都不命中", stats["misses"] == 2 and stats["hits"] == 0, str(stats))
        check("TTL=0 时 stats.ttl 为 0", stats["ttl"] == 0.0 and stats["size"] == 0)

    # 显式失效
    reset_snapshot_cache()
    with env_vars(DSAGENT_SNAPSHOT_TTL=None):
        workspace_snapshot(cfg)
        (ws / "new_file.txt").write_text("new", encoding="utf-8")
        removed = invalidate_workspace_snapshot()
        check("invalidate 返回清掉的 key 数", removed >= 1, str(removed))
        refreshed = workspace_snapshot(cfg)
        stats = snapshot_cache_stats()
        check("失效后下一次调用重新计算", stats["misses"] == 2, str(stats))
        check("失效后快照能看到新文件", "new_file.txt" in refreshed, refreshed[:120])

        # 指定工作区失效：只清目标工作区
        ws_b = tmp / "snap_workspace_b"
        ws_b.mkdir()
        (ws_b / "only_b.txt").write_text("b", encoding="utf-8")
        cfg_b = Config(workspace=ws_b, api_key="test")
        workspace_snapshot(cfg)
        workspace_snapshot(cfg_b)
        check("两个工作区各自缓存", snapshot_cache_stats()["size"] == 2)
        removed_b = invalidate_workspace_snapshot(ws)
        check("指定工作区失效只清一条", removed_b == 1 and snapshot_cache_stats()["size"] == 1)
        workspace_snapshot(cfg_b)
        check("未失效的工作区仍然命中", snapshot_cache_stats()["hits"] >= 1)

    # 并发安全 + 单飞（同一 key 只真正计算一次）
    reset_snapshot_cache()
    ws_c = tmp / "snap_workspace_c"
    ws_c.mkdir()
    for index in range(6):
        (ws_c / f"f{index}.txt").write_text(str(index), encoding="utf-8")
    cfg_c = Config(workspace=ws_c, api_key="test")
    with env_vars(DSAGENT_SNAPSHOT_TTL=None):
        results: list[str] = []
        errors: list[str] = []

        def worker() -> None:
            try:
                results.append(workspace_snapshot(cfg_c))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        stats = snapshot_cache_stats()
        check("8 线程并发调用无异常", not errors, str(errors))
        check("8 线程结果完全一致", len(results) == 8 and all(item == results[0] for item in results))
        check("并发只真正计算一次（单飞）", stats["misses"] == 1 and stats["hits"] == 7, str(stats))
        check("并发后缓存只有一条", stats["size"] == 1)


# ---------------------------------------------------------------- 3. thinking 默认
_THINKING_KEYS = [
    "DSAGENT_ENABLE_THINKING",
    "DEEPSEEK_MODEL",
    "DSAGENT_EXTRA_BODY",
    "DEEPSEEK_API_KEY",
]


@contextmanager
def load_config_env(**updates):
    """隔离 .env / 宿主环境变量，直接测 load_config 的优先级。"""
    saved = {key: os.environ.get(key) for key in _THINKING_KEYS}
    original_loader = config_mod.load_dotenv_file
    config_mod.load_dotenv_file = lambda path: None  # 不让项目 .env 干扰断言
    try:
        for key in _THINKING_KEYS:
            os.environ.pop(key, None)
        os.environ["DEEPSEEK_API_KEY"] = "test-key"
        for key, value in updates.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        config_mod.load_dotenv_file = original_loader
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def section_thinking(tmp: pathlib.Path) -> None:
    print("\n== 3. Qwen3 默认关 thinking ==")
    check("Qwen3-8B 默认关闭", default_thinking_for_model("Qwen3-8B") is False)
    check("Qwen/Qwen3-32B-Instruct 默认关闭",
          default_thinking_for_model("Qwen/Qwen3-32B-Instruct") is False)
    check("qwen3-coder 默认关闭", default_thinking_for_model("qwen3-coder") is False)
    check("Qwen2.5-7B 不干预（保持自动）", default_thinking_for_model("Qwen2.5-7B") is None)
    check("deepseek-flash 不干预（保持自动）", default_thinking_for_model("deepseek-flash") is None)
    check("空模型名不干预", default_thinking_for_model("") is None)
    check("llama-3.1 不干预", default_thinking_for_model("llama-3.1-8b") is None)

    with load_config_env(DEEPSEEK_MODEL="Qwen3-8B"):
        cfg = load_config(workspace=str(tmp))
    check("load_config：Qwen3 未显式设置 → False（默认关）",
          cfg.enable_thinking is False and cfg.model == "Qwen3-8B", str(cfg.enable_thinking))

    with load_config_env(DEEPSEEK_MODEL="Qwen3-8B", DSAGENT_ENABLE_THINKING="1"):
        cfg = load_config(workspace=str(tmp))
    check("load_config：显式 1 覆盖 Qwen3 默认", cfg.enable_thinking is True, str(cfg.enable_thinking))

    with load_config_env(DEEPSEEK_MODEL="Qwen3-8B", DSAGENT_ENABLE_THINKING="0"):
        cfg = load_config(workspace=str(tmp))
    check("load_config：显式 0 仍为 False", cfg.enable_thinking is False)

    with load_config_env(DEEPSEEK_MODEL="Qwen3-8B", DSAGENT_ENABLE_THINKING="0"):
        cfg = load_config(workspace=str(tmp), thinking=True)
    check("load_config：显式参数优先于环境变量", cfg.enable_thinking is True)

    with load_config_env(DEEPSEEK_MODEL="deepseek-flash"):
        cfg = load_config(workspace=str(tmp))
    check("load_config：非 Qwen3 未显式设置 → None（服务端默认）",
          cfg.enable_thinking is None, str(cfg.enable_thinking))

    with load_config_env(DEEPSEEK_MODEL="deepseek-flash", DSAGENT_ENABLE_THINKING="0"):
        cfg = load_config(workspace=str(tmp))
    check("load_config：非 Qwen3 显式 0 → False", cfg.enable_thinking is False)


# ---------------------------------------------------------------- 4. 软裁剪
def _assert_pairs_intact(messages: list[dict]) -> bool:
    call_ids: list[str] = []
    for message in messages:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                call_ids.append(call.get("id"))
    tool_ids = [m.get("tool_call_id") for m in messages if m.get("role") == "tool"]
    return sorted(str(item) for item in call_ids) == sorted(str(item) for item in tool_ids)


def section_trim() -> None:
    print("\n== 4. 旧工具输出软裁剪 ==")
    messages = make_conversation(tool_count=30, content_size=300)
    before_chars = tool_chars(messages)
    original_tool_lens = [
        len(m["content"]) for m in messages if m.get("role") == "tool"
    ]

    trimmed, removed = trim_old_tool_outputs(messages)
    tool_messages = [m for m in trimmed if m.get("role") == "tool"]
    check("裁剪不删除任何消息（30 条工具结果仍在）", len(tool_messages) == 30)
    check("条数未超过阈值时不动；这里 removed_count>0", removed > 0, str(removed))
    check("保留最近 6 条全文", sum(1 for m in tool_messages if len(m["content"]) == 300) == 6)
    check("其余 24 条被替换成占位", removed == 24, str(removed))
    placeholder_count = sum(
        1 for m in tool_messages if m["content"].startswith("[早期工具输出已裁剪")
    )
    check("占位格式正确且带原文长度", placeholder_count == 24
          and "[早期工具输出已裁剪，原 300 字]" in tool_messages[0]["content"])
    check("tool_calls 与 tool_call_id 配对完整", _assert_pairs_intact(trimmed))
    after_chars = tool_chars(trimmed)
    check("字符数显著下降（>70%）", after_chars < before_chars * 0.3,
          f"{before_chars} → {after_chars}")
    check("系统/用户消息未受影响",
          trimmed[0].get("role") == "system" and trimmed[-1].get("content") == "继续")
    check("默认不改动入参原始消息", [
        len(m["content"]) for m in messages if m.get("role") == "tool"
    ] == original_tool_lens)

    trimmed2, removed2 = trim_old_tool_outputs(trimmed)
    check("幂等：第二次不再重复裁剪", removed2 == 0, str(removed2))
    check("幂等：内容完全一致",
          [m["content"] for m in trimmed2] == [m["content"] for m in trimmed])
    print(f"  证据: 30 条工具输出 {before_chars} 字符 → {after_chars} 字符"
          f"（省 {100 * (1 - after_chars / max(before_chars, 1)):.1f}%）")

    # 少量工具结果（≤ max_items）原样返回
    few = make_conversation(tool_count=10, content_size=120)
    untouched, removed_few = trim_old_tool_outputs(few, keep_recent=6, max_items=24)
    check("工具结果 ≤24 条时原样返回", untouched is few and removed_few == 0)
    check("原样返回时内容一字不差", tool_chars(untouched) == tool_chars(few))

    # in_place 模式
    inplace = make_conversation(tool_count=30, content_size=300)
    _same, removed_inplace = trim_old_tool_outputs(inplace, in_place=True)
    check("in_place=True 就地裁剪", _same is inplace and removed_inplace == 24
          and tool_chars(inplace) < 300 * 30 * 0.3, f"{tool_chars(inplace)} 字")

    # 非字符串内容（多模态）不强行替换
    multimodal = make_conversation(tool_count=30, content_size=300)
    multimodal[2]["content"] = [{"type": "text", "text": "内置图片占位"}]
    trimmed_mm, _removed_mm = trim_old_tool_outputs(multimodal)
    check("非字符串 content 保持原样", isinstance(trimmed_mm[2]["content"], list)
          and trimmed_mm[2]["content"][0]["text"] == "内置图片占位")

    # 自定义 keep_recent / max_items
    custom = make_conversation(tool_count=30, content_size=200)
    trimmed_custom, removed_custom = trim_old_tool_outputs(custom, keep_recent=10, max_items=12)
    kept_full = sum(
        1 for m in trimmed_custom
        if m.get("role") == "tool" and len(m["content"]) == 200
    )
    check("自定义 keep_recent=10：保留 10 条全文", kept_full == 10 and removed_custom == 20,
          f"kept={kept_full} removed={removed_custom}")


# ---------------------------------------------------------------- 5. 缓存
def section_caches() -> None:
    print("\n== 5. prompt / tool schema 缓存 ==")
    reset_caches()
    stats0 = cache_stats()
    check("初始缓存统计全为 0", stats0["prompt_misses"] == 0
          and stats0["prompt_hits"] == 0 and stats0["schema_misses"] == 0)

    first = cached_static_prompt(depth=0)
    stats1 = cache_stats()
    check("静态 prompt 首次未命中", stats1["prompt_misses"] == 1 and stats1["prompt_hits"] == 0)
    second = cached_static_prompt(depth=0)
    stats2 = cache_stats()
    check("静态 prompt 第二次命中", stats2["prompt_hits"] == 1
          and stats2["prompt_misses"] == 1, str(stats2))
    check("缓存返回内容正确且一致", first == second == static_prefix())
    check("缓存里只有一条静态 prompt", stats2["prompt_size"] == 1)

    deeper = cached_static_prompt(depth=2)
    check("depth 不同 → key 不同、内容不同（含子 agent 角色）",
          deeper != first and "子 agent" in deeper)
    check("depth 变体也进入缓存", cache_stats()["prompt_size"] == 2)

    mcp_a = cached_static_prompt(mcp_servers=["srv-b", "srv-a"])
    mcp_b = cached_static_prompt(mcp_servers=["srv-a", "srv-b"])
    check("mcp 列表顺序归一化（同 key 同内容）", mcp_a == mcp_b and "srv-a" in mcp_a)

    prompt_info = prompt_cache_stats()
    schema_info = schema_cache_stats()
    check("prompt 缓存统计接口字段齐全",
          {"hits", "misses", "size"}.issubset(prompt_info.keys()), str(prompt_info))
    check("schema 缓存统计接口字段齐全",
          {"hits", "misses", "size"}.issubset(schema_info.keys()), str(schema_info))

    # tool schema 缓存
    builds = {"count": 0}

    def builder() -> list[dict]:
        builds["count"] += 1
        return make_schemas(["read_file", "grep"])

    reset_caches()
    one = cached_tool_schemas(("tools", 1), builder)
    two = cached_tool_schemas(("tools", 1), builder)
    check("schema builder 只调用一次", builds["count"] == 1, str(builds))
    check("schema 缓存两次结果相等", one == two)
    check("schema 缓存返回独立 list（防调用方污染）", one is not two)
    one.append({"type": "function", "function": {"name": "污染"}})
    three = cached_tool_schemas(("tools", 1), builder)
    check("调用方 append 不会污染缓存", len(three) == 2 and builds["count"] == 1)
    stats = schema_cache_stats()
    check("schema 命中/未命中统计正确", stats["hits"] == 2 and stats["misses"] == 1, str(stats))

    builds2 = {"count": 0}

    def builder2() -> list[dict]:
        builds2["count"] += 1
        return make_schemas(["read_pdf"])

    other = cached_tool_schemas(("tools", 2), builder2)
    cached_tool_schemas(("tools", 2), builder2)
    check("不同 key 区分缓存", builds2["count"] == 1 and other != one[:2])
    check("列表 key 也能缓存（自动冻结）",
          cached_tool_schemas(["list-key"], builder2) == cached_tool_schemas(["list-key"], builder2))

    reset_caches()
    check("reset_caches 清空统计", cache_stats()["prompt_hits"] == 0
          and cache_stats()["schema_size"] == 0)
    cached_tool_schemas(("tools", 1), builder)
    check("reset 后重新构建", builds["count"] == 2)


# ---------------------------------------------------------------- 6. 普通问答预算
def section_budget() -> None:
    print("\n== 6. 普通问答 max_tokens 预算 ==")
    with env_vars(DSAGENT_PLAIN_MAX_TOKENS=None, DSAGENT_NO_PLAIN_BUDGET=None):
        budget = plain_answer_budget(Config(max_tokens=8192))
        check("默认预算 = min(max_tokens, 2048) = 2048", budget == 2048, str(budget))
        small = plain_answer_budget(Config(max_tokens=1024))
        check("max_tokens 小于上限时取 max_tokens", small == 1024, str(small))

    with env_vars(DSAGENT_PLAIN_MAX_TOKENS="512", DSAGENT_NO_PLAIN_BUDGET=None):
        check("环境变量 DSAGENT_PLAIN_MAX_TOKENS 覆盖上限",
              plain_answer_budget(Config(max_tokens=8192)) == 512)
    with env_vars(DSAGENT_PLAIN_MAX_TOKENS="4096", DSAGENT_NO_PLAIN_BUDGET=None):
        check("覆盖上限大于 2048 时生效",
              plain_answer_budget(Config(max_tokens=8192)) == 4096)
        check("覆盖上限再大也不会超过 cfg.max_tokens",
              plain_answer_budget(Config(max_tokens=2048)) == 2048)
    with env_vars(DSAGENT_PLAIN_MAX_TOKENS="坏值", DSAGENT_NO_PLAIN_BUDGET=None):
        check("环境变量写坏时回退默认 2048",
              plain_answer_budget(Config(max_tokens=8192)) == 2048)
    with env_vars(DSAGENT_PLAIN_MAX_TOKENS="512", DSAGENT_NO_PLAIN_BUDGET="1"):
        check("DSAGENT_NO_PLAIN_BUDGET=1 关闭预算，返回 cfg.max_tokens",
              plain_answer_budget(Config(max_tokens=8192)) == 8192)
    with env_vars(DSAGENT_PLAIN_MAX_TOKENS=None, DSAGENT_NO_PLAIN_BUDGET="true"):
        check("DSAGENT_NO_PLAIN_BUDGET=true 同样关闭",
              plain_answer_budget(Config(max_tokens=3000)) == 3000)


# ---------------------------------------------------------------- 7. schema 按需
def section_schema_select() -> None:
    print("\n== 7. 工具 schema 按需暴露 ==")
    all_schemas = make_schemas(ALL_NAMES)
    real = schema_names(all_schemas)

    initial = select_tool_schemas(all_schemas, step=1, user_text="你好，讲个笑话")
    initial_names = schema_names(initial)
    check("首轮只暴露核心工具（数量 ≤ max_initial=8）", len(initial) <= 8, str(len(initial)))
    check("首轮核心集包含 read_file", "read_file" in initial_names)
    check("首轮核心集包含 write_file", "write_file" in initial_names)
    check("首轮核心集包含 list_files", "list_files" in initial_names)
    check("首轮核心集包含 grep", "grep" in initial_names)
    check("首轮核心集包含 run_shell", "run_shell" in initial_names)
    check("首轮核心集包含 todo_write", "todo_write" in initial_names)
    check("首轮不暴露 read_pdf", "read_pdf" not in initial_names)
    check("首轮返回的每条都是 all_schemas 里的真实条目",
          all(item in all_schemas for item in initial))
    check("首轮顺序稳定（等于 all_schemas 的相对顺序）",
          initial_names == [name for name in real if name in set(initial_names)])
    check("首轮核心集全部来自 CORE_TOOL_NAMES",
          all(name in CORE_TOOL_NAMES for name in initial_names), str(initial_names))

    later = select_tool_schemas(all_schemas, step=2, user_text="")
    check("step≥2 扩展为全量 schema", len(later) == len(all_schemas)
          and schema_names(later) == real)
    check("step=3 仍是全量（稳定）", schema_names(select_tool_schemas(all_schemas, step=3)) == real)

    pdf = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="帮我提取这个 PDF 的表格"))
    check("关键词 pdf → 扩展 read_pdf", "read_pdf" in pdf)
    check("关键词 pdf → 扩展 pdf_tables", "pdf_tables" in pdf)
    check("扩展后仍保留核心工具 read_file", "read_file" in pdf)

    ocr = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="OCR 识别这张图片里的文字"))
    check("关键词 ocr → 扩展 ocr 工具", "ocr" in ocr)
    check("关键词 ocr → 扩展 read_image", "read_image" in ocr)

    office = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="读一下这个 Office Excel 表格"))
    check("关键词 office → 扩展 read_office", "read_office" in office)

    tpl = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="用模板生成报告，然后合并文件"))
    check("关键词 模板 → 扩展 fill_template", "fill_template" in tpl)
    check("关键词 合并 → 扩展 merge_files", "merge_files" in tpl)

    archive = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="把这个压缩包解压看看"))
    check("关键词 压缩包 → 扩展 read_archive", "read_archive" in archive)

    skill = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="load SKILL to handle this"))
    check("关键词 skill → 扩展 load_skill/list_skills",
          "load_skill" in skill and "list_skills" in skill)

    history = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="查一下历史记录"))
    check("关键词 历史 → 扩展 history_search", "history_search" in history)

    remote = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="远程执行远程主机上的命令 remote"))
    check("关键词 remote → 扩展 remote_exec", "remote_exec" in remote)
    check("关键词 remote → 扩展 mcp__ 工具", "mcp__db__query" in remote)

    capped = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="", max_initial=4))
    check("max_initial=4 时恰好 4 条", len(capped) == 4, str(capped))
    check("max_initial 截断仍按核心优先级", capped[:3] == ["read_file", "write_file", "edit_file"],
          str(capped))

    stable_a = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="提取 PDF 表格"))
    stable_b = schema_names(select_tool_schemas(
        all_schemas, step=1, user_text="提取 PDF 表格"))
    check("同样输入多次调用顺序完全一致", stable_a == stable_b)

    empty = select_tool_schemas([], step=1, user_text="PDF")
    check("空 schema 列表安全返回空", empty == [])
    check("不认识的文本不会误扩展", "read_archive" not in initial_names)

    core_len = sum(len(repr(item)) for item in initial)
    all_len = sum(len(repr(item)) for item in all_schemas)
    print(f"  证据: 首轮暴露 {len(initial)}/{len(all_schemas)} 个 schema，"
          f"字符 {all_len} → {core_len}（减少 {100 * (1 - core_len / max(all_len, 1)):.1f}%）")


# ---------------------------------------------------------------- main
def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_speed_"))
    print(f"临时工作区: {tmp}")

    section_prompt(tmp)
    section_snapshot(tmp)
    section_thinking(tmp)
    section_trim()
    section_caches()
    section_budget()
    section_schema_select()

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    if FAIL:
        print("\n（失败明细见上）")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
