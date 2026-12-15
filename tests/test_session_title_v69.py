"""v69.1 测试：会话标题稳定性（压缩/保存/重命名都不再改变标题）。

背景 bug：Agent 每次保存都用 preview_title(当前消息) 重算标题；
上下文压缩会移除最早的用户消息，导致会话名变化、不好找。

用法：python tests/test_session_title_v69.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import webapp  # noqa: E402
from what import sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.loop import Agent  # noqa: E402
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


class FakeLLM:
    def __init__(self) -> None:
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        self.script: list[dict] = [{"content": "好的，已经处理。"}]

    def stream(self, messages, tools, max_tokens=None):
        step = self.script.pop(0) if self.script else {"content": "（脚本用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        yield {"type": "final", "content": content, "tool_calls": [], "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "- 早期对话摘要：用户做了若干任务"


def make_agent(tmp: pathlib.Path, session_state: dict | None = None) -> Agent:
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True,
                 compact_enabled=False, compact_keep=2, parallel_reads=False)
    return Agent(cfg, UI(color=False), llm=FakeLLM(), session_state=session_state)


def meta_title(session_id: str) -> str:
    meta = pathlib.Path(sess.meta_path(session_id)).read_text(encoding="utf-8")
    return json.loads(meta).get("title", "")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_title_"))
    sess.set_sessions_dir(tmp / ".sessions")
    print(f"临时工作区: {tmp}")

    print("\n== 1. 首次生成标题并落盘 ==")
    agent = make_agent(tmp)
    agent.run_turn("统计 output 目录里的所有文件，生成一份报告")
    sid = agent.session_id
    first_title = meta_title(sid)
    check("首轮生成标题", bool(first_title) and "统计 output" in first_title, first_title)
    check("Agent 内存标题同步", agent.title == first_title, agent.title)

    print("\n== 2. 压缩后标题不变（核心 bug） ==")
    # 模拟压缩后的消息视图：最早的用户消息已被摘要替换
    agent.messages = [
        {"role": "system", "content": agent.messages[0].get("content", "")},
        {"role": "user", "content": "[会话压缩摘要] 用户之前做过：文件统计任务"},
        {"role": "assistant", "content": "已压缩，继续。"},
        {"role": "user", "content": "继续补充统计"},
    ]
    agent.save_state()
    check("压缩后标题保持不变", meta_title(sid) == first_title, meta_title(sid))

    print("\n== 3. 手动重命名后，保存不覆盖 ==")
    custom = "输出目录统计（我的标题）"
    check("rename_session 成功", sess.rename_session(sid, custom) is True)
    agent.set_title(custom)
    agent.save_state()
    check("保存后仍是自定义标题", meta_title(sid) == custom, meta_title(sid))

    print("\n== 4. 压缩摘要生成（compact_now）后标题不变 ==")
    agent.messages = [
        {"role": "system", "content": agent.messages[0].get("content", "")},
        {"role": "user", "content": "第一轮内容"},
        {"role": "assistant", "content": "第一轮回答"},
        {"role": "user", "content": "第二轮内容"},
        {"role": "assistant", "content": "第二轮回答"},
        {"role": "user", "content": "第三轮内容"},
    ]
    ok = agent.compact_now()
    check("compact_now 执行成功", ok is True)
    check("压缩摘要生成后标题不变", meta_title(sid) == custom, meta_title(sid))

    print("\n== 5. 恢复会话后标题仍稳定 ==")
    state = sess.load(sid)
    agent2 = make_agent(tmp, session_state=state)
    check("恢复会话保留标题", agent2.title == custom, agent2.title)
    agent2.save_state()
    check("恢复后再保存标题不变", meta_title(sid) == custom, meta_title(sid))

    print("\n== 6. Web 重命名路由存在 ==")
    check("api_session_rename 存在", hasattr(webapp, "api_session_rename"))
    paths = {getattr(route, "path", "") for route in webapp.app.routes}
    check("会话重命名路由已注册", any("session" in p and "rename" in p for p in paths), str(sorted(paths))[:120])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())


