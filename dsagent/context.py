"""环境感知 + 长期记忆（AGENTS.md）。

解决的问题：通用框架"傻"在——不知道自己在哪、有什么工具、项目约定是什么、
用户偏好是什么，于是瞎猜路径、重复问、犯同样的错。

这里在每轮会话开始前，自动把工作区快照和长期记忆注入系统提示，
让模型不用问就知道环境；用 remember 工具把长期有效的约定记进 AGENTS.md。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .config import Config

MEMORY_FILE = "AGENTS.md"
MAX_SNAPSHOT_ENTRIES = 36
MAX_RECENT_FILES = 8
MAX_MEMORY_CHARS = 3000
MEMORY_ARCHIVE = "AGENTS.archive.md"
MAX_SCAN_FILES = 3000

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "dist", "build", ".next", ".sessions", ".dsagent_images", ".cache",
}


# ---------------------------------------------------------------- 长期记忆
def memory_path(cfg: Config) -> Path:
    return cfg.workspace / MEMORY_FILE


def load_memory(cfg: Config) -> str:
    p = memory_path(cfg)
    if not p.is_file():
        return ""
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-MAX_MEMORY_CHARS:]


def _memory_parts(text: str) -> tuple[list[str], list[str]]:
    """把 AGENTS.md 拆成（头部说明行, 记忆条目行）。"""
    header: list[str] = []
    entries: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- ") or stripped.startswith("-["):
            entries.append(line.rstrip())
        elif not entries:
            header.append(line.rstrip())
        else:
            entries.append(line.rstrip())
    return header, [entry for entry in entries if entry.strip()]


def _entry_key(line: str) -> str:
    import re

    return re.sub(r"^-\s*(\[[^\]]+\]\s*)?", "", line.strip())


def compact_memory(cfg: Config) -> dict[str, int]:
    """去重 + 超长时把最早的条目归档，保证 AGENTS.md 不超过上限。"""
    p = memory_path(cfg)
    result = {"removed_dup": 0, "removed_old": 0, "kept": 0, "chars": 0}
    if not p.is_file():
        return result
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return result
    header, entries = _memory_parts(text)
    seen: set[str] = set()
    unique: list[str] = []
    for line in entries:
        key = _entry_key(line)
        if key in seen:
            result["removed_dup"] += 1
            continue
        seen.add(key)
        unique.append(line)

    header_chars = len("\n".join(header)) + 1
    kept: list[str] = []
    dropped: list[str] = []
    total = header_chars
    for line in reversed(unique):
        cost = len(line) + 1
        if kept and total + cost > MAX_MEMORY_CHARS:
            dropped.append(line)
            continue
        kept.append(line)
        total += cost
    kept.reverse()
    dropped.reverse()
    result["removed_old"] = len(dropped)
    result["kept"] = len(kept)
    new_text = "\n".join(header + kept).strip() + "\n"
    result["chars"] = len(new_text)
    try:
        p.write_text(new_text, encoding="utf-8")
    except OSError:
        return result
    if dropped:
        archive = p.parent / MEMORY_ARCHIVE
        try:
            with archive.open("a", encoding="utf-8") as handle:
                if archive.stat().st_size == 0:
                    handle.write("# AGENTS.md 归档（超过上限后移出的旧记忆）\n\n")
                for line in dropped:
                    handle.write(line + "\n")
        except OSError:
            pass
    return result


def append_memory(cfg: Config, note: str) -> str:
    import re

    note = " ".join(str(note).split())
    if not note:
        raise ValueError("note 不能为空")
    # 去掉模型自己带的日期/标签前缀（包括 [2026-10-30]、[2026-XX-XX] 这类），统一由这里加日期
    note = re.sub(r"^(\[[^\]]+\]\s*)+", "", note).strip()
    if not note:
        raise ValueError("note 内容为空")

    p = memory_path(cfg)
    if not p.exists():
        p.write_text(
            "# AGENTS.md · dsagent 长期记忆\n\n"
            "> 这个文件会在每次会话开始时自动读入系统提示。\n"
            "> 记录长期有效的约定：用户偏好、项目规范、环境特殊点；不要记一次性任务细节。\n\n",
            encoding="utf-8",
        )
    # 去重：忽略已有条目的日期前缀后比较
    existing = p.read_text(encoding="utf-8", errors="replace")
    for line in existing.splitlines():
        stripped = re.sub(r"^-\s*\[[^\]]+\]\s*", "", line).strip()
        if stripped and stripped == note.strip():
            return f"这条约定已经在长期记忆里了，无需重复记录：{note}"
    with p.open("a", encoding="utf-8") as f:
        f.write(f"- [{datetime.now():%Y-%m-%d}] {note}\n")
    message = f"已写入长期记忆 {MEMORY_FILE}：{note}"
    try:
        if p.stat().st_size > MAX_MEMORY_CHARS:
            compacted = compact_memory(cfg)
            if compacted["removed_dup"] or compacted["removed_old"]:
                message += (
                    f"（记忆超过 {MAX_MEMORY_CHARS} 字：去重 {compacted['removed_dup']} 条、"
                    f"归档最早 {compacted['removed_old']} 条到 {MEMORY_ARCHIVE}）"
                )
    except OSError:
        pass
    return message


# ---------------------------------------------------------------- 环境快照
def _walk_files(workspace: Path, limit: int = MAX_SCAN_FILES):
    count = 0
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".dsagent")]
        for name in files:
            yield Path(root) / name
            count += 1
            if count >= limit:
                return


def workspace_snapshot(cfg: Config) -> str:
    ws = cfg.workspace
    lines: list[str] = []

    # 1. 顶层内容
    try:
        entries = sorted(ws.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as e:
        return f"（无法读取工作目录：{e}）"
    shown: list[str] = []
    for p in entries:
        if p.name in SKIP_DIRS or p.name.startswith(".dsagent"):
            continue
        if p.is_dir():
            try:
                child_count = sum(1 for _ in p.iterdir())
            except OSError:
                child_count = 0
            shown.append(f"{p.name}/ ({child_count} 项)")
        else:
            try:
                shown.append(f"{p.name} ({p.stat().st_size:,}B)")
            except OSError:
                shown.append(p.name)
        if len(shown) >= MAX_SNAPSHOT_ENTRIES:
            shown.append("…")
            break
    lines.append("顶层内容：" + ("  ".join(shown) if shown else "（空目录）"))

    # 2. 关键标记文件
    markers = [
        name for name in (
            MEMORY_FILE, "README.md", "requirements.txt", "pyproject.toml",
            "package.json", "mcp.json", "Makefile", "Dockerfile",
        )
        if (ws / name).is_file()
    ]
    if markers:
        lines.append("关键文件：" + ", ".join(markers))

    # 3. 本机工具链
    tool_names = ["git", "node", "npm", "java", "uv", "pwsh", "curl"]
    available = [name for name in tool_names if shutil.which(name)]
    lines.append(
        f"本机工具链：Python {sys.version.split()[0]}"
        + (", " + ", ".join(available) if available else "")
        + f"；默认 Shell：{'PowerShell' if os.name == 'nt' else 'bash'}"
    )

    # 4. Git 状态
    if (ws / ".git").exists() and shutil.which("git"):
        try:
            branch = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=ws, capture_output=True, text=True, timeout=3,
            ).stdout.strip()
            status = subprocess.run(
                ["git", "status", "--short"],
                cwd=ws, capture_output=True, text=True, timeout=3,
            ).stdout
            dirty = len([line for line in status.splitlines() if line.strip()])
            lines.append(f"Git：分支 {branch or '?'}，{dirty} 个未提交改动")
        except (OSError, subprocess.SubprocessError):
            pass

    # 5. 最近修改的文件
    recent: list[tuple[float, Path]] = []
    for path in _walk_files(ws):
        try:
            recent.append((path.stat().st_mtime, path))
        except OSError:
            continue
    if recent:
        recent.sort(key=lambda item: item[0], reverse=True)
        names = [str(p.relative_to(ws)) for _, p in recent[:MAX_RECENT_FILES]]
        lines.append("最近修改：" + ", ".join(names))
        lines.append(f"文件总数：约 {len(recent)} 个（已扫描上限 {MAX_SCAN_FILES}）")

    return "\n".join(lines)


def env_hint(cfg: Config) -> str:
    """一行环境摘要，给启动提示用。"""
    try:
        entries = len([p for p in cfg.workspace.iterdir()])
    except OSError:
        entries = 0
    memory = "有" if memory_path(cfg).is_file() else "无"
    return f"工作区 {entries} 项 · 长期记忆 {memory}"
