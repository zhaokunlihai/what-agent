"""上下文压缩测试（不需要真实模型）。

用法：python tests/test_compact.py
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.compact import (  # noqa: E402
    compact_messages,
    estimate_tokens,
    prune_tool_results,
    schema_tokens,
    split_messages,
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


class FakeLLM:
    """假装模型：返回固定摘要，同时记录被摘要了什么。"""

    def __init__(self, reply: str = "- 目标：完成测试\n- 已完成：无") -> None:
        self.reply = reply
        self.calls = 0

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        self.calls += 1
        self.last_prompt = messages[-1]["content"]
        return self.reply


class BrokenLLM:
    def complete(self, *args, **kwargs):
        raise RuntimeError("模拟模型故障")


def build_history(turns: int = 10) -> list[dict]:
    messages = [{"role": "system", "content": "SYSTEM PROMPT"}]
    for i in range(turns):
        messages.append({"role": "user", "content": f"用户第 {i} 个要求：处理文件 data_{i}.txt"})
        messages.append(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"c{i}",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": f'{{"path": "data_{i}.txt"}}'},
                    }
                ],
            }
        )
        messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"文件 {i} 的内容……"})
        messages.append({"role": "assistant", "content": f"已处理第 {i} 个文件。"})
    return messages


def main() -> int:
    print("\n== 1. token 估算 ==")
    zh = estimate_tokens([{"role": "user", "content": "这是一段中文内容，大概二十个字左右"}])
    en = estimate_tokens([{"role": "user", "content": "this is a short english sentence"}])
    check("中文估算 > 0", zh > 10, f"{zh}")
    check("英文按 4 字符 ≈ 1 token", 5 <= en <= 15, f"{en}")
    check("图片按固定值计", estimate_tokens([{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}]}]) >= 800)
    check("schema 估算 > 0", schema_tokens([{"type": "function", "function": {"name": "x"}}]) > 0)

    print("\n== 2. 切分安全（不拆散 tool_calls） ==")
    history = build_history(10)
    older, kept = split_messages(history, keep_recent=8)
    check("有旧消息被切出", len(older) > 0, f"older={len(older)} kept={len(kept)}")
    check("保留部分以 system 开头", kept[0]["role"] == "system")
    check("保留部分第一条业务消息是 user", kept[1]["role"] == "user", kept[1]["role"])
    # 检查没有孤立 tool 消息
    orphan = [
        m for i, m in enumerate(kept)
        if m.get("role") == "tool"
        and not (i > 0 and kept[i - 1].get("role") == "assistant")
        and not (kept[i - 1].get("tool_calls"))
    ]
    check("没有孤立的 tool 消息", len(orphan) == 0, str(orphan)[:80])
    check("消息没丢", len(older) + len(kept) == len(history))

    print("\n== 2.5 工具输出裁剪（第一级压缩） ==")
    history6 = build_history(6)
    pruned, changed = prune_tool_results(history6, keep_recent_tools=2, max_chars=5)
    check("裁剪了较早的工具输出", changed == 4, f"changed={changed}")
    check("消息条数不变（结构安全）", len(pruned) == len(history6))
    check("最近的工具输出保留", any(
        "文件 5 的内容" in str(m.get("content")) for m in pruned if m.get("role") == "tool"
    ))
    check("裁剪处有提示", any(
        "已压缩" in str(m.get("content")) for m in pruned if m.get("role") == "tool"
    ))
    single_turn = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": "a"},
    ]
    older3, kept3 = split_messages(single_turn, 2)
    check("单轮内不做跨轮摘要", older3 == [] and len(kept3) == 3)

    print("\n== 3. 压缩 ==")
    fake = FakeLLM()
    compacted, summary = compact_messages(fake, build_history(10), keep_recent=8)
    check("调用了一次模型摘要", fake.calls == 1)
    check("返回摘要", bool(summary))
    check("消息显著变少", len(compacted) < 20, f"{len(compacted)} 条")
    check("第一条仍是 system", compacted[0]["role"] == "system")
    check("第二条是摘要", compacted[1]["role"] == "user" and "历史对话摘要" in compacted[1]["content"])
    check("第三条是确认", compacted[2]["role"] == "assistant")
    check("压缩后可估算 token 变小",
          estimate_tokens(compacted) < estimate_tokens(build_history(10)))

    print("\n== 4. 模型故障兜底 ==")
    compacted2, summary2 = compact_messages(BrokenLLM(), build_history(6), keep_recent=6)
    check("模型挂了也能压缩", bool(summary2), summary2[:40])
    check("兜底摘要来自真实内容", ("用户要求" in summary2) or ("较早对话" in summary2))

    print("\n== 5. 边界情况 ==")
    same, empty = compact_messages(fake, [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
    check("太短不压缩", empty == "" and len(same) == 2)
    _, kept2 = split_messages(history, keep_recent=999)
    check("keep_recent 过大时全保留", len(kept2) == len(history))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
