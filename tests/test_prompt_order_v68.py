"""v68 Prompt 分层稳定性测试（借鉴 nengyong-bot `harness/prompt.ts` / `prompt.test.ts`）。

规则（用测试锁死，防后续改动漂移）：
1. 静态前缀（身份/行为/回答排版/工具要点）**不得包含**工作区路径、时间、快照、记忆、todo
   等易变内容 —— 否则前缀缓存失效；
2. 动态尾部按固定顺序拼接：环境 → 快照 → 记忆 → 技能目录 → todo → 本轮提示；
3. 本轮提示（turnNote）只出现在动态尾部，且**不进会话历史**（请求时临时追加）；
4. 关键硬规则必须存在于静态前缀（换写法算同一条/不许原地再试/单轮预算）。

用法：python tests/test_prompt_order_v68.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.loop import Agent  # noqa: E402
from what.prompt import build_prompt_parts, build_system_prompt, static_prefix  # noqa: E402
from what.ui import UI  # noqa: E402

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


class RecordingLLM:
    """记录每次请求收到的 messages；按脚本返回工具调用/回答。"""

    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
        self.calls = 0
        self.requests: list[list[dict]] = []

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        self.requests.append([dict(m) for m in messages])
        step = self.script.pop(0) if self.script else {"content": "（脚本已用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = []
        for index, call in enumerate(step.get("tool_calls") or []):
            calls.append({
                "id": f"call_{self.calls}_{index}",
                "name": call["name"],
                "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
            })
        yield {"type": "final", "content": content, "tool_calls": calls,
               "finish_reason": "tool_calls" if calls else "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "摘要"


def make_agent(tmp: pathlib.Path, script: list[dict], llm=None) -> Agent:
    cfg = Config(workspace=tmp, api_key="t", auto_approve=True,
                 compact_enabled=False, parallel_reads=False)
    return Agent(cfg, UI(color=False), llm=llm or RecordingLLM(script))


def make_config(workspace: pathlib.Path) -> Config:
    return Config(workspace=workspace, api_key="t", auto_approve=True,
                  compact_enabled=False, parallel_reads=False)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_prompt_"))
    other = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_prompt_other_"))
    sess.set_sessions_dir(tmp / ".sessions")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 静态前缀稳定：可复现、不含易变内容 ==")
    first = static_prefix(style="summary_last")
    second = static_prefix(style="summary_last")
    check("同一入参两次输出字节一致", first == second)
    check("静态前缀不含工作区路径", str(tmp) not in first and str(other) not in first)
    check("静态前缀不含时间戳/本轮提示",
          "当前时间" not in first and "本轮提示" not in first and "本轮进度" not in first)
    cfg_a, cfg_b = make_config(tmp), make_config(other)
    static_a, dynamic_a = build_prompt_parts(cfg_a, env_snapshot="SNAP_A", memory="MEM_A")
    static_b, dynamic_b = build_prompt_parts(cfg_b, env_snapshot="SNAP_B", memory="MEM_B")
    check("不同工作区静态前缀一致（缓存友好）", static_a == static_b)
    check("易变内容只出现在动态尾部",
          str(tmp) in dynamic_a and "SNAP_A" in dynamic_a and "MEM_A" in dynamic_a)
    check("动态尾部不含另一工作区内容", str(other) not in dynamic_a)

    print("\n== 2. 动态尾部顺序固定 ==")
    static, dynamic = build_prompt_parts(
        cfg_a,
        env_snapshot="SNAP",
        memory="MEM",
        skill_catalog="## 可用技能\n- x",
        todos=[{"task": "把事做完", "status": "in_progress"}],
        turn_note="[本轮提示] 当前时间：2026-12-11 18:00:00；本轮进度：第 2/60 步",
    )
    order = [
        "## 环境",
        "## 工作区快照",
        "## 长期记忆",
        "## 可用技能",
        "## 当前任务清单",
        "## 本轮提示",
    ]
    positions = [dynamic.find(marker) for marker in order]
    check("六个动态块全部出现", all(pos >= 0 for pos in positions), str(positions))
    check("动态块顺序固定（环境→快照→记忆→技能→todo→本轮提示）",
          positions == sorted(positions), str(positions))
    check("turnNote 在动态最末尾", dynamic.rstrip().endswith("第 2/60 步")
          or dynamic.rstrip().endswith("不要继续无意义试探。"), dynamic[-60:])
    check("turnNote 不进静态前缀", "[本轮提示]" not in static)

    print("\n== 3. 硬规则存在（防止被误删/改写）==")
    tools_block = static
    for rule in ("换写法也算同一条调用", "不要靠", "单轮有预算", "收到 `[系统强制指令]` 时必须照做"):
        check(f"静态前缀含硬规则：{rule[:16]}", rule in tools_block)

    print("\n== 4. 请求里临时追加 turnNote，但不写入会话历史 ==")
    llm = RecordingLLM([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "读完了"},
    ])
    (tmp / "a.txt").write_text("hello\n", encoding="utf-8")
    agent = make_agent(tmp, [], llm=llm)
    agent.run_turn("看看 a.txt")
    check("至少发出两次请求", len(llm.requests) >= 2, str(len(llm.requests)))
    last_request = llm.requests[-1]
    check("请求末尾是本轮提示（user 角色）",
          last_request and last_request[-1].get("role") == "user"
          and "[本轮提示]" in str(last_request[-1].get("content", "")),
          str(last_request[-1])[:100] if last_request else "")
    check("请求里含本轮进度", "本轮进度" in str(last_request[-1].get("content", "")))
    history_text = json.dumps(agent.messages, ensure_ascii=False)
    check("会话历史里没有 turnNote（不落库）",
          "[本轮提示]" not in history_text and "本轮进度" not in history_text)
    system_msg = str(agent.messages[0].get("content", ""))
    check("system 消息里也没有 turnNote", "[本轮提示]" not in system_msg)
    check("system 消息仍包含环境/技能等动态内容（原有行为不变）",
          "## 环境" in system_msg and "工作目录" in system_msg)
    check("完整系统提示仍含 turnNote 能力（对外 API 兼容）",
          "TURN_NOTE_OK" in build_system_prompt(
              make_config(tmp), turn_note="TURN_NOTE_OK 当前时间：2026-12-11 18:00:00"))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
