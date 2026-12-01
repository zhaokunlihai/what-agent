"""上下文压缩：长会话自动/手动摘要。

思路：
- 估算 token（中文 1 char≈1 token，英文 4 char≈1 token，图片按固定值）。
- 超过阈值时，把较早的消息交给模型摘要成一段"工作笔记"，只保留：
  目标、已完成的事、关键文件路径、关键数据、未决问题、用户偏好。
- 重建消息：系统提示 + 摘要 + 回复确认 + 最近 N 条消息。
- 摘要只保留在会话状态里；完整原文仍然在 .jsonl 流水日志里，不会丢。
"""

from __future__ import annotations

import json
from typing import Any

SUMMARY_SYSTEM = """你是“工作交接文档生成器”。把一段较长的工作对话压缩成一份**详细**的交接笔记，要求：
1. 详细、具体，不要泛泛概括。以下信息必须保留：
   - 用户提出的每个明确要求、约束、偏好、口径、格式要求（最好保留原话，用引号）
   - 每个被创建/修改/读取的文件：完整路径 + 改了什么 + 关键内容
   - 执行过的命令、关键输出/报错原文
   - 所有关键数字、日期、金额、比例、行号、字段名
   - 已确认的结论及其依据；被推翻的方案及原因
   - 未完成事项、待办、下一步计划
2. 按“目标 / 已完成 / 关键事实与数据 / 文件与命令 / 未完成与下一步 / 用户偏好”分节，条目化。
3. 可以长，最多 6000 字；宁可详细，不要漏关键信息。
4. 绝对不要编造；不确定的写“待确认”。
5. 只输出笔记正文，不要解释。"""


def _text_tokens(text: str) -> float:
    cjk = 0
    for ch in text:
        code = ord(ch)
        if 0x4E00 <= code <= 0x9FFF or 0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFFEF:
            cjk += 1
    other = len(text) - cjk
    return cjk * 1.0 + other / 4.0


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0.0
    for message in messages:
        total += 6  # role / 结构开销
        content = message.get("content")
        if isinstance(content, str):
            total += _text_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    total += _text_tokens(str(part.get("text", "")))
                elif part.get("type") == "image_url":
                    total += 800
        for call in message.get("tool_calls") or []:
            total += _text_tokens(json.dumps(call, ensure_ascii=False))
    return int(total)


def schema_tokens(tool_schemas: list[dict[str, Any]]) -> int:
    if not tool_schemas:
        return 0
    return int(_text_tokens(json.dumps(tool_schemas, ensure_ascii=False)))


def split_messages(
    messages: list[dict[str, Any]], keep_recent: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """切分历史：返回 (待摘要的旧消息, 保留的 [system + 最近消息])。

    只在 **user 消息边界**切，保证保留部分从 user 开始、不把 tool_calls 和 tool 结果拆散。
    只有一轮对话时返回空（单轮内部靠 prune_tool_results 处理）。
    """
    if len(messages) <= 2:
        return [], messages
    system, body = messages[0], messages[1:]
    keep_recent = max(2, int(keep_recent))
    user_indexes = [i for i, m in enumerate(body) if m.get("role") == "user"]
    if len(user_indexes) < 2:
        return [], messages  # 只有当前这一轮，没有"更早的轮次"可摘要

    candidates = user_indexes[:-1]  # 不能把最后一轮切走
    target = max(0, len(body) - keep_recent)
    eligible = [u for u in candidates if u <= target]
    cut = max(eligible) if eligible else candidates[-1]
    if len(body) - cut < 2:
        return [], messages
    return body[:cut], [system] + body[cut:]


def prune_tool_results(
    messages: list[dict[str, Any]],
    keep_recent_tools: int = 4,
    max_chars: int = 700,
) -> tuple[list[dict[str, Any]], int]:
    """把较早的工具输出截断（不改消息结构，无需调用模型）。

    长任务里真正吃 token 的是工具输出（一次读文件/PDF 动辄上万字符），
    先裁这些比让模型重新摘要便宜得多，也不会丢结构。
    返回 (新消息列表, 被裁剪条数)。
    """
    keep_recent_tools = max(0, int(keep_recent_tools))
    tool_indexes = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indexes) <= keep_recent_tools:
        return messages, 0
    to_prune = set(tool_indexes[:-keep_recent_tools] if keep_recent_tools else tool_indexes)
    marker = "\n…[较早的工具输出已压缩"
    out: list[dict[str, Any]] = []
    changed = 0
    for index, message in enumerate(messages):
        if index in to_prune:
            content = message.get("content")
            # 已经压缩过的别再压一次（否则每次都会报 changed，永远轮不到摘要）
            if isinstance(content, str) and marker not in content and len(content) > max_chars:
                suffix = f"{marker}，原始 {len(content)} 字符；需要细节请重新调用该工具]"
                head = content[: max(50, max_chars - len(suffix))]
                out.append({**message, "content": head + suffix})
                changed += 1
                continue
        out.append(message)
    return out, changed


