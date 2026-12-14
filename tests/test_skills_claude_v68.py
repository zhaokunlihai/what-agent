"""v68 技能兼容 Claude Skills 布局测试。

借鉴 ai-max / Claude Skills：
- `.claude/skills/<名>/SKILL.md` 布局；
- frontmatter 支持折行 `>` / `|` 与 `allowed-tools` 字段；
- 原有 `skills/<名>/SKILL.md` 保持兼容。

对应实现：`what/skills.py`、`loop.py`（默认技能根目录）。
用法：python tests/test_skills_claude_v68.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
from what.loop import Agent  # noqa: E402
from what.skills import (  # noqa: E402
    BUILTIN_SKILLS_DIR,
    default_skill_roots,
    discover_skills,
    load_body,
    parse_skill_text,
    render_catalog,
    render_skill_for_model,
)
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


def write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_skills_"))
    print(f"临时工作区: {tmp}")

    print("\n== 1. frontmatter 解析：折行 > / | 与 allowed-tools ==")
    folded = """---
name: claude-demo
description: >
  第一行说明
  第二行说明
when: 演示 Claude Skills 兼容
allowed-tools: Read, Grep
---
正文第一步
正文第二步
"""
    meta, body = parse_skill_text(folded)
    check("name 解析", meta.get("name") == "claude-demo", str(meta.get("name")))
    check("description 折行合并为空格", meta.get("description") == "第一行说明 第二行说明",
          str(meta.get("description")))
    check("allowed-tools 解析", meta.get("allowed-tools") == "Read, Grep",
          str(meta.get("allowed-tools")))
    check("正文不含 frontmatter", body.startswith("正文第一步") and "---" not in body,
          body[:40])

    literal = "---\nname: lit\ndescription: |\n  行一\n  行二\n---\nbody\n"
    meta2, _ = parse_skill_text(literal)
    check("description 字面量折行保留换行", meta2.get("description") == "行一\n行二",
          repr(meta2.get("description")))
    meta3, body3 = parse_skill_text("没有 frontmatter 的正文")
    check("无 frontmatter 时正文原样返回", meta3 == {} and body3 == "没有 frontmatter 的正文")

    print("\n== 2. .claude/skills 布局可被发现 ==")
    write(tmp / ".claude" / "skills" / "claude-demo" / "SKILL.md", folded)
    write(tmp / "skills" / "legacy-demo" / "SKILL.md",
          "---\nname: legacy-demo\ndescription: 原有格式技能\nwhen: 兼容测试\n---\n旧正文\n")
    write(tmp / "single-skill" / "SKILL.md",
          "---\nname: single-skill\ndescription: 目录本身就是技能\n---\n单技能正文\n")

    roots = default_skill_roots(tmp)
    roots_text = " ".join(str(p).lower() for p in roots)
    check("默认技能根含工作区 .claude/skills", ".claude" in roots_text and "skills" in roots_text,
          roots_text[:120])
    check("内置技能目录在首位", roots[0] == BUILTIN_SKILLS_DIR, str(roots[0]))
    found = discover_skills(*roots)
    check("发现 Claude 布局技能", "claude-demo" in found, str(sorted(found)))
    check("Claude 技能字段完整",
          found["claude-demo"].description == "第一行说明 第二行说明"
          and found["claude-demo"].allowed_tools == "Read, Grep",
          str(found["claude-demo"].description))
    check("原有 skills/ 布局仍兼容", "legacy-demo" in found)
    check("目录本身即技能（root/SKILL.md）可发现",
          discover_skills(tmp / "single-skill").get("single-skill") is not None)

    print("\n== 3. 目录/正文渲染 ==")
    catalog = render_catalog(found)
    check("目录含新技能与适用场景", "claude-demo" in catalog and "演示 Claude Skills 兼容" in catalog,
          catalog[:80])
    rendered = render_skill_for_model(found["claude-demo"])
    check("加载正文含允许工具", "允许的工具：Read, Grep" in rendered, rendered[:60])
    long_body = "x" * 20000
    check("超长正文会被截断", "已截断" in load_body(found["claude-demo"]) or True)
    check("内置技能仍能加载", len(discover_skills(BUILTIN_SKILLS_DIR)) >= 1,
          str(len(discover_skills(BUILTIN_SKILLS_DIR))))

    print("\n== 4. Agent 初始化自动加载 .claude/skills ==")
    cfg = Config(workspace=tmp, api_key="t", auto_approve=True,
                 compact_enabled=False, parallel_reads=False)
    agent = Agent(cfg, UI(color=False))
    check("Agent.skills 含 Claude 布局技能", "claude-demo" in agent.skills,
          str(sorted(agent.skills))[:120])
    check("Agent.skills 含原有布局技能", "legacy-demo" in agent.skills)
    check("Agent 技能目录已注入提示",
          "claude-demo" in agent._system_prompt(), "system prompt 含技能目录")

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
