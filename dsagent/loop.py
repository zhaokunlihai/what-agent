"""Agent 主循环。

一轮对话里做的事：
  1. 刷新环境快照 / 长期记忆（模型永远知道当前工作区长什么样）
  2. 判断上下文压力，必要时自动压缩
  3. 调模型（流式）→ 拿到工具调用
  4. 只读工具并行执行，写操作逐个确认后执行
  5. 工具结果 / 工具产出的图片回灌给模型
  6. 检测连续失败和重复调用，给出系统提醒
  7. 循环到模型不再要工具为止
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import openai

from . import sessions as sess
from .audit import AuditLog
from .compact import (
    compact_messages,
    estimate_tokens,
    prune_tool_results,
    schema_tokens,
)
from .config import Config
from .context import (
    invalidate_workspace_snapshot,
    load_memory,
    workspace_snapshot,
)
from .images import sanitize_for_log, strip_images_for_state
from .llm import LLM, LLMStreamError
from .history import repair_tool_pairs
from .mcp_client import MCPManager
from .prompt import build_system_prompt
from .speed import (
    plain_answer_budget,
    select_tool_schemas,
    trim_old_tool_outputs,
)
from .skills import (
    BUILTIN_SKILLS_DIR,
    discover_skills,
    render_catalog,
    render_skill_for_model,
)
from .tools import (
    CHUNK_WRITE_HINT,
    NEEDS_APPROVAL,
    PARALLEL_TASK_TOOL,
    TASK_TOOL,
    TOOL_SCHEMAS,
    ToolContext,
    ToolError,
    approval_detail,
    coerce_arguments,
    execute_tool,
    parse_arguments,
)
from .ui import UI

# 这些工具是只读的，可以在同一轮里并行执行
PARALLEL_SAFE = {"read_file", "list_files", "grep"}

# v67 提速：内置工具名集合。只有内置工具参与“按需暴露”筛选，
# TASK_TOOL / PARALLEL_TASK_TOOL / MCP 工具是能力级工具，任何一步都保留。
_BUILTIN_TOOL_NAMES = frozenset(
    schema["function"]["name"] for schema in TOOL_SCHEMAS
)

# v67 提速：这些工具执行成功后可能改变工作区内容 → 立即失效 snapshot 缓存，
# 让下一轮 prompt 立刻看到新文件（不用等 5s TTL）。
_SNAPSHOT_INVALIDATING_TOOLS = frozenset({
    "write_file",
    "append_file",
    "edit_file",
    "merge_files",
    "fill_template",
    "pdf_merge",
    "run_shell",
    "remember",
})

# 模型“说了不做”的典型措辞（回合结束但任务其实没完成）
_FUTURE_HINTS = (
    "正在", "马上", "稍等", "这就", "让我", "现在去", "继续查", "还在查",
    "接下来我", "我将", "我会继续", "稍后", "先试", "再试试",
)
_DONE_HINTS = (
    "已完成", "已经完成", "完成如下", "结果如下", "总结如下", "以下是",
    "结论如下", "全部完成", "任务完成", "已完成全部", "已完成：",
)

# 多问题识别：问号数量 或 编号条目数量
_NUMBERED_RE = re.compile(r"(?m)^\s*(?:\d{1,2}[.、)]|[（(]\d{1,2}[)）])\s*\S")


def count_questions(text: str) -> int:
    """估算用户一次提了几个问题（问号数 vs 编号条目数，取较大值）。"""
    if not text:
        return 0
    marks = text.count("？") + text.count("?")
    numbered = len(_NUMBERED_RE.findall(text))
    return max(marks, numbered)


def _short(text: str, limit: int = 200) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= limit else one[:limit] + "…"


class Agent:
    def __init__(
        self,
        cfg: Config,
        ui: UI,
        mcp: MCPManager | None = None,
        depth: int = 0,
        session_state: dict[str, Any] | None = None,
        llm: Any | None = None,
        preload_skills: list[str] | None = None,
    ) -> None:
        self.cfg = cfg
        self.ui = ui
        self.mcp = mcp
        self.depth = depth
        self.persist = depth == 0

        self.llm = llm if llm is not None else LLM(cfg)
        self.ctx = ToolContext(cfg)
        self.cancel_event = threading.Event()
        self.audit = AuditLog(
            cfg.workspace,
            path=(cfg.audit_path or None),
            enabled=cfg.audit_enabled,
        )
        self._tool_cache: dict[str, tuple[bool, str]] = {}
        self.tool_schemas = self._build_tool_schemas()
        self._all_tool_schemas = list(self.tool_schemas)
        self._parallel_allowed = False
        self._turn_user_text = ""  # 本轮用户输入原文（schema 按需暴露的关键词匹配用）

        tool_names = [t["function"]["name"] for t in self.tool_schemas]
        self._has_subagent = "task" in tool_names
        self._mcp_server_names: list[str] = []
        if mcp is not None and mcp.servers:
            self._mcp_server_names = [n for n in mcp.servers if mcp.connected.get(n)]

        self._snapshot = ""
        self._memory = ""
        self._skill_catalog = ""
        self.skills: dict[str, Any] = {}
        self._preload_skills = list(preload_skills or [])
        self._refresh_context()
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._system_prompt()}
        ]

        self.auto_approve_tools: set[str] = set()
        self.total_prompt = 0
        self.total_completion = 0
        self.last_answer = ""
        self.last_prompt_tokens = 0
        self._compact_watermark = 0  # 上次压缩时的消息条数，防止连续反复压缩
        self.created_at = datetime.now().isoformat(timespec="seconds")
        self.turns = 0
        # ---- 运行指标（第九项优化）----
        self.last_turn_stats: dict[str, Any] = {}
        self.total_steps = 0
        self.total_tool_calls = 0
        self.total_elapsed = 0.0
        self._turn_steps = 0
        self._turn_tool_calls = 0
        self._turn_tools: list[dict[str, Any]] = []
        self._hit_step_limit = False
        self._auto_continue_used = 0
        self._auto_advance_used = 0
        self._turn_had_tools = False
        self._end_reason = "completed"
        self.session_id = sess.new_session_id()
        if not self.persist:
            self.session_id += f"-d{depth}"
        self.session_path = sess.transcript_path(self.session_id)

        if session_state:
            self._apply_state(session_state)

        self._log(
            {
                "type": "session_start",
                "model": cfg.model,
                "depth": depth,
                "workspace": str(cfg.workspace),
                "tools": tool_names,
                "resumed": bool(session_state),
            }
        )

    # ------------------------------------------------------------------ 工具集
    def _build_tool_schemas(
        self,
        *,
        step: int = 2,
        user_text: str = "",
        include_parallel: bool = True,
    ) -> list[dict]:
        """构建本步暴露给模型的工具 schema（v67 提速：按需暴露）。

        - 内置工具（TOOL_SCHEMAS）交给 speed.select_tool_schemas：首步只给 8 个核心
          工具，step>=2 或用户文本命中 pdf/ocr/office/template/merge/archive/image/
          skill/history/remote 等关键词时扩展（减少首轮请求体积）；
        - TASK_TOOL / PARALLEL_TASK_TOOL / MCP 工具是能力级工具，任何一步都保留；
        - 默认 step=2 → 全量（Agent 初始化、会话日志用）。
        """
        schemas: list[dict] = list(TOOL_SCHEMAS)
        if self.depth < self.cfg.max_subagent_depth:
            schemas.append(TASK_TOOL)
            if include_parallel:
                schemas.append(PARALLEL_TASK_TOOL)
        if self.mcp is not None:
            schemas.extend(self.mcp.schemas())
        builtin: list[dict] = []
        extras: list[dict] = []
        for schema in schemas:
            if schema["function"]["name"] in _BUILTIN_TOOL_NAMES:
                builtin.append(schema)
            else:
                extras.append(schema)
        return select_tool_schemas(builtin, step=step, user_text=user_text) + extras

    # ------------------------------------------------------------------ 环境感知
    def _refresh_context(self) -> None:
        try:
            self._snapshot = workspace_snapshot(self.cfg)
        except Exception:
            self._snapshot = ""
        try:
            self._memory = load_memory(self.cfg)
        except Exception:
            self._memory = ""
        try:
            self.skills = discover_skills(
                BUILTIN_SKILLS_DIR, self.cfg.workspace / "skills"
            )
            self.ctx.skills = self.skills
            self._skill_catalog = render_catalog(self.skills)
        except Exception:
            self.skills = {}
            self._skill_catalog = ""

    def _system_prompt(self) -> str:
        prompt = build_system_prompt(
            self.cfg,
            depth=self.depth,
            has_subagent=self._has_subagent,
            mcp_servers=self._mcp_server_names,
            env_snapshot=self._snapshot,
            memory=self._memory,
            skill_catalog=self._skill_catalog,
            todos=self.ctx.todos,
        )
        for name in self._preload_skills:
            skill = self.skills.get(name)
            if skill is not None:
                prompt += "\n\n" + render_skill_for_model(skill)
        return prompt

    # ------------------------------------------------------------------ 会话持久化
    def _state_dict(self) -> dict[str, Any]:
        return {
            "id": self.session_id,
            "created_at": self.created_at,
            "model": self.cfg.model,
            "base_url": self.cfg.base_url,
            "workspace": str(self.cfg.workspace),
            "turns": self.turns,
            "totals": {
                "prompt_tokens": self.total_prompt,
                "completion_tokens": self.total_completion,
            },
            "title": sess.preview_title(self.messages),
            "messages": strip_images_for_state(self.messages),
        }

    def save_state(self) -> None:
        if not self.persist:
            return
        if self.turns == 0 and len(self.messages) <= 1:
            return  # 空会话不落盘
        try:
            sess.save(self._state_dict())
        except OSError:
            pass

    def _apply_state(self, state: dict[str, Any]) -> None:
        self.session_id = state.get("id") or self.session_id
        self.created_at = state.get("created_at") or self.created_at
        self.turns = int(state.get("turns") or 0)
        totals = state.get("totals") or {}
        self.total_prompt = int(totals.get("prompt_tokens") or 0)
        self.total_completion = int(totals.get("completion_tokens") or 0)
        history = sess.repair_messages(state.get("messages") or [])
        self.messages = [self.messages[0]] + [m for m in history if m.get("role") != "system"]
        self.messages, fixed_pairs = repair_tool_pairs(self.messages)
        if fixed_pairs:
            self._log({"type": "repair_tool_pairs_on_resume"})
        # 旧会话状态里可能还存着图片 base64，恢复时替换成占位，避免又撑爆上下文
        self.messages = strip_images_for_state(self.messages)
        self.session_path = sess.transcript_path(self.session_id)
        self.last_prompt_tokens = 0

    def load_state(self, state: dict[str, Any]) -> None:
        self._apply_state(state)
        self.save_state()

    def set_model(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        """切换模型 / 接口 / 密钥，并重建 LLM 客户端（不重启进程）。"""
        if model:
            self.cfg.model = model
        if base_url:
            self.cfg.base_url = base_url.rstrip("/")
        if api_key:
            self.cfg.api_key = api_key
        self.llm = LLM(self.cfg)
        self._log(
            {
                "type": "model_changed",
                "model": self.cfg.model,
                "base_url": self.cfg.base_url,
            }
        )

    def _log(self, obj: dict[str, Any]) -> None:
        try:
            with self.session_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def reset(self) -> None:
        # 先把当前会话完整落盘（空会话不会被写），再清空内存状态。
        # 注意：清空后不要再 save_state()，否则会用空状态覆盖刚才的旧会话历史。
        self.save_state()
        self.messages = [self.messages[0]]
        self.last_answer = ""
        self.last_prompt_tokens = 0
        self._compact_watermark = 0
        self.turns = 0

    # ------------------------------------------------------------------ 上下文压缩
    def _context_pressure(self) -> int:
        if self.last_prompt_tokens:
            return self.last_prompt_tokens
        return estimate_tokens(self.messages) + schema_tokens(self.tool_schemas)

    def _context_window(self) -> int:
        return int(self.cfg.context_window or 0)

    def _context_pct(self) -> float:
        window = self._context_window()
        if not window:
            return 0.0
        return round(100.0 * self._context_pressure() / window, 1)

    @staticmethod
    def _is_context_overflow(exc: Exception) -> bool:
        text = str(exc).lower()
        return any(
            key in text
            for key in (
                "maximum context length",
                "context_length_exceeded",
                "too many tokens",
                "reduce the length",
                "context overflow",
                "context window",
            )
        )

    def _emergency_trim(self) -> bool:
        """上下文接近/超过模型窗口时，丢弃较早轮次；不够就只留最近一轮并截断内容。"""
        window = self._context_window()
        if not window:
            return False
        pressure = self._context_pressure()
        if pressure < int(window * 0.8):
            return False
        system = self.messages[0]
        body = self.messages[1:]
        original_tokens = pressure
        changed = False

        # 第一级：按 user 边界丢弃最早的对话轮次
        while len(body) > 1:
            cut = next(
                (idx for idx in range(1, len(body)) if body[idx].get("role") == "user"), None
            )
            if cut is None:
                break
            body = body[cut:]
            if estimate_tokens([system] + body) + schema_tokens(self.tool_schemas) <= window * 0.6:
                break
        if len(body) < len(self.messages) - 1:
            self.messages = [system] + body
            changed = True

        # 第二级：还是超窗 → 只留最近一轮 user，并把过长内容截断
        if estimate_tokens(self.messages) + schema_tokens(self.tool_schemas) > window * 0.8:
            body = self.messages[1:]
            last_user = next(
                (idx for idx in range(len(body) - 1, -1, -1) if body[idx].get("role") == "user"),
                None,
            )
            if last_user is not None:
                body = body[last_user:]
            budget = max(200, int(window * 0.3))
            trimmed: list[dict[str, Any]] = []
            for message in body:
                copy = dict(message)
                content = copy.get("content")
                if isinstance(content, str) and len(content) > budget:
                    copy["content"] = content[:budget] + "\n...[上下文超限，已截断]"
                trimmed.append(copy)
            self.messages = [system] + trimmed
            changed = True

        if not changed:
            return False
        self.messages, _ = repair_tool_pairs(self.messages)
        self.last_prompt_tokens = 0
        self._log({"type": "emergency_trim", "kept_messages": len(self.messages)})
        self.ui.warn(
            f"上下文接近/超过模型窗口（约 {original_tokens:,} / {window:,} tokens），"
            f"已裁剪到 {len(self.messages)} 条消息以保证请求能发出"
        )
        return True

    def compact_now(self) -> bool:
        from .compact import split_messages

        if len(self.messages) <= 4:
            self.ui.warn("消息太少，不需要压缩")
            return False
        older, _ = split_messages(self.messages, self.cfg.compact_keep)
        if not older:
            self.ui.info("当前没有更早的消息可以压缩（最近消息会保留）")
            return False
        before = len(self.messages)
        self.ui.info(f"正在压缩上下文（当前约 {self._context_pressure():,} tokens，{before} 条消息）…")
        new_messages, summary = compact_messages(
            self.llm, self.messages, self.cfg.compact_keep
        )
        if not summary:
            self.ui.warn("压缩失败，保持原样")
            return False
        self.messages = new_messages
        self.last_prompt_tokens = 0
        self._compact_watermark = len(self.messages)
        self.save_state()
        try:
            from datetime import datetime as _dt

            out_dir = self.cfg.workspace / "output" / "summaries"
            out_dir.mkdir(parents=True, exist_ok=True)
            body = (f"# 会话压缩摘要\n\n- 会话：{self.session_id}\n- 时间：{_dt.now():%Y-%m-%d %H:%M:%S}\n"
                    f"- 压缩前消息：{before} 条\n\n{summary}\n")
            (out_dir / f"session-{self.session_id}.md").write_text(body, encoding="utf-8")
            self.session_path.with_suffix(".summary.md").write_text(body, encoding="utf-8")
        except OSError:
            pass
        self._log({"type": "compact", "before": before, "after": len(self.messages)})
        self.ui.info(
            f"上下文已压缩：{before} 条 → {len(self.messages)} 条，摘要 {len(summary)} 字"
        )
        return True

    def _maybe_compact(self) -> None:
        if not self.cfg.compact_enabled:
            # 关闭了压缩也要防超窗：接近模型窗口时丢弃较早轮次，保证请求能发出去
            if self._context_window() and self._context_pct() >= 90:
                self._emergency_trim()
            return
        # 刚压缩过就等消息再长起来，避免连续反复摘要
        if len(self.messages) < self._compact_watermark + max(2, self.cfg.compact_keep):
            return
        pressure = self._context_pressure()
        if pressure < self.cfg.compact_at:
            return

        # 第一级：先裁剪旧的工具输出（便宜、不调模型、不改结构）
        pruned, changed = prune_tool_results(self.messages, keep_recent_tools=4)
        if changed:
            self.messages = pruned
            self.last_prompt_tokens = 0
            self.save_state()
            self._log({"type": "prune_tool_results", "changed": changed})
            self.ui.info(f"已裁剪 {changed} 条较早的工具输出（省 token，结构不变）")
            if self._context_window() and self._context_pct() >= 90:
                self._emergency_trim()
            return

        # 第二级：跨轮摘要（只在能安全切分时做）
        if len(self.messages) <= self.cfg.compact_keep + 2:
            self._compact_watermark = len(self.messages)
            return
        self.ui.info(f"上下文达到约 {pressure:,} tokens（阈值 {self.cfg.compact_at:,}），自动压缩…")
        try:
            self.compact_now()
        except Exception as e:
            self.ui.warn(f"自动压缩失败，继续本次对话：{type(e).__name__}: {e}")
        self._compact_watermark = len(self.messages)
        # 压缩后仍超过窗口 85% → 兜底丢弃最早轮次
        if self._context_window() and self._context_pct() >= 85:
            self._emergency_trim()

    # ------------------------------------------------------------------ 主循环
    def run_turn(self, user_input: str | list) -> str:
        # 每轮开始刷新环境，保证模型看到的是最新工作区
        self._refresh_context()
        self.messages[0]["content"] = self._system_prompt()
        self.ctx.session_id = self.session_id
        self.ctx.cancel_event = self.cancel_event
        self._tool_cache.clear()
        # 上一轮清单已全部完成 → 新任务重新开始记
        if self.ctx.todos and all(item.get("status") == "completed" for item in self.ctx.todos):
            self.ctx.todos = []

        self._turn_steps = 0
        self._turn_tool_calls = 0
        self._turn_tools = []
        self._hit_step_limit = False
        self._auto_continue_used = 0
        self._auto_advance_used = 0
        self._turn_had_tools = False
        self._end_reason = "completed"
        self.cancel_event.clear()
        import re as _re

        _text = user_input if isinstance(user_input, str) else " ".join(
            str(part.get("text", "")) for part in user_input if isinstance(part, dict)
        )
        self._parallel_allowed = bool(_re.search(
            r"并行|同时派|同时跑|同时执行|一起派|一起跑|parallel", _text, _re.IGNORECASE))
        self._turn_user_text = _text
        # v67 提速：首步只暴露核心工具；step>=2 或命中关键词时在 _run_turn_loop 里逐步扩展
        self.tool_schemas = self._build_tool_schemas(
            step=1,
            user_text=_text,
            include_parallel=(
                self._parallel_allowed and self.depth < self.cfg.max_subagent_depth
            ),
        )
        started = time.monotonic()

        user_input = self._with_multi_question_hint(user_input)
        self.audit.record(
            "turn_start",
            session=self.session_id,
            model=self.cfg.model,
            user=self.audit.preview(
                user_input if isinstance(user_input, str) else "[多模态消息]", 500
            ),
        )
        # 上一轮可能被中断（Ctrl+C/异常），历史里留下"有工具调用没结果"的残缺记录；
        # 先修复再发请求，否则服务端会 400（insufficient tool messages）。
        self.messages, fixed_pairs = repair_tool_pairs(self.messages)
        if fixed_pairs:
            self.ui.warn("检测到上次中断遗留的不完整工具调用，已自动补齐/清理历史")
            self._log({"type": "repair_tool_pairs"})
        # v67 提速：每轮请求前软裁剪旧工具输出（>24 条时只留最近 6 条全文，
        # 更早的转短摘要占位）。只替换 content、不删除/重排消息，所以
        # assistant.tool_calls 与 tool.tool_call_id 的配对不受影响。
        self.messages, trimmed_old_outputs = trim_old_tool_outputs(self.messages)
        if trimmed_old_outputs:
            self.ui.info(
                f"已软裁剪 {trimmed_old_outputs} 条较早的工具输出（保留最近 6 条全文）"
            )
            self._log(
                {"type": "trim_old_tool_outputs", "removed": trimmed_old_outputs}
            )
        self.messages.append({"role": "user", "content": user_input})
        self._log({"role": "user", "content": sanitize_for_log(user_input)})
        try:
            answer = ""
            while True:
                try:
                    answer = self._run_turn_loop()
                except LLMStreamError as exc:
                    # 网络中断且已输出部分内容：自动续写，不让用户手动说“继续”
                    if exc.partial and self._auto_continue_used < self.cfg.auto_continue:
                        self._auto_continue_used += 1
                        self.ui.warn(
                            "模型输出被网络中断，自动续写 "
                            f"{self._auto_continue_used}/{self.cfg.auto_continue}…"
                        )
                        self.messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "[自动接力] 上一次输出在网络层被中断，已输出的部分可能不完整。"
                                    "请从中断处继续写，不要重复已经输出的内容；"
                                    "长文档请分块写（write_file 首块 + append_file 追加）。"
                                ),
                            }
                        )
                        self._log({"role": "user", "content": "[自动接力] 网络中断后续写"})
                        continue
                    self._end_reason = "stream_error"
                    raise
                if self._hit_step_limit and self._auto_continue_used < self.cfg.auto_continue:
                    self._auto_continue_used += 1
                    self._hit_step_limit = False
                    self.ui.info(
                        f"⏭ 达到步数上限 {self.cfg.max_steps}，自动接力 "
                        f"{self._auto_continue_used}/{self.cfg.auto_continue}：继续未完成的工作…"
                    )
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                "[自动接力] 上一轮达到步数上限被中断。请继续完成用户当前的任务："
                                "不要重复已完成的工作，不要停下来询问是否继续；"
                                "直接继续执行，直到任务完成或确实缺少必要信息。"
                            ),
                        }
                    )
                    self._log({"role": "user", "content": "[自动接力] 继续未完成的任务"})
                    continue
                # ---- 未完成检测：模型只"说"不"做"时自动推进 ----
                if (
                    not self._hit_step_limit
                    and self._auto_advance_used < self.cfg.auto_advance
                    and self._looks_unfinished(answer)
                ):
                    self._auto_advance_used += 1
                    self.ui.warn(
                        "检测到任务可能未完成，自动推进 "
                        f"{self._auto_advance_used}/{self.cfg.auto_advance}…"
                    )
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                "[自动接力] 你上一条回复看起来还在计划/进行中，但当前已经停下。"
                                "如果任务未完成，立即继续调用工具执行；"
                                "如果已经完成，请给出明确结论和证据（做了什么、结果是什么），"
                                "不要再重复说明计划。"
                            ),
                        }
                    )
                    self._log({"role": "user", "content": "[自动推进] 继续执行未完成的任务"})
                    continue
                break
            if self._hit_step_limit:
                self._end_reason = "max_steps"
                self.ui.warn(
                    f"已达到最大步数 {self.cfg.max_steps} 且自动接力 {self._auto_continue_used} 次用完，"
                    "本轮结束。可调大 --max-steps 或 DSAGENT_MAX_STEPS。"
                )
            elif self._looks_unfinished(answer):
                self._end_reason = "unfinished"
            return answer
        finally:
            elapsed = time.monotonic() - started
            self.total_steps += self._turn_steps
            self.total_tool_calls += self._turn_tool_calls
            self.total_elapsed += elapsed
            self.last_turn_stats = {
                "steps": self._turn_steps,
                "tool_calls": self._turn_tool_calls,
                "tool_time": round(sum(t["seconds"] for t in self._turn_tools), 2),
                "elapsed": round(elapsed, 2),
                "auto_continue": self._auto_continue_used,
                "auto_advance": self._auto_advance_used,
                "end_reason": self._end_reason,
                "todos_pending": sum(
                    1 for item in self.ctx.todos if item.get("status") != "completed"
                ),
                "context_tokens": self._context_pressure(),
                "context_window": self._context_window(),
                "context_pct": self._context_pct(),
                "prompt_tokens": self.last_prompt_tokens,
                "tools": [
                    {"name": t["name"], "ok": t["ok"], "seconds": round(t["seconds"], 2)}
                    for t in self._turn_tools
                ],
            }
            self._log({"type": "turn_stats", **self.last_turn_stats})
            if self.cfg.show_stats:
                stats = self.last_turn_stats
                self.ui.stats_line(
                    f"本轮：{stats['steps']} 步 / {stats['tool_calls']} 次工具 / "
                    f"{stats['elapsed']:.1f}s / 接力 {stats['auto_continue']} 次 / "
                    f"结束：{stats.get('end_reason', 'completed')}"
                    + (
                        f" / 上下文 {stats.get('context_pct', 0):.0f}%"
                        if stats.get("context_window")
                        else ""
                    )
                )
            self.turns += 1
            self.audit.record(
                "turn_end",
                session=self.session_id,
                steps=self._turn_steps,
                tool_calls=self._turn_tool_calls,
                elapsed=round(elapsed, 2),
                end_reason=self._end_reason,
                prompt_tokens=self.last_prompt_tokens,
                context_pct=self._context_pct(),
            )
            self.audit.flush()
            # 保存前保证历史可被服务端接受（工具调用与结果配对完整），
            # 否则下次请求会 400（insufficient tool messages）。
            self.messages, fixed_pairs = repair_tool_pairs(self.messages)
            if fixed_pairs:
                self._log({"type": "repair_tool_pairs_on_save"})
            self.save_state()

    def _looks_unfinished(self, answer: str) -> bool:
        """粗判模型是否“说了不做”：短回复 + 未来时措辞/结尾冒号 + 没有完成标记。"""
        text = (answer or "").strip()
        if not text or len(text) > 300:
            return False
        if any(word in text for word in _DONE_HINTS):
            return False
        # 结尾是冒号 = 话没说完（"先 dump 看布局，再精确修偏移：" 这种）
        if text.endswith(("：", ":")):
            return True
        if not any(word in text for word in _FUTURE_HINTS):
            return False
        # 纯提问/要信息的不算（等用户回答是合理的）
        if text.endswith("？") or text.endswith("?") or "请提供" in text or "请确认" in text:
            return False
        return True

    def session_stats(self) -> dict[str, Any]:
        """会话累计运行指标（供 /stats 使用）。"""
        return {
            "turns": self.turns,
            "steps": self.total_steps,
            "tool_calls": self.total_tool_calls,
            "elapsed": round(self.total_elapsed, 1),
            "prompt_tokens": self.total_prompt,
            "completion_tokens": self.total_completion,
            "model": self.cfg.model,
            "context_window": self._context_window(),
            "context_pct": self._context_pct(),
            "last_turn": self.last_turn_stats,
        }

    _MULTI_QUESTION_HINT = (
        "[系统提醒] 你一次提了 {count} 个问题。请先在回复开头用编号复述问题清单，"
        "再逐条回答每一个问题（能查到依据的附上依据），确保没有遗漏；不要只回答第一个。"
    )

    def _with_multi_question_hint(self, user_input: str | list) -> str | list:
        """一次提多个问题时，在用户消息里追加“逐条回答”提醒。"""
        if not self.cfg.multi_question_hint:
            return user_input
        if isinstance(user_input, str):
            text = user_input
        elif isinstance(user_input, list):
            text = " ".join(
                str(part.get("text", ""))
                for part in user_input
                if isinstance(part, dict) and part.get("type") == "text"
            )
        else:
            return user_input
        count = count_questions(text)
        if count < 2:
            return user_input
        hint = self._MULTI_QUESTION_HINT.format(count=count)
        self._log({"type": "multi_question_hint", "count": count})
        if isinstance(user_input, str):
            return user_input + "\n\n" + hint
        if isinstance(user_input, list):
            return list(user_input) + [{"type": "text", "text": hint}]
        return user_input

    def _run_turn_loop(self) -> str:
        fail_streak = 0
        repeat_streak = 0
        last_signature: tuple[str, str] | None = None
        last_reminder_step = -10
        self._hit_step_limit = False

        for step in range(1, self.cfg.max_steps + 1):
            self._turn_steps += 1
            # v67 提速：按步数逐步扩展工具 schema（首步核心集 → step>=2 全量）
            self.tool_schemas = self._build_tool_schemas(
                step=self._turn_steps,
                user_text=self._turn_user_text,
                include_parallel=(
                    self._parallel_allowed
                    and self.depth < self.cfg.max_subagent_depth
                ),
            )
            if self.cancel_event.is_set():
                self._end_reason = "cancelled"
                self.ui.warn("任务已停止（用户中断）")
                return self.last_answer or "（已停止）"
            self._maybe_compact()

            final, usage = self._call_model()
            self.ui.finish()
            finish_reason = str(final.get("finish_reason") or "").lower()
            truncated = finish_reason in ("length", "max_tokens")

            raw_calls = final.get("tool_calls") or []
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": final.get("content") or None,
            }
            normalized: list[dict[str, Any]] = []
            argument_errors: dict[str, str] = {}
            truncated_call_ids: set[str] = set()
            for i, call in enumerate(raw_calls):
                call_id = call.get("id") or f"call_{self.depth}_{step}_{i}"
                # 规范化参数：模型偶尔输出带原始换行/</parameter> 的非法 JSON，
                # 原样存入历史会导致下一次请求被服务端 400 拒绝。
                canonical, arg_error = coerce_arguments(call.get("arguments") or "{}")
                normalized.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": canonical,
                        },
                    }
                )
                if arg_error:
                    argument_errors[call_id] = arg_error
                    # finish_reason=length 且参数修不好 → 这次调用十有八九被长度上限截断了
                    if truncated:
                        truncated_call_ids.add(call_id)
                    self._log(
                        {
                            "type": "arguments_repaired",
                            "tool": call["name"],
                            "error": arg_error,
                            "canonical": canonical,
                        }
                    )
                else:
                    # 原始参数是非法 JSON、修复后可用：记录一次（方便排查模型输出质量）
                    original = call.get("arguments")
                    if isinstance(original, str) and original.strip():
                        try:
                            json.loads(original)
                        except json.JSONDecodeError:
                            self._log(
                                {
                                    "type": "arguments_repaired",
                                    "tool": call["name"],
                                    "repaired": True,
                                    "canonical": canonical,
                                }
                            )
            if normalized:
                assistant_msg["tool_calls"] = normalized
                self._turn_tool_calls += len(normalized)
                self._turn_had_tools = True
            self.messages.append(assistant_msg)
            self._log(
                {
                    "role": "assistant",
                    "content": assistant_msg["content"],
                    "tool_calls": normalized or None,
                }
            )
            if truncated and raw_calls:
                # 输出被长度上限截断时，记录哪些工具调用参数不完整（供排查/回放）
                self._log(
                    {
                        "type": "truncated_tool_call",
                        "finish_reason": finish_reason,
                        "tools": [call["function"]["name"] for call in normalized],
                        "incomplete": [
                            call["function"]["name"]
                            for call in normalized
                            if call["id"] in truncated_call_ids
                        ],
                        "skipped": len(truncated_call_ids),
                        "count": len(normalized),
                    }
                )
            self.save_state()

            if not normalized:
                self.last_answer = final.get("content") or ""
                if truncated:
                    # 输出被长度上限截断：不能当成本轮完成，自动续写
                    if self._auto_advance_used < self.cfg.auto_advance:
                        self._auto_advance_used += 1
                        self.ui.warn(
                            "输出被长度限制截断，自动续写 "
                            f"{self._auto_advance_used}/{self.cfg.auto_advance}…"
                        )
                        self.messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "[自动接力] 上一次输出在长度上限处被截断。请改变策略，避免再次被截断：\n"
                                    "1) 长内容不要一次性输出，先写进文件（write_file 首块 + append_file 追加，每块 ≤2000 字）；\n"
                                    "2) 对话里只给关键结论（≤2000 字）；\n"
                                    "3) 确需继续正文时，从断点接着写，不要重复已经写过的部分。"
                                ),
                            }
                        )
                        self._log({"role": "user", "content": "[自动接力] 长度截断后续写"})
                        if usage:
                            self.ui.usage_line(
                                usage.get("prompt_tokens", 0),
                                usage.get("completion_tokens", 0),
                            )
                        continue
                    self.ui.warn(
                        "输出多次被长度上限截断（max_tokens 可能太小），本轮结束。"
                        "可调大 --max-tokens 或 DSAGENT_MAX_TOKENS。"
                    )
                    self._end_reason = "length_truncated"

                # 任务清单还有未完成项：强制继续（不依赖模型措辞）
                pending_todos = [
                    item for item in self.ctx.todos if item.get("status") != "completed"
                ]
                if pending_todos and self._auto_advance_used < self.cfg.auto_advance:
                    self._auto_advance_used += 1
                    self.ui.warn(
                        f"任务清单还有 {len(pending_todos)} 项未完成，自动推进 "
                        f"{self._auto_advance_used}/{self.cfg.auto_advance}…"
                    )
                    listing = "\n".join(f"- {item.get('task', '')}" for item in pending_todos)
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                "[自动接力] 任务清单还有未完成项，不能结束回合：\n"
                                + listing
                                + "\n请继续执行，每完成一项用 todo_write 更新状态；"
                                "全部 completed 后给最终答复（附证据）。"
                            ),
                        }
                    )
                    self._log({"role": "user", "content": "[自动接力] 任务清单未完成，继续执行"})
                    if usage:
                        self.ui.usage_line(
                            usage.get("prompt_tokens", 0),
                            usage.get("completion_tokens", 0),
                        )
                    continue
                if pending_todos:
                    self._end_reason = "todo_pending"
                if usage:
                    self.ui.usage_line(
                        usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
                    )
                return self.last_answer

            prefetched = self._prefetch_parallel(normalized, skip_ids=set(argument_errors))

            for index, call in enumerate(normalized):
                name = call["function"]["name"]
                raw_args = call["function"]["arguments"]

                if call["id"] in argument_errors:
                    # 参数彻底修不好：不执行工具，但把错误作为工具结果回灌（历史仍是合法 JSON）
                    if call["id"] in truncated_call_ids:
                        message = (
                            f"错误：{CHUNK_WRITE_HINT}。"
                            "这次工具调用参数不完整，已被跳过执行；请分块重发。"
                            f"（{argument_errors[call['id']]}）"
                        )
                    else:
                        message = (
                            "错误：工具参数不是合法 JSON，已跳过执行。"
                            f"{argument_errors[call['id']]}"
                        )
                    self.ui.tool_start(name, _short(raw_args))
                    self.ui.tool_result(False, _short(message))
                    self._log(
                        {"type": "tool_call", "name": name, "arguments": raw_args,
                         "skipped": True,
                         "truncated": call["id"] in truncated_call_ids}
                    )
                    self.messages.append(
                        {"role": "tool", "tool_call_id": call["id"], "content": message}
                    )
                    self._log(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "name": name,
                            "ok": False,
                            "content": message,
                        }
                    )
                    continue

                self.ctx.images_out = []

                if index in prefetched:
                    ok, result = prefetched[index]
                    self.ui.tool_start(name, _short(raw_args))
                    self.ui.tool_result(ok, _short(result))
                    self._log(
                        {"type": "tool_call", "name": name, "arguments": raw_args, "parallel": True}
                    )
                    self._turn_tools.append({"name": name, "ok": ok, "seconds": 0.0})
                else:
                    tool_started = time.monotonic()
                    ok, result = self._run_one_tool(name, raw_args)
                    tool_seconds = round(time.monotonic() - tool_started, 3)
                    self._turn_tools.append(
                        {"name": name, "ok": ok, "seconds": tool_seconds}
                    )
                    if self.audit.enabled:
                        try:
                            parsed_args = json.loads(raw_args) if raw_args else {}
                        except (json.JSONDecodeError, TypeError):
                            parsed_args = {"raw": str(raw_args)[:200]}
                        self.audit.record(
                            "tool_call",
                            session=self.session_id,
                            tool=name,
                            arguments=parsed_args,
                            ok=ok,
                            seconds=tool_seconds,
                            result=self.audit.preview(result, 300),
                        )
                        if ok and name in ("write_file", "append_file", "edit_file"):
                            self.audit.record(
                                "file_write",
                                session=self.session_id,
                                tool=name,
                                path=str(parsed_args.get("path", "")),
                            )
                        elif ok and name == "run_shell":
                            self.audit.record(
                                "shell_command",
                                session=self.session_id,
                                command=str(parsed_args.get("command", ""))[:1000],
                            )

                self.messages.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": result}
                )
                self._log(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": name,
                        "ok": ok,
                        "content": result,
                    }
                )
                if self.ctx.images_out:
                    self._inject_tool_images(name, self.ctx.images_out)
                    self.ctx.images_out = []

                # ---- 失败 / 重复调用检测 ----
                if ok:
                    fail_streak = 0
                else:
                    fail_streak += 1
                signature = (name, raw_args)
                if signature == last_signature:
                    repeat_streak += 1
                else:
                    repeat_streak = 1
                    last_signature = signature

            if step - last_reminder_step >= 2:
                if fail_streak >= 2:
                    self._inject_reminder(
                        "你已经连续多次工具调用失败。不要再用同样的方式重试："
                        "先分析错误原因，换参数/换路径/换思路；如果没有可行方案，直接向用户说明并询问。"
                    )
                    fail_streak = 0
                    last_reminder_step = step
                elif repeat_streak >= 2:
                    self._inject_reminder(
                        "你刚才用完全相同的参数重复调用了同一个工具。"
                        "同样的调用只会得到同样的结果，换一种做法或直接回答用户。"
                    )
                    repeat_streak = 0
                    last_reminder_step = step

            if truncated:
                incomplete_names = [
                    call["function"]["name"]
                    for call in normalized
                    if call["id"] in truncated_call_ids
                ]
                if incomplete_names and self._auto_advance_used < self.cfg.auto_advance:
                    # 被截断的工具调用已跳过：计入自动接力额度，提示分块写后重试
                    self._auto_advance_used += 1
                    self.ui.warn(
                        "工具参数被长度上限截断，自动接力 "
                        f"{self._auto_advance_used}/{self.cfg.auto_advance}…"
                    )
                    self.messages.append(
                        {
                            "role": "user",
                            "content": (
                                "[自动接力] 上一次的 "
                                + "、".join(incomplete_names)
                                + " 调用因输出被长度上限截断，参数不完整，已被跳过执行。"
                                + CHUNK_WRITE_HINT
                                + "。请重新发起调用：write_file 写首块，"
                                "后续用 append_file 追加，每块 ≤2000 字。"
                            ),
                        }
                    )
                    self._log(
                        {"role": "user", "content": "[自动接力] 工具参数被截断，分块写重试"}
                    )
                elif not incomplete_names:
                    self._inject_reminder(
                        "上一次输出在长度上限处被截断，工具参数或内容可能不完整。"
                        "请确认后重新输出完整参数；长文档分块写（每块 ≤2000 字）。"
                    )

            self.save_state()
            if usage:
                self.ui.usage_line(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))

        self._hit_step_limit = True
        if self.cfg.auto_continue <= 0:
            self.ui.warn(
                f"已达到最大步数 {self.cfg.max_steps}，本轮结束（可调大 --max-steps 或 DSAGENT_MAX_STEPS）"
            )
        return self.last_answer

    # ------------------------------------------------------------------ 模型调用
    @staticmethod
    def _is_arguments_rejection(exc: Exception) -> bool:
        """服务端因"历史里的 tool_calls 参数不合法"而返回的 400。"""
        text = str(exc).lower()
        keywords = (
            "invalid control character",
            "control character",
            "invalid json",
            "tool_calls",
            "arguments",
        )
        if any(key in text for key in keywords):
            return True
        return "400" in text or "bad request" in text

    def _repair_history_arguments(self) -> bool:
        """把历史消息里非法的 tool_calls.arguments 清洗成合法 JSON。返回是否修改过。"""
        changed = False
        for message in self.messages:
            if message.get("role") != "assistant":
                continue
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                raw = function.get("arguments")
                if not isinstance(raw, str):
                    continue
                try:
                    json.loads(raw)
                    continue
                except json.JSONDecodeError:
                    pass
                canonical, _error = coerce_arguments(raw)
                function["arguments"] = canonical
                changed = True
        if changed:
            self.save_state()
            self._log({"type": "repair_history_arguments"})
        return changed

    def _repair_history(self) -> bool:
        """修复历史里两类会让服务端 400 的问题：非法参数、tool_calls 配对缺失。"""
        changed = self._repair_history_arguments()
        self.messages, fixed_pairs = repair_tool_pairs(self.messages)
        if fixed_pairs:
            changed = True
            self._log({"type": "repair_tool_pairs"})
        return changed

    def _call_model(self) -> tuple[dict[str, Any], dict[str, int]]:
        repaired_once = False
        # v67 提速：首步通常是普通问答/规划，用 plain_answer_budget 限制 max_tokens
        # （结论先行、少啰嗦）；一旦进入工具步（step>=2）恢复 cfg.max_tokens 全量。
        # DSAGENT_NO_PLAIN_BUDGET=1 时 plain_answer_budget 会直接返回 cfg.max_tokens。
        call_max_tokens = (
            plain_answer_budget(self.cfg)
            if self._turn_steps == 1
            else self.cfg.max_tokens
        )
        while True:
            final: dict[str, Any] = {}
            try:
                for event in self.llm.stream(
                    self.messages, self.tool_schemas, max_tokens=call_max_tokens
                ):
                    etype = event["type"]
                    if etype == "text":
                        self.ui.text_stream(event["text"])
                    elif etype == "thinking":
                        self.ui.thinking_stream(event["text"])
                    elif etype == "retry":
                        self.ui.warn(event["message"])
                    elif etype == "final":
                        final = event
                break
            except openai.BadRequestError as exc:
                # 上下文超限：裁剪较早轮次后重试一次
                if self._is_context_overflow(exc) and not repaired_once:
                    repaired_once = True
                    if self._emergency_trim():
                        self.ui.warn("模型提示上下文超限，已裁剪较早对话后重试…")
                        continue
                # 模型服务拒绝：多数是历史里的工具参数含控制字符/非法 JSON。
                # 自动清洗历史后重试一次，避免会话直接失效。
                if not repaired_once and self._is_arguments_rejection(exc):
                    repaired_once = True
                    if self._repair_history():
                        self.ui.warn(
                            "模型服务拒绝了历史（工具参数/配对不完整），已自动修复并重试…"
                        )
                        continue
                raise

        usage = self.llm.last_usage or {}
        if usage:
            self.total_prompt += usage.get("prompt_tokens", 0)
            self.total_completion += usage.get("completion_tokens", 0)
            self.last_prompt_tokens = usage.get("prompt_tokens", 0)
        return final, usage

    # ------------------------------------------------------------------ 并行预取
    def _prefetch_parallel(
        self, calls: list[dict], skip_ids: set[str] | None = None
    ) -> dict[int, tuple[bool, str]]:
        if not self.cfg.parallel_reads:
            return {}
        skip_ids = skip_ids or set()
        targets: list[tuple[int, str, dict]] = []
        for index, call in enumerate(calls):
            if call.get("id") in skip_ids:
                continue
            name = call["function"]["name"]
            if name not in PARALLEL_SAFE:
                continue
            try:
                args = parse_arguments(call["function"]["arguments"])
            except ToolError:
                continue
            targets.append((index, name, args))
        if len(targets) < 2:
            return {}

        self.ui.parallel_start(len(targets))

        def work(item: tuple[int, str, dict]) -> tuple[int, tuple[bool, str]]:
            idx, tool_name, tool_args = item
            ok, output, _hit = self._execute_with_cache(tool_name, tool_args)
            return idx, (ok, output)

        results: dict[int, tuple[bool, str]] = {}
        with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
            for idx, outcome in pool.map(work, targets):
                results[idx] = outcome
        return results

    # ------------------------------------------------------------------ 工具结果缓存
    @staticmethod
    def _cache_key(name: str, args: dict) -> str:
        return name + ":" + json.dumps(args, ensure_ascii=False, sort_keys=True)

    def _execute_with_cache(self, name: str, args: dict) -> tuple[bool, str, bool]:
        """只读工具在同一轮里命中缓存；写操作执行后清空缓存。返回 (ok, 结果, 是否命中)。"""
        key = self._cache_key(name, args)
        if name in PARALLEL_SAFE and key in self._tool_cache:
            ok, cached = self._tool_cache[key]
            return ok, cached, True
        _snap_id = None
        if name in ("write_file", "edit_file", "append_file"):
            try:
                from .undo import preview_diff, snapshot

                path = str(args.get("path") or "")
                if path:
                    _preview = preview_diff(self.cfg.workspace, name, args)
                    if _preview:
                        self.ui.info(_preview)
                    _snap_id = snapshot(self.cfg.workspace, path)
            except Exception:  # noqa: BLE001
                pass
        ok, output = execute_tool(self.ctx, name, args)
        if _snap_id:
            try:
                from .undo import diff_after

                output = str(output) + diff_after(self.cfg.workspace, str(args.get("path") or ""), _snap_id)
            except Exception:  # noqa: BLE001
                pass
        if name in PARALLEL_SAFE:
            self._tool_cache[key] = (ok, output)
        else:
            # 文件/目录可能已改变，缓存失效
            self._tool_cache.clear()
        return ok, output, False

    # ------------------------------------------------------------------ 工具分发
    def _run_one_tool(self, name: str, raw_args: str) -> tuple[bool, str]:
        try:
            args = parse_arguments(raw_args)
        except ToolError as e:
            self.ui.tool_start(name, _short(raw_args))
            self.ui.tool_result(False, str(e))
            return False, f"错误：{e}"

        self.ui.tool_start(name, _short(json.dumps(args, ensure_ascii=False)))
        self._log({"type": "tool_call", "name": name, "arguments": args})

        needs_approval = name in NEEDS_APPROVAL or name.startswith("mcp__")
        if needs_approval and not (
            self.cfg.auto_approve or name in self.auto_approve_tools
        ):
            _detail = approval_detail(name, args)
            try:
                from .undo import preview_diff

                _extra = preview_diff(self.cfg.workspace, name, args)
                if _extra:
                    _detail = _detail + "\n" + _extra
            except Exception:  # noqa: BLE001
                pass
            answer = self.ui.approve(name, _detail)
            self.audit.record(
                "approval", session=self.session_id, tool=name, decision=str(answer)
            )
            if answer == "always":
                self.auto_approve_tools.add(name)
            elif answer == "no":
                self.ui.tool_result(False, "用户拒绝")
                return False, "用户拒绝了该操作。请换一种方式，或向用户说明你需要这个操作。"

        if name == "task":
            self._tool_cache.clear()
            return self._run_subagent(args)

        if name == "task_parallel":
            if not self._parallel_allowed:
                self.ui.tool_result(False, "用户未要求并行")
                return False, "错误：用户没有要求并行，请不要用 task_parallel，改用 task 串行执行。"
            self._tool_cache.clear()
            return self._run_subagents_parallel(args)

        if name.startswith("mcp__"):
            if self.mcp is None:
                self.ui.tool_result(False, "未配置 MCP")
                return False, "错误：没有配置任何 MCP 服务器"
            self._tool_cache.clear()
            ok, output = self.mcp.call(name, args)
            self.ui.tool_result(ok, _short(output))
            return ok, output

        ok, output, cached = self._execute_with_cache(name, args)
        if ok and name in _SNAPSHOT_INVALIDATING_TOOLS:
            # v67 提速：工作区内容已改变，立即失效快照缓存（不必等 5s TTL），
            # 保证下一轮 system prompt 立刻反映新文件/新目录。
            invalidate_workspace_snapshot(self.cfg.workspace)
        self.ui.tool_result(ok, _short(output) + ("（缓存命中）" if cached else ""))
        return ok, output

    def _run_subagents_parallel(self, args: dict[str, Any]) -> tuple[bool, str]:
        """用户明确要求并行时，同时跑最多 2 个子 agent；默认串行不走这里。"""
        raw = args.get("tasks")
        if not isinstance(raw, list) or not raw:
            self.ui.tool_result(False, "tasks 为空")
            return False, "错误：tasks 必须是非空数组，每项含 description 和 prompt"
        tasks = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            prompt = str(item.get("prompt") or "").strip()
            if prompt:
                tasks.append((str(item.get("description") or "子任务").strip() or "子任务", prompt))
        tasks = tasks[:6]
        if len(tasks) < 2:
            return False, "错误：并行至少需要 2 个带 prompt 的子任务；只有 1 个请用 task"
        if self.depth >= self.cfg.max_subagent_depth:
            return False, "错误：已经到达子 agent 最大层级，请自己完成"

        from concurrent.futures import ThreadPoolExecutor

        self.ui.subagent_start(self.depth + 1, "并行：" + " / ".join(d for d, _ in tasks))

        def run_one(index: int, description: str, prompt: str):
            sub = Agent(self.cfg, self.ui, mcp=self.mcp, depth=self.depth + 1, llm=self.llm)
            sub.auto_approve_tools = set(self.auto_approve_tools)
            try:
                answer = sub.run_turn(prompt)
                return index, description, True, (answer or "").strip(), sub
            except Exception as exc:  # noqa: BLE001
                return index, description, False, f"{type(exc).__name__}: {exc}", sub

        results = []
        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            futures = [pool.submit(run_one, i, d, p) for i, (d, p) in enumerate(tasks)]
            for future in futures:
                results.append(future.result())
        results.sort(key=lambda item: item[0])
        lines = [f"并行完成 {len(tasks)} 个子任务（各自写独立文件；如需合成一份，请用 merge_files 按顺序合并）："]
        for _, description, ok, answer, sub in results:
            self.total_prompt += sub.total_prompt
            self.total_completion += sub.total_completion
            self.ui.subagent_end(description, sub.total_prompt, sub.total_completion)
            mark = "✅" if ok else "❌"
            lines.append(f"- {mark}「{description}」：{answer or '（无结论）'}")
            self._log({"type": "subagent_result", "description": description,
                       "answer": answer[:2000], "parallel": True,
                       "prompt_tokens": sub.total_prompt,
                       "completion_tokens": sub.total_completion})
        self.ui.tool_result(True, "并行完成")
        return True, "\n".join(lines)

    # ------------------------------------------------------------------ 图片注入
    def _inject_tool_images(self, tool_name: str, images: list[dict]) -> None:
        parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": f"（工具 {tool_name} 返回了 {len(images)} 张图片，请直接查看图片内容）",
            }
        ]
        for image in images:
            parts.append({"type": "image_url", "image_url": {"url": image["data_url"]}})
        self.messages.append({"role": "user", "content": parts})
        self._log({"role": "user", "content": sanitize_for_log(parts)})
        self.ui.images_attached(images)
        self.save_state()

    # ------------------------------------------------------------------ 系统提醒
    def _inject_reminder(self, text: str) -> None:
        self.messages.append({"role": "user", "content": f"[系统提醒] {text}"})
        self._log({"role": "user", "content": f"[系统提醒] {text}"})
        self.ui.warn(text[:80])

    # ------------------------------------------------------------------ 子 agent
    def _run_subagent(self, args: dict[str, Any]) -> tuple[bool, str]:
        prompt = str(args.get("prompt") or "").strip()
        description = str(args.get("description") or "子任务").strip() or "子任务"
        if not prompt:
            self.ui.tool_result(False, "prompt 为空")
            return False, "错误：子 agent 的 prompt 不能为空"
        if self.depth >= self.cfg.max_subagent_depth:
            self.ui.tool_result(False, "超过子 agent 层级上限")
            return False, "错误：已经到达子 agent 最大层级，请自己完成这个任务"

        self.ui.subagent_start(self.depth + 1, description)
        sub = Agent(
            self.cfg, self.ui, mcp=self.mcp, depth=self.depth + 1, llm=self.llm
        )
        sub.auto_approve_tools = set(self.auto_approve_tools)
        try:
            answer = sub.run_turn(prompt)
        except Exception as e:
            self.ui.subagent_end(description, sub.total_prompt, sub.total_completion)
            self.ui.tool_result(False, f"子 agent 异常：{type(e).__name__}: {e}")
            return False, f"错误：子 agent 执行失败 {type(e).__name__}: {e}"

        self.total_prompt += sub.total_prompt
        self.total_completion += sub.total_completion
        self.ui.subagent_end(description, sub.total_prompt, sub.total_completion)
        self._log(
            {
                "type": "subagent_result",
                "description": description,
                "answer": answer,
                "session": str(sub.session_path),
                "prompt_tokens": sub.total_prompt,
                "completion_tokens": sub.total_completion,
            }
        )
        summary = answer.strip() or "（子 agent 没有给出文字结论）"
        return True, f"子任务「{description}」已完成。子 agent 的结论：\n\n{summary}"