def _render_old(older: list[dict[str, Any]], limit_per_message: int = 2500) -> str:
    lines: list[str] = []
    for message in older:
        role = message.get("role", "?")
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = " ".join(
                str(p.get("text", "")) for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            ) or "[图片/多模态内容]"
        else:
            text = ""
        calls = message.get("tool_calls") or []
        if calls:
            names = []
            for call in calls:
                name = (call.get("function") or {}).get("name", "?")
                args = (call.get("function") or {}).get("arguments", "")
                names.append(f"{name}({str(args)[:200]})")
            text += "\n[调用工具] " + "; ".join(names)
        if text.strip():
            lines.append(f"<{role}> {text[:limit_per_message]}")
    return "\n".join(lines)


def _fallback_summary(older: list[dict[str, Any]]) -> str:
    """模型摘要失败时的兜底：抽取式摘要，保证永远能压缩。"""
    picks: list[str] = []
    for message in older[-12:]:
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            picks.append("用户要求：" + " ".join(message["content"].split())[:200])
        elif message.get("role") == "assistant" and isinstance(message.get("content"), str):
            text = " ".join(message["content"].split())
            if text:
                picks.append("进展：" + text[:200])
    return "\n".join(picks[-10:]) or "（较早对话内容已省略）"


CHUNK_CHARS = 15000
MAX_CHUNKS = 6
SUMMARY_MAX_CHARS = 12000


def _summarize(llm: Any, source: str, max_tokens: int = 4096) -> str:
    if not source.strip() or not hasattr(llm, "complete"):
        return ""
    try:
        return llm.complete(
            [
                {"role": "system", "content": SUMMARY_SYSTEM},
                {"role": "user", "content": "下面是较早的对话记录，请生成详细交接笔记：\n\n" + source},
            ],
            max_tokens=max_tokens,
            temperature=0.2,
        ).strip()
    except Exception:  # noqa: BLE001
        return ""


def _split_chunks(older: list[dict[str, Any]], chunk_chars: int = CHUNK_CHARS) -> list[list[dict[str, Any]]]:
    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    size = 0
    for message in older:
        text = _render_old([message])
        if current and size + len(text) > chunk_chars:
            chunks.append(current)
            current, size = [], 0
        current.append(message)
        size += len(text)
    if current:
        chunks.append(current)
    if len(chunks) > MAX_CHUNKS:
        merged: list[list[dict[str, Any]]] = []
        per = max(1, len(chunks) // MAX_CHUNKS + 1)
        for i in range(0, len(chunks), per):
            merged.append([m for chunk in chunks[i:i + per] for m in chunk])
        chunks = merged[:MAX_CHUNKS]
    return chunks


def compact_messages(
    llm: Any,
    messages: list[dict[str, Any]],
    keep_recent: int = 12,
) -> tuple[list[dict[str, Any]], str]:
    older, kept = split_messages(messages, keep_recent)
    if not older:
        return messages, ""

    rendered = _render_old(older)
    parts: list[str] = []
    if len(rendered) <= CHUNK_CHARS:
        parts = [_summarize(llm, rendered)]
    else:
        chunks = _split_chunks(older)
        for index, chunk in enumerate(chunks, 1):
            part = _summarize(llm, _render_old(chunk))
            if part:
                parts.append(f"## 第 {index}/{len(chunks)} 段对话\n{part}")
    summary = "\n\n".join(part for part in parts if part).strip()
    if not summary:
        summary = _fallback_summary(older)
    if len(summary) > SUMMARY_MAX_CHARS:
        summary = summary[:SUMMARY_MAX_CHARS] + "\n…（摘要过长已截断）"

    rebuilt = [
        kept[0],
        {
            "role": "user",
            "content": (
                f"[历史对话摘要 · 详细交接笔记 · 较早的 {len(older)} 条消息已压缩，分 {max(1, len(parts))} 段]\n\n"
                f"{summary}\n\n"
                "（这是详细交接笔记；如仍缺细节，可用 history_search 在历史记录里检索原文，不要凭印象编造。）"
            ),
        },
        {"role": "assistant", "content": "收到，我已了解之前的详细工作进展，继续。"},
    ] + kept[1:]
    return rebuilt, summary
