"""技能（Skill）：可复用的任务说明书，按需加载。

和工具的区别：
- 工具 = 能力（读 PDF、执行命令）
- 技能 = 做法（这类任务应该按什么步骤、什么字段、什么红线去做）

目录结构：
    skills/<技能名>/SKILL.md

SKILL.md 格式：
    ---
    name: pdf-opinion-extract
    description: 一句话说清这个技能干什么
    when: 什么情况下该用它
    ---
    正文：详细步骤、字段定义、检查清单、红线

运行时会：
1. 扫描内置技能目录（项目 skills/）和工作区技能目录（<workspace>/skills/，同名覆盖）
2. 把「技能目录」（名字+一句话+适用场景）注入系统提示
3. 模型判断任务匹配时，调用 load_skill 工具读取完整正文再执行
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

BUILTIN_SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
SKILL_FILENAME = "SKILL.md"
MAX_BODY_CHARS = 12000
MAX_CATALOG_CHARS = 2500


@dataclass
class Skill:
    name: str
    description: str
    when: str
    body: str
    path: Path

    @property
    def title(self) -> str:
        return self.description or self.name


def parse_skill_text(text: str) -> tuple[dict[str, str], str]:
    """解析 frontmatter（不引入 yaml 依赖，够用就行）。"""
    if not text.lstrip().startswith("---"):
        return {}, text.strip()
    stripped = text.lstrip()
    parts = stripped.split("---", 2)
    if len(parts) < 3:
        return {}, text.strip()
    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    return meta, parts[2].strip()


def discover_skills(*roots: Path | str | None) -> dict[str, Skill]:
    """按顺序扫描技能目录，后面的同名技能覆盖前面的。"""
    found: dict[str, Skill] = {}
    for root in roots:
        if not root:
            continue
        base = Path(root)
        if not base.is_dir():
            continue
        for skill_md in sorted(base.glob(f"*/{SKILL_FILENAME}")):
            try:
                text = skill_md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            meta, body = parse_skill_text(text)
            name = meta.get("name") or skill_md.parent.name
            found[name] = Skill(
                name=name,
                description=meta.get("description", ""),
                when=meta.get("when") or meta.get("when_to_use", ""),
                body=body,
                path=skill_md,
            )
    return found


def render_catalog(skills: dict[str, Skill]) -> str:
    """给系统提示用的紧凑目录。"""
    if not skills:
        return ""
    lines = ["## 可用技能（按需加载）", ""]
    for skill in sorted(skills.values(), key=lambda s: s.name):
        line = f"- **{skill.name}** — {skill.title}"
        if skill.when:
            line += f"（适用：{skill.when}）"
        lines.append(line)
    text = "\n".join(lines)
    return text[:MAX_CATALOG_CHARS]


def load_body(skill: Skill) -> str:
    body = skill.body.strip()
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS] + "\n…（技能正文过长已截断）"
    return body


def render_skill_for_model(skill: Skill) -> str:
    return (
        f"# 已加载技能：{skill.name}\n"
        f"文件：{skill.path}\n\n"
        f"{load_body(skill)}\n\n"
        "（请严格按照以上技能说明执行；完成后按说明里的产出要求交付。）"
    )
