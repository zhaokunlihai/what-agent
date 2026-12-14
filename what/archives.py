"""压缩包读取（zip / tar / tar.gz，纯标准库）。

用于"解压前先看里面有什么"：列目录、读单个文本文件。
7z/rar 需要系统工具，这里明确提示。
"""

from __future__ import annotations

import gzip
import io
import tarfile
import zipfile
from pathlib import Path

MAX_ENTRIES = 300
MAX_READ_BYTES = 200_000
BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico",
    ".pdf", ".zip", ".7z", ".rar", ".gz", ".tar", ".exe", ".dll",
    ".pyc", ".so", ".bin", ".xlsx", ".xls", ".docx", ".doc",
    ".pptx", ".ppt", ".mp3", ".mp4", ".avi", ".wav",
}


class ArchiveError(Exception):
    """面向用户的压缩包错误（中文、可操作）。"""


def _open_archive(path: Path) -> tuple[str, object]:
    """返回 (kind, handle)；kind 为 zip / tar / gz。"""
    if zipfile.is_zipfile(path):
        return "zip", zipfile.ZipFile(path)
    if tarfile.is_tarfile(path):
        return "tar", tarfile.open(path)
    if path.suffix.lower() == ".gz":
        return "gz", gzip.open(path, "rb")
    raise ArchiveError(
        f"{path.name} 不是可识别的压缩包。支持 .zip / .tar / .tar.gz / .tgz；"
        "7z/rar 请用系统工具解开后再读（或让 agent 用 run_shell 调 7z）。"
    )


def list_archive(path: Path) -> dict:
    kind, handle = _open_archive(path)
    entries: list[dict] = []
    try:
        if kind == "zip":
            infos = handle.infolist()  # type: ignore[attr-defined]
            for info in infos:
                entries.append(
                    {
                        "name": info.filename,
                        "size": info.file_size,
                        "dir": info.is_dir(),
                    }
                )
            total = len(infos)
        elif kind == "tar":
            members = handle.getmembers()  # type: ignore[attr-defined]
            for member in members:
                entries.append(
                    {
                        "name": member.name,
                        "size": member.size,
                        "dir": member.isdir(),
                    }
                )
            total = len(members)
        else:  # gz 单文件
            name = path.name[:-3] if path.name.lower().endswith(".gz") else path.name
            handle.seek(0, io.SEEK_END)  # type: ignore[attr-defined]
            size = handle.tell()  # type: ignore[attr-defined]
            entries = [{"name": name, "size": size, "dir": False}]
            total = 1
    finally:
        handle.close()  # type: ignore[attr-defined]
    return {"kind": kind, "entries": entries, "total": total}


def format_listing(path: Path, listing: dict) -> str:
    entries = listing["entries"]
    shown = [e for e in entries if not e["dir"]][:MAX_ENTRIES]
    dirs = [e for e in entries if e["dir"]]
    lines = [
        f"# 压缩包：{path.name}（{listing['kind']}）",
        f"- 条目总数：{listing['total']}（目录 {len(dirs)} 个，文件 {listing['total'] - len(dirs)} 个）",
    ]
    if not shown:
        return "\n".join(lines) + "\n（没有文件条目）"
    lines.append("\n| 文件 | 大小 |")
    lines.append("|---|---|")
    for entry in shown:
        size = entry["size"]
        size_text = f"{size:,} B" if size < 1024 else f"{size / 1024:,.1f} KB"
        lines.append(f"| {entry['name']} | {size_text} |")
    if len(shown) < len([e for e in entries if not e["dir"]]):
        lines.append(f"\n…（只显示前 {MAX_ENTRIES} 个文件）")
    lines.append("\n用 read_archive(action='read', member='文件名') 读单个文件。")
    return "\n".join(lines)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def read_member(path: Path, member: str, max_bytes: int = MAX_READ_BYTES) -> str:
    member = (member or "").strip().lstrip("/")
    if not member:
        raise ArchiveError("请提供要读取的文件名（member），例如 read_archive(action='read', member='说明.md')")
    kind, handle = _open_archive(path)
    try:
        if kind == "zip":
            names = handle.namelist()  # type: ignore[attr-defined]
            target = _pick_member(names, member)
            info = handle.getinfo(target)  # type: ignore[attr-defined]
            if info.is_dir():
                raise ArchiveError(f"{target} 是目录，请用 action='list' 查看内容")
            with handle.open(target) as stream:  # type: ignore[attr-defined]
                data = stream.read(max_bytes + 1)
        elif kind == "tar":
            names = [m.name for m in handle.getmembers() if m.isfile()]  # type: ignore[attr-defined]
            target = _pick_member(names, member)
            member_obj = handle.getmember(target)  # type: ignore[attr-defined]
            stream = handle.extractfile(member_obj)  # type: ignore[attr-defined]
            if stream is None:
                raise ArchiveError(f"{target} 无法读取（可能是链接或特殊文件）")
            data = stream.read(max_bytes + 1)
        else:  # gz
            raw = handle.read(max_bytes + 1)  # type: ignore[attr-defined]
            data = raw
            target = path.name[:-3] if path.name.lower().endswith(".gz") else path.name
    finally:
        handle.close()  # type: ignore[attr-defined]

    truncated = len(data) > max_bytes
    data = data[:max_bytes]
    suffix = Path(target).suffix.lower()
    if suffix in BINARY_SUFFIXES or b"\x00" in data[:2048]:
        raise ArchiveError(
            f"{target} 看起来是二进制文件（{suffix or '未知类型'}），不能按文本读取。"
            "需要的话先解压，再用 read_pdf / read_office / 图片工具处理。"
        )
    text = _decode(data)
    head = f"# {path.name} :: {target}（{len(text)} 字符"
    head += f"，文件较大，只读前 {max_bytes:,} 字节）" if truncated else "）"
    return head + "\n\n" + text


def _pick_member(names: list[str], member: str) -> str:
    if member in names:
        return member
    lowered = member.lower()
    matches = [name for name in names if name.lower() == lowered]
    if matches:
        return matches[0]
    suffix_matches = [name for name in names if name.lower().endswith(lowered)]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    raise ArchiveError(
        f"压缩包里没有 {member!r}。"
        f"可选文件（前 20 个）：{', '.join(names[:20]) or '（空）'}"
    )
