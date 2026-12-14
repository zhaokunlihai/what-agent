"""会话历史修复：保证 tool_calls 与 tool 结果配对。

OpenAI 兼容接口的硬性要求：
  assistant(tool_calls=[id1,id2,...]) 后面必须紧跟 id 对应的 tool 消息。
会话中断（Ctrl+C、异常、旧版本 bug）会留下"有调用没结果"或"孤儿工具结果"，
下一次请求就会被服务端 400 拒绝：insufficient tool messages following tool_calls message。
"""

from __future__ import annotations

from typing import Any

MISSING_TOOL_CONTENT = (
    "[系统] 这个工具调用没有执行完（会话中断或异常），结果未知。"
    "如果还需要这个信息，请重新调用工具。"
)


def repair_tool_pairs(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """修复 tool_calls/tool 消息配对。返回（修复后的列表, 是否改动过）。"""
    repaired: list[dict[str, Any]] = []
    changed = False
    index = 0
    while index < len(messages):
        message = messages[index]
        role = message.get("role")
        tool_calls = message.get("tool_calls") if role == "assistant" else None

        if role == "assistant" and tool_calls:
            calls = [call for call in tool_calls if isinstance(call, dict)]
            pending_ids: list[str] = []
            used_ids: set[str] = set()
            for position, call in enumerate(calls):
                call_id = call.get("id")
                if not call_id:
                    call_id = f"call_repaired_{len(repaired)}_{position}"
                    call["id"] = call_id
                    changed = True
                if call_id in used_ids:
                    # 同一消息里重复的 id：服务端会认为有歧义，改成唯一 id
                    suffix = 2
                    new_id = f"{call_id}_dup{suffix}"
                    while new_id in used_ids:
                        suffix += 1
                        new_id = f"{call_id}_dup{suffix}"
                    call["id"] = new_id
                    call_id = new_id
                    changed = True
                used_ids.add(call_id)
                pending_ids.append(call_id)
            repaired.append(message)

            # 收集紧跟在后面的 tool 消息，按 id 配对
            index += 1
            seen: dict[str, dict[str, Any]] = {}
            while index < len(messages) and messages[index].get("role") == "tool":
                tool_message = messages[index]
                tool_id = tool_message.get("tool_call_id")
                if tool_id in pending_ids and tool_id not in seen:
                    seen[tool_id] = tool_message
                else:
                    changed = True  # 孤儿/重复工具结果，丢弃
                index += 1
            for call_id in pending_ids:
                if call_id in seen:
                    repaired.append(seen[call_id])
                else:
                    repaired.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": MISSING_TOOL_CONTENT,
                        }
                    )
                    changed = True
            continue

        if role == "tool":
            # 没有对应 assistant 工具调用的孤儿结果，丢掉
            changed = True
            index += 1
            continue

        repaired.append(message)
        index += 1
    return repaired, changed
