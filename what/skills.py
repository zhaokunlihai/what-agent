"""技能（Skill）：可复用的任务说明书，按需加载。

和工具的区别：
- 工具 = 能力（读 PDF、执行命令）
- 技能 = 做法（这类任务应该按什么步骤、什么字段、什么红线去做）

目录结构（v68 起兼容 Claude Skills 约定）：
    skills/<技能名>/SKILL.md                 ← 原有格式
    <workspace>/.claude/skills/<名>/SKILL.md ← Claude Code / Claude Skills 布局
    <项目根>/.claude/skills/<名>/SKILL.md

SKILL.md 格式（YAML frontmatter + 正文）：
    ---
    name: pdf-opinion-extract
    description: 一句话说清这个技能干什么（支持 > / | 折行）
    when: 什么情况下该用它
    allowed-tools: Read, Grep, Bash        # Claude Skills 字段，可选
    ---
    正文：详细步骤、字段定义、检查清单、红线

运行时会：
1. 扫描内置技能目录（项目 skills/）、工作区 skills/、工作区 .claude/skills/（同名覆盖）；
2. 把「技能目录」（名字+一句话+适用场景）注入系统提示；
3. 模型判断任务匹配时，调用 load_skill 工具读取完整正文再执行。

v68 借鉴 ai-max / Claude Skills：frontmatter 增加折行（`>`/`|`）与 `allowed-tools` 字段，
并支持 `.claude/skills` 目录布局，方便直接复用现成技能包。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

BUILTIN_SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
SKILL_FILENAME = "SKILL.md"
MAX_BODY_CHARS = 12000
MAX_CATALOG_CHARS = 2500

#: frontmatter：开头 --- 到闭合 ---，DOTALL 允许正文里出现分隔线
_FRONTMATTER_RE = re.compile(r"\A\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)\Z", re.DOTALL)


@dataclass
class Skill:
    name: str
    description: str
    when: str
    body: str
    path: Path
    allowed_tools: str = ""

    @property
    def title(self) -> str:
        return self.description or self.name


def _clean_scalar(value: str) -> str:
    return value.strip().strip('"').strip("'")


def parse_skill_text(text: str) -> tuple[dict[str, str], str]:
    """解析 frontmatter（不引入 yaml 依赖，够用就行）。

    支持：
    - 普通单行 ``key: value``；
    - 折行 ``key: >``（空格连接）与 ``key: |``（换行保留），后续缩进行并入 value；
    - 行内注释（``#`` 开头整行忽略）。
    """
    match = _FRONTMATTER_RE.match(text or "")
    if not match:
        return {}, (text or "").strip()
    meta_text, body = match.group(1), match.group(2)
    meta: dict[str, str] = {}
    current_key = ""
    current_mode = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal current_key, buffer
        if current_key:
            joiner = " " if current_mode == ">" else "\n"
            value = joiner.join(item for item in buffer if item).strip()
            if value:
                meta[current_key] = value
        current_key = ""
        buffer = []

    for raw in meta_text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if raw[:1].isspace():
            if current_key:
                buffer.append(stripped)
            continue
        key, sep, value = raw.partition(":")
        if not sep:
            continue
        flush()
        key = key.strip().lower()
        value = value.strip()
        if value in (">", "|", ">-", "|-", ">+", "|+"):
            current_key = key
            current_mode = value[0]
            buffer = []
            continue
        meta[key] = _clean_scalar(value)
        current_key = ""
        buffer = []
    flush()
    return meta, body.strip()


def discover_skills(*roots: Path | str | None) -> dict[str, Skill]:
    """按顺序扫描技能目录，后面的同名技能覆盖前面的。

    每个 root 支持两种布局：
    - ``<root>/<技能名>/SKILL.md``（原有/Claude 标准）
    - ``<root>/SKILL.md``（root 本身就是一个技能目录）
    """
    found: dict[str, Skill] = {}
    for root in roots:
        if not root:
            continue
        base = Path(root)
        if not base.is_dir():
            continue
        candidates: list[Path] = []
        try:
            candidates.extend(sorted(base.glob(f"*/{SKILL_FILENAME}")))
            direct = base / SKILL_FILENAME
            if direct.is_file():
                candidates.append(direct)
        except OSError:
            continue
        for skill_md in candidates:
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
                allowed_tools=(
                    meta.get("allowed-tools")
                    or meta.get("allowed_tools")
                    or meta.get("allowedtools")
                    or ""
                ),
            )
    return found


def default_skill_roots(workspace: Path | str | None = None) -> list[Path]:
    """v68：默认技能搜索顺序（内置 → 工作区 skills → 工作区 .claude/skills → 项目根 .claude/skills）。"""
    roots: list[Path] = [BUILTIN_SKILLS_DIR]
    if workspace:
        ws = Path(workspace)
        roots.extend([ws / "skills", ws / ".claude" / "skills"])
    project_claude = BUILTIN_SKILLS_DIR.parent / ".claude" / "skills"
    if project_claude.is_dir():
        roots.append(project_claude)
    return roots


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
    extra = f"允许的工具：{skill.allowed_tools}\n\n" if skill.allowed_tools else ""
    return (
        f"# 已加载技能：{skill.name}\n"
        f"文件：{skill.path}\n\n"
        f"{extra}"
        f"{load_body(skill)}\n\n"
        "（请严格按照以上技能说明执行；完成后按说明里的产出要求交付。）"
    )
