"""技能（Skill）系统测试。用法：python tests/test_skills.py"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
from what.skills import (  # noqa: E402
    BUILTIN_SKILLS_DIR,
    discover_skills,
    load_body,
    parse_skill_text,
    render_catalog,
    render_skill_for_model,
)
from what.tools import ToolContext, execute_tool  # noqa: E402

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


def write_skill(base: pathlib.Path, name: str, description: str, when: str, body: str) -> None:
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\nwhen: {when}\n---\n\n{body}\n",
        encoding="utf-8",
    )


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_skill_"))
    builtin = tmp / "builtin_skills"
    workspace = tmp / "workspace"
    workspace.mkdir()
    print(f"临时目录: {tmp}")

    print("\n== 1. frontmatter 解析 ==")
    meta, body = parse_skill_text("---\nname: demo\ndescription: 测试技能\nwhen: 测试时\n---\n\n正文内容")
    check("解析出 name", meta.get("name") == "demo", str(meta))
    check("解析出 description", meta.get("description") == "测试技能")
    check("正文正确", body == "正文内容", body)
    meta2, body2 = parse_skill_text("没有 frontmatter 的普通 markdown")
    check("无 frontmatter 时不崩", meta2 == {} and "普通 markdown" in body2)

    print("\n== 2. 发现与覆盖 ==")
    write_skill(builtin, "alpha", "内置 Alpha 技能", "内置场景", "Alpha 正文")
    write_skill(builtin, "beta", "内置 Beta 技能", "内置场景", "Beta 正文")
    write_skill(workspace / "skills", "alpha", "工作区覆盖版 Alpha", "工作区场景", "Alpha 覆盖正文")
    found = discover_skills(builtin, workspace / "skills")
    check("发现 2 个技能（同名覆盖）", len(found) == 2, str(sorted(found)))
    check("工作区版本覆盖内置", found["alpha"].description == "工作区覆盖版 Alpha")
    check("不同名技能都保留", found["beta"].description == "内置 Beta 技能")

    print("\n== 3. 内置技能目录 ==")
    real = discover_skills(BUILTIN_SKILLS_DIR)
    print(f"  内置技能: {sorted(real)}")
    check("至少 3 个内置技能", len(real) >= 3, str(len(real)))
    for name in ("pdf-opinion-extract", "ontology-design", "report-writing"):
        check(f"内置包含 {name}", name in real)
        check(f"{name} 有正文", len(real[name].body) > 100 if name in real else False)

    print("\n== 4. 目录渲染与正文 ==")
    catalog = render_catalog(found)
    check("目录含技能名", "alpha" in catalog and "beta" in catalog, catalog[:80])
    check("目录含适用场景", "适用" in catalog)
    check("正文带来源与提示", "已加载技能" in render_skill_for_model(found["beta"]))
    check("超长正文会截断", len(load_body(real["pdf-opinion-extract"])) <= 12000)

    print("\n== 5. 作为工具加载 ==")
    cfg = Config(workspace=workspace, api_key="test")
    ctx = ToolContext(cfg)
    ctx.skills = found
    ok, out = execute_tool(ctx, "list_skills", {})
    check("list_skills 可用", ok and "alpha" in out, out[:60])
    ok, out = execute_tool(ctx, "load_skill", {"name": "alpha"})
    check("load_skill 返回正文", ok and "Alpha 覆盖正文" in out, out[:60])
    ok, out = execute_tool(ctx, "load_skill", {"name": "不在"})
    check("不存在的技能有提示", (not ok) and ("可用技能" in out or "要找" in out), out[:80])

    print("\n== 6. 注入系统提示 ==")
    from what.loop import Agent
    from what.ui import UI

    cfg2 = Config(workspace=workspace, api_key="test", auto_approve=True, compact_enabled=False)
    (workspace / ".sessions").mkdir(exist_ok=True)
    agent = Agent(cfg2, UI(color=False))
    prompt = agent.messages[0]["content"]
    check("系统提示含技能目录", "可用技能" in prompt)
    check("系统提示列出了 alpha", "alpha" in prompt)
    check("Agent 上下文挂上了技能", "alpha" in agent.ctx.skills)

    print("\n== 7. 预加载技能 ==")
    agent2 = Agent(cfg2, UI(color=False), preload_skills=["alpha"])
    prompt2 = agent2.messages[0]["content"]
    check("预加载正文进入系统提示", "Alpha 覆盖正文" in prompt2)
    check("未预加载的不进正文", "Beta 正文" not in prompt2)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
