"""v68 离线升级包 manifest（借鉴 desktop-cc-gui 的 Tauri updater：版本 + 文件哈希 + 校验）。

内网无法用 GitHub 自动更新，所以升级包交付前生成一份 ``upgrade-manifest.json``：
- 记录版本、生成时间、每个文件的 SHA256 与大小；
- 目标机解压后跑 ``verify_manifest`` 即可判断：缺文件/被改过/多出文件；
- 打包脚本可以只把 manifest 里列出的文件打进 7z（白名单），彻底避免"脏工作目录进包"。

用法（库）::

    from what.updater import build_manifest, write_manifest, verify_manifest
    write_manifest(project_root, "upgrade-manifest.json", version="v68")
    report = verify_manifest(project_root, "upgrade-manifest.json")

环境变量：``DSAGENT_UPDATE_EXCLUDES``（逗号追加排除目录，可选）。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

DEFAULT_EXCLUDE_DIRS = frozenset({
    ".git", ".venv", ".sessions", "output", "__pycache__", ".idea",
    ".pytest_cache", ".mypy_cache", "node_modules", "offline-wheels",
    "offline-wheels-addon", ".what_images",
})
DEFAULT_EXCLUDE_NAMES = frozenset({
    ".env", ".env.bak2026", "AGENTS.md", "python-path.txt", "mcp.json",
    "audit.jsonl", "dups.txt", "服务器连接指南.md",
})
MAX_MANIFEST_BYTES = 5 * 1024 * 1024


def _excludes() -> tuple[set[str], set[str]]:
    dirs = set(DEFAULT_EXCLUDE_DIRS)
    extra = (os.getenv("DSAGENT_UPDATE_EXCLUDES") or "").strip()
    if extra:
        dirs.update(item.strip() for item in extra.split(",") if item.strip())
    return dirs, set(DEFAULT_EXCLUDE_NAMES)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_files(root: Path | str, include: Iterable[str] | None = None) -> list[Path]:
    """收集升级包应包含的文件（默认排除 .env/.sessions/output 等）。"""
    base = Path(root)
    dirs, names = _excludes()
    include_set = {str(item).replace("\\", "/") for item in (include or [])}
    files: list[Path] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(base)
        rel_posix = rel.as_posix()
        if include_set and rel_posix not in include_set:
            continue
        if any(part in dirs for part in rel.parts[:-1]):
            continue
        if path.name in names or path.name.startswith("~$") or path.suffix == ".pyc":
            continue
        files.append(path)
    return files


def build_manifest(
    root: Path | str,
    *,
    version: str = "",
    include: Iterable[str] | None = None,
    files: Iterable[Path] | None = None,
) -> dict[str, Any]:
    """构造 manifest 字典（不写盘）。"""
    base = Path(root)
    targets = list(files) if files is not None else collect_files(base, include)
    entries: dict[str, dict[str, Any]] = {}
    for path in targets:
        path = Path(path)
        rel = path.relative_to(base).as_posix()
        entries[rel] = {"sha256": sha256_file(path), "size": path.stat().st_size}
    return {
        "schema": "dsagent-upgrade-manifest/1",
        "version": version or "",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "file_count": len(entries),
        "files": entries,
    }


def write_manifest(root: Path | str, out_path: Path | str, *, version: str = "") -> Path:
    manifest = build_manifest(root, version=version)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return target


def load_manifest(path: Path | str) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "files" not in data:
        raise ValueError("manifest 格式不对：缺少 files")
    return data


def verify_manifest(
    root: Path | str,
    manifest: dict[str, Any] | Path | str,
    *,
    check_extra: bool = False,
) -> dict[str, Any]:
    """校验目录与 manifest 是否一致。

    返回 ``{"ok": bool, "missing": [...], "changed": [...], "extra": [...], "checked": n}``。
    """
    base = Path(root)
    data = load_manifest(manifest) if isinstance(manifest, (str, Path)) else manifest
    entries = data.get("files") or {}
    missing: list[str] = []
    changed: list[str] = []
    checked = 0
    for rel, meta in entries.items():
        target = base / Path(rel)
        checked += 1
        if not target.is_file():
            missing.append(rel)
            continue
        expected = str(meta.get("sha256") or "")
        if expected and sha256_file(target) != expected:
            changed.append(rel)
    extra: list[str] = []
    if check_extra:
        listed = set(entries.keys())
        for path in collect_files(base):
            rel = path.relative_to(base).as_posix()
            if rel not in listed:
                extra.append(rel)
    return {
        "ok": not missing and not changed and not extra,
        "missing": missing,
        "changed": changed,
        "extra": extra,
        "checked": checked,
        "version": data.get("version", ""),
    }


def format_report(report: dict[str, Any]) -> str:
    lines = [
        f"升级包校验：{'通过 ✅' if report.get('ok') else '未通过 ❌'}",
        f"版本：{report.get('version') or '（未标注）'}；校验文件数：{report.get('checked')}",
    ]
    for key, label in (("missing", "缺失"), ("changed", "被修改"), ("extra", "多余")):
        items = report.get(key) or []
        if items:
            lines.append(f"  {label} {len(items)} 个：")
            lines.extend(f"    - {item}" for item in items[:20])
    return "\n".join(lines)
