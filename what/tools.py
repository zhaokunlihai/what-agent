"""工具集：读写文件、列目录、搜索、执行命令。

所有工具都返回 **字符串**（直接回灌给模型），出错返回以 "错误：" 开头的字符串。
"""

from __future__ import annotations

import fnmatch
import json
import os
import pathlib
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import Config

# v67.3：jsonschema 提前导入 + 校验器缓存。原来每次调用都 import + Draft7Validator(schema)，
# 首次写文件会因此多花 100ms 以上；现在只在第一次构建一次校验器。
try:
    from jsonschema import Draft7Validator as _Draft7Validator
except Exception:  # noqa: BLE001
    _Draft7Validator = None

# 追加写：文件大于该值时不再整文件读入计算字符/行数（v67.3 提速）
_APPEND_FULL_READ_MAX = 512 * 1024


SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "dist", "build", ".next", ".sessions", ".cache",
}

MAX_READ_CHARS = 60000
MAX_GREP_FILE_BYTES = 2 * 1024 * 1024

# 这些扩展名一看就不是文本，直接给友好提示（别让模型读出一堆乱码）
BINARY_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".7z", ".rar", ".gz", ".tar", ".bz2", ".xz",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff",
    ".exe", ".dll", ".so", ".pyd", ".pyc", ".class", ".jar", ".whl",
    ".mp3", ".mp4", ".avi", ".mov", ".wav",
    ".parquet", ".feather", ".pkl", ".pickle", ".db", ".sqlite",
}


def _decode_text(raw: bytes) -> tuple[str, str]:
    """文本解码：UTF-16/UTF-8 的 BOM → UTF-8 → GB18030(GBK) → 兜底替换。"""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), "utf-16"
        except (UnicodeDecodeError, UnicodeError):
            pass
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return raw.decode(encoding), encoding
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(部分字符乱码)"


def _looks_binary(p: Path, raw: bytes) -> bool:
    if p.suffix.lower() in BINARY_EXTS:
        return True
    head = raw[:8192]
    if not head:
        return False
    # 记事本"Unicode"保存的 UTF-16 文本带 BOM，不能因为有 \x00 就当二进制
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return False
    if b"\x00" in head:
        return True
    printable = sum(
        1 for byte in head
        if byte in (9, 10, 13) or 32 <= byte <= 126 or byte >= 128
    )
    return printable / len(head) < 0.75


class ToolError(Exception):
    """可预期的工具调用失败（会原样告诉模型，让它自己纠正）。"""


class ToolContext:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.workspace = cfg.workspace
        # 工具产出的、需要注入给多模态模型的图片（由主循环消费）
        self.images_out: list[dict] = []
        # 可用技能（由 Agent 在初始化时注入）
        self.skills: dict = {}
        # 任务清单（todo_write 维护；Agent 用它判断"还没干完不许结束"）
        self.todos: list[dict[str, str]] = []
        # 当前会话（history_search 用；由主循环每轮注入）
        self.session_id: str = ""
        # 当前轮的取消事件（停止时用于终止子进程）
        self.cancel_event = None
        # v68 决策卡：模型调用 ask_user 后，等问题回灌给用户（主循环消费后清空）
        self.pending_ask: dict[str, Any] | None = None

    def resolve(self, raw: str) -> Path:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = self.workspace / p
        p = p.resolve()
        if not self.cfg.allow_outside:
            try:
                p.relative_to(self.workspace)
            except ValueError:
                raise ToolError(
                    f"路径越界：{p} 不在工作目录 {self.workspace} 内。\n"
                    "处理其他盘/目录的文件有两种方式：\n"
                    "  1) 启动时加 --allow-outside（允许访问工作目录之外）\n"
                    "  2) 用 -C <目录> 把工作目录切到文件所在位置（例如 -C D:\\）"
                )
        return p

    def resolve_read(self, raw: str) -> Path:
        """读操作专用：找不到时自动在工作区里找同名/相似文件，把候选告诉模型。"""
        p = self.resolve(raw)
        if p.exists():
            return p

        target = Path(str(raw)).name.lower()
        workspace = self.workspace
        same_name: list[Path] = []
        all_names: dict[str, Path] = {}
        for candidate in _walk_workspace_files(workspace):
            name = candidate.name.lower()
            all_names.setdefault(name, candidate)
            if name == target:
                same_name.append(candidate)
        if len(same_name) == 1:
            return same_name[0].resolve()

        message = f"找不到文件：{raw}"
        if same_name:
            message += "\n同名文件（在不同目录）：\n" + "\n".join(
                f"  - {self.rel(path)}" for path in same_name[:5]
            )
        else:
            import difflib

            pool = list(all_names.keys())
            close = difflib.get_close_matches(target, pool, n=3, cutoff=0.55)
            if close:
                message += "\n你是不是要找：\n" + "\n".join(
                    f"  - {self.rel(all_names[name])}" for name in close
                )
            # 同类文件兜底：同扩展名里最近修改的几个
            suffix = Path(target).suffix
            if suffix:
                recent = sorted(
                    (path for name, path in all_names.items() if name.endswith(suffix)),
                    key=lambda path: path.stat().st_mtime if path.exists() else 0,
                    reverse=True,
                )[:3]
                if recent:
                    message += f"\n最近的 {suffix} 文件：\n" + "\n".join(
                        f"  - {self.rel(path)}" for path in recent
                    )
        message += "\n请用上面的相对路径重新调用工具。"
        raise ToolError(message)

    def rel(self, p: Path) -> str:
        try:
            return str(p.relative_to(self.workspace))
        except ValueError:
            return str(p)


def _walk_workspace_files(workspace: Path, limit: int = 3000):
    """有上限地遍历工作区文件（模糊查找用，避免大目录扫太慢）。"""
    count = 0
    for root, dirs, files in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield Path(root) / name
            count += 1
            if count >= limit:
                return


def _is_skipped(p: Path, base: Path) -> bool:
    try:
        parts = p.relative_to(base).parts
    except ValueError:
        parts = p.parts
    return any(part in SKIP_DIRS for part in parts)


TODO_STATUSES = ("pending", "in_progress", "completed")


# ============================== 工具实现 ==============================

def tool_todo_write(ctx: ToolContext, todos: list) -> str:
    """更新任务清单（计划/进度）。全部 completed 才能结束回合。"""
    if not isinstance(todos, list) or not todos:
        raise ToolError(
            'todos 必须是非空数组，每项形如 {"task": "要做的事", "status": "pending"}'
        )
    if len(todos) > 20:
        raise ToolError("任务清单最多 20 项，请合并或拆分")
    normalized: list[dict[str, str]] = []
    for index, item in enumerate(todos, start=1):
        if isinstance(item, str):
            task, status = item.strip(), "pending"
        elif isinstance(item, dict):
            task = str(item.get("task") or item.get("title") or "").strip()
            raw_status = str(item.get("status") or "pending").strip().lower()
            status = {"done": "completed", "完成": "completed", "进行中": "in_progress"}.get(
                raw_status, raw_status
            )
        else:
            raise ToolError(f"第 {index} 项必须是字符串或对象，收到 {type(item).__name__}")
        if not task:
            raise ToolError(f"第 {index} 项缺少 task")
        if status not in TODO_STATUSES:
            raise ToolError(
                f"第 {index} 项 status 不合法：{status!r}（只能是 pending / in_progress / completed）"
            )
        normalized.append({"task": task, "status": status})
    ctx.todos = normalized

    done = sum(1 for item in normalized if item["status"] == "completed")
    pending = len(normalized) - done
    marks = {"completed": "✓", "in_progress": "▸"}
    lines = [f"# 任务清单（{done}/{len(normalized)} 完成）"]
    for item in normalized:
        lines.append(f"- {marks.get(item['status'], '○')} {item['task']}")
    if pending:
        lines.append(f"还有 {pending} 项未完成：继续执行，不要结束回合。")
    else:
        lines.append("全部完成。结束前请用工具验证关键结果，并在最终回答里给出证据。")
    return "\n".join(lines)

_CODE_OUTLINE_LIMIT = 80


def _file_outline(name: str, lines: list[str]) -> list[str]:
    """给大文件生成结构索引（Python: class/def；Markdown: 标题；CSV: 表头；其他: 前几行）。"""
    suffix = Path(name).suffix.lower()
    items: list[str] = []
    if suffix in (".py", ".pyw"):
        top_level = re.compile(r"^(?:class\s+\w+|async\s+def\s+\w+|def\s+\w+)")
        method = re.compile(r"^(\s{4})(?:async\s+def\s+\w+|def\s+\w+)")
        for index, line in enumerate(lines, start=1):
            if top_level.match(line):
                items.append(f"- L{index}: {line.strip()[:100]}")
            elif method.match(line):
                items.append(f"- L{index}:     {line.strip()[:90]}")
            if len(items) >= _CODE_OUTLINE_LIMIT:
                break
    elif suffix in (".md", ".markdown", ".rst"):
        for index, line in enumerate(lines, start=1):
            if re.match(r"^#{1,3}\s+\S", line):
                items.append(f"- L{index}: {line.strip()[:100]}")
            if len(items) >= _CODE_OUTLINE_LIMIT:
                break
    elif suffix in (".csv", ".tsv"):
        if lines:
            items.append(f"- 表头：{lines[0].strip()[:200]}")
            items.append(f"- 数据行数：约 {max(0, len(lines) - 1)}")
    elif suffix == ".json":
        for index, line in enumerate(lines[:5], start=1):
            if line.strip():
                items.append(f"- L{index}: {line.strip()[:100]}")
    if not items:
        for index, line in enumerate(lines, start=1):
            if line.strip():
                items.append(f"- L{index}: {line.strip()[:100]}")
            if len(items) >= 5:
                break
    return items


def _numbered_lines(chunk: list[str], start: int) -> list[str]:
    width = len(str(start + len(chunk)))
    return [f"{i:>{width}}| {line}" for i, line in enumerate(chunk, start=start)]


def tool_read_file(ctx: ToolContext, path: str, offset: int = 0, limit: int = 0) -> str:
    """读文本文件。大文件自动给：结构索引 + 第一段 + 下一段 offset（分段读，省 token）。"""
    p = ctx.resolve_read(path)
    if p.is_dir():
        raise ToolError(f"这是一个目录，请用 list_files：{p}")
    raw = p.read_bytes()
    if _looks_binary(p, raw):
        raise ToolError(
            f"{p.name} 是二进制文件，read_file 只能读文本。"
            "PDF / Word / Excel / 图片请用专用的解析工具，"
            "或者让用户以图片方式提供（-i / @路径）。"
        )
    text, encoding = _decode_text(raw)
    lines = text.splitlines()
    if not lines:
        return f"# {ctx.rel(p)}（空文件）"
    total = len(lines)
    enc_note = "" if encoding.startswith("utf-8") else f"，编码 {encoding}"
    chunk_lines = max(20, min(int(ctx.cfg.read_chunk_lines or 300), 800))
    large = total > int(ctx.cfg.read_large_lines or 500) or len(raw) > 200_000
    explicit = int(offset or 0) > 0

    if not explicit and large:
        out = [
            f"# {ctx.rel(p)}（大文件，共 {total} 行 / {len(raw):,} 字节{enc_note}）",
            "大文件分段读：先给结构索引 + 第一段，要细节用 offset/limit 继续。",
            "",
            "## 结构索引",
        ]
        out.extend(_file_outline(p.name, lines) or ["- （未识别到明显结构）"])
        first = min(chunk_lines, total)
        out.append("")
        out.append(f"## 第一段（第 1-{first} 行）")
        out.extend(_numbered_lines(lines[:first], 1))
        if first < total:
            rel = json.dumps(ctx.rel(p), ensure_ascii=False)
            out.append("")
            out.append(f"下一段：read_file(path={rel}, offset={first + 1}, limit={chunk_lines})")
        result = "\n".join(out)
        if len(result) > MAX_READ_CHARS:
            result = result[:MAX_READ_CHARS] + "\n...（输出已截断，用 offset/limit 继续读）"
        return result

    start = max(1, int(offset or 1))
    if start > total:
        return (
            f"# {ctx.rel(p)} 共 {total} 行：起始行 {start} 超过文件末尾。"
            "用 offset=1 从头读，或按上面的下一段提示继续。"
        )
    size = int(limit or 0) or (chunk_lines if large else 2000)
    size = max(1, min(size, 2000))
    chunk = lines[start - 1 : start - 1 + size]
    out = [f"# {ctx.rel(p)}  共 {total} 行，显示 {start}-{start + len(chunk) - 1} 行{enc_note}"]
    out.extend(_numbered_lines(chunk, start))
    if start + len(chunk) - 1 < total:
        rel = json.dumps(ctx.rel(p), ensure_ascii=False)
        out.append(f"下一段：read_file(path={rel}, offset={start + len(chunk)}, limit={size})")
    result = "\n".join(out)
    if len(result) > MAX_READ_CHARS:
        result = result[:MAX_READ_CHARS] + "\n...（输出已截断，用 offset/limit 继续读）"
    return result


def tool_write_file(ctx: ToolContext, path: str, content: str) -> str:
    p = ctx.resolve(path)
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = content if isinstance(content, str) else str(content)
    p.write_text(data, encoding="utf-8")
    n_lines = data.count("\n") + (0 if data.endswith("\n") or not data else 1)
    return f"{'覆盖' if existed else '新建'} {ctx.rel(p)}（{len(data)} 字符，{n_lines} 行）"


def tool_append_file(ctx: ToolContext, path: str, content: str) -> str:
    """在文件末尾追加内容（不存在则新建）。长文档分块写用。

    v67.3 提速：大文件（>512KB）不再把整个文件读进内存算字符/行数——
    只 stat 拿大小、只数追加块的字符/行数，末尾报告"文件现约 X KB"。
    """
    p = ctx.resolve(path)
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = content if isinstance(content, str) else str(content)
    size_before = p.stat().st_size if existed else 0
    if existed and size_before > _APPEND_FULL_READ_MAX:
        try:
            tail = p.read_bytes()[-1:]
        except OSError:
            tail = b""
        prefix = "\n" if tail and tail != b"\n" else ""
        with p.open("a", encoding="utf-8") as handle:
            handle.write(prefix + data)
        new_size = p.stat().st_size
        added_lines = data.count("\n") + (0 if data.endswith("\n") or not data else 1)
        return (
            f"追加到 {ctx.rel(p)}（新增 {len(data)} 字符 / {added_lines} 行，"
            f"文件现约 {new_size / 1024:.0f} KB）"
        )
    old = p.read_text(encoding="utf-8", errors="replace") if existed else ""
    prefix = "\n" if old and not old.endswith("\n") else ""
    with p.open("a", encoding="utf-8") as handle:
        handle.write(prefix + data)
    new_text = old + prefix + data
    n_lines = new_text.count("\n") + (0 if new_text.endswith("\n") or not new_text else 1)
    return (
        f"{'追加到' if existed else '新建'} {ctx.rel(p)}"
        f"（新增 {len(data)} 字符，共 {len(new_text)} 字符 / {n_lines} 行）"
    )


def tool_edit_file(
    ctx: ToolContext,
    path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
) -> str:
    p = ctx.resolve(path)
    if not p.exists():
        raise ToolError(f"文件不存在：{p}（新建文件请用 write_file）")
    text = p.read_text(encoding="utf-8", errors="replace")
    if old_string == "":
        raise ToolError("old_string 不能为空")
    count = text.count(old_string)
    if count == 0:
        raise ToolError(
            "old_string 在文件中没有找到。请先用 read_file 确认原文（注意缩进和空白必须完全一致）。"
        )
    if count > 1 and not replace_all:
        raise ToolError(
            f"old_string 在文件中出现了 {count} 次，无法确定改哪一处。"
            "请提供更长的、唯一的上下文片段；或者传 replace_all=true 全部替换。"
        )
    new_text = text.replace(old_string, new_string) if replace_all else text.replace(old_string, new_string, 1)
    p.write_text(new_text, encoding="utf-8")
    delta = len(new_text) - len(text)
    return f"已修改 {ctx.rel(p)}，替换 {count if replace_all else 1} 处（字符数变化 {delta:+d}）"


def tool_list_files(
    ctx: ToolContext,
    path: str = ".",
    pattern: str = "**/*",
    max_results: int = 200,
) -> str:
    base = ctx.resolve_read(path)
    if base.is_file():
        return f"[F] {base.stat().st_size:>10,} B  {ctx.rel(base)}"
    if not base.exists():
        raise ToolError(f"路径不存在：{base}")
    max_results = max(1, min(int(max_results), 1000))
    entries: list[str] = []
    try:
        iterator = base.glob(pattern)
        for p in iterator:
            if _is_skipped(p, base):
                continue
            if p.is_dir():
                entries.append(f"[D] {'':>10}  {ctx.rel(p)}/")
            else:
                try:
                    size = p.stat().st_size
                except OSError:
                    size = 0
                entries.append(f"[F] {size:>10,} B  {ctx.rel(p)}")
            if len(entries) >= max_results:
                break
    except OSError as e:
        raise ToolError(f"遍历目录失败：{e}")
    if not entries:
        return f"目录 {ctx.rel(base)} 下没有匹配 {pattern!r} 的文件"
    head = f"# {ctx.rel(base)}  匹配 {pattern!r}（最多显示 {max_results} 条）"
    tail = "\n...（已截断）" if len(entries) >= max_results else ""
    return head + "\n" + "\n".join(entries) + tail


def tool_grep(
    ctx: ToolContext,
    pattern: str,
    path: str = ".",
    include: str = "*",
    max_results: int = 80,
    ignore_case: bool = False,
) -> str:
    base = ctx.resolve_read(path)
    if not base.exists():
        raise ToolError(f"路径不存在：{base}")
    try:
        flags = re.IGNORECASE if ignore_case else 0
        rx = re.compile(pattern, flags)
    except re.error as e:
        raise ToolError(f"正则表达式无效：{e}")
    max_results = max(1, min(int(max_results), 500))
    files = [base] if base.is_file() else list(base.rglob(include))
    hits: list[str] = []
    scanned = 0
    for f in files:
        if not f.is_file() or _is_skipped(f, base if base.is_dir() else base.parent):
            continue
        try:
            if f.stat().st_size > MAX_GREP_FILE_BYTES:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        for lineno, line in enumerate(text.splitlines(), start=1):
            if rx.search(line):
                hits.append(f"{ctx.rel(f)}:{lineno}: {line.strip()[:300]}")
                if len(hits) >= max_results:
                    break
        if len(hits) >= max_results:
            break
    if not hits:
        return f"没有匹配（扫描 {scanned} 个文件，模式 {pattern!r}）"
    tail = "\n...（结果已截断）" if len(hits) >= max_results else ""
    return f"# 匹配 {len(hits)} 条（扫描 {scanned} 个文件）\n" + "\n".join(hits) + tail


def tool_read_image(ctx: ToolContext, path: str, max_images: int = 4) -> str:
    """读取本地图片（截图/扫描件/照片）并注入给多模态模型直接查看。"""
    from .images import ImageError, encode_image

    raw = str(path or "").strip()
    if not raw:
        raise ToolError("缺少图片路径")
    items = [item.strip() for item in re.split(r"[,;，；\n]", raw) if item.strip()]
    if not items:
        raise ToolError("缺少图片路径")
    limit = max(1, min(4, int(max_images or 4)))
    attached: list[str] = []
    errors: list[str] = []
    for item in items[:limit]:
        p = ctx.resolve_read(item)
        if not p.is_file():
            errors.append(f"{item}（不存在）")
            continue
        try:
            encoded = encode_image(p, ctx.workspace)
        except ImageError as exc:
            errors.append(f"{item}（{exc}）")
            continue
        ctx.images_out.append(encoded)
        attached.append(ctx.rel(p))
    if not attached:
        raise ToolError("没有可读取的图片：" + "；".join(errors or items))
    lines = [f"# 已附上 {len(attached)} 张图片，请直接查看图片内容", ""]
    lines.extend(f"- {name}" for name in attached)
    if errors:
        lines.append("未附加：" + "；".join(errors))
    lines.append("")
    lines.append("请根据图片里的文字/表格/数字回答，不要凭文件名猜测。")
    return "\n".join(lines)


_OCR_ENGINE = None
_OCR_LOCK = threading.Lock()


def _ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        with _OCR_LOCK:
            if _OCR_ENGINE is None:
                try:
                    import rapidocr_onnxruntime
                    from rapidocr_onnxruntime import RapidOCR
                except ImportError as exc:  # pragma: no cover - 可选依赖
                    raise ToolError(
                        "没有安装离线 OCR（rapidocr-onnxruntime）。"
                        "请安装：python -m pip install rapidocr-onnxruntime"
                    ) from exc
                models_dir = pathlib.Path(rapidocr_onnxruntime.__file__).resolve().parent / "models"
                required = (
                    "ch_PP-OCRv4_det_infer.onnx",
                    "ch_PP-OCRv4_rec_infer.onnx",
                    "ch_ppocr_mobile_v2.0_cls_infer.onnx",
                )
                missing = [name for name in required if not (models_dir / name).is_file()]
                if missing:
                    raise ToolError(
                        "离线 OCR 模型缺失：" + "、".join(missing)
                        + f"（应位于 {models_dir}）。"
                        "请不要让程序联网下载：用离线轮子重装 rapidocr-onnxruntime==1.4.4，"
                        "或把 models 目录补齐后重试。"
                    )
                _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _ocr_one(source) -> str:
    engine = _ocr_engine()
    result, _elapsed = engine(source)
    lines = []
    for item in result or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            text = str(item[1]).strip()
            if text:
                lines.append(text)
    return "\n".join(lines)


def tool_ocr(ctx: ToolContext, path: str, pages: str = "all",
             output: str = "", max_files: int = 10) -> str:
    """离线 OCR：扫描件图片/PDF/整个文件夹 → 文字（rapidocr，本地 CPU）。"""
    source = ctx.resolve_read(path)
    if not source.exists():
        raise ToolError(f"文件或目录不存在：{path}")
    image_suffixes = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}

    def ocr_pdf(pdf_path: Path, selected: str) -> str:
        import fitz

        doc = fitz.open(str(pdf_path))
        try:
            page_numbers = _parse_page_list(selected, doc.page_count)
            chunks = []
            for number in page_numbers:
                page = doc[number - 1]
                pix = page.get_pixmap(dpi=150)
                text = _ocr_one(pix.tobytes("png"))
                chunks.append(f"## 第 {number} 页\n\n{text or '（本页未识别到文字）'}")
            return "\n\n".join(chunks)
        finally:
            doc.close()

    if source.is_dir():
        files = [item for item in sorted(source.iterdir())
                 if item.is_file() and (item.suffix.lower() in image_suffixes or item.suffix.lower() == ".pdf")]
        files = files[: max(1, min(int(max_files), 50))]
        if not files:
            raise ToolError("目录里没有可 OCR 的图片/PDF")
        out_dir = ctx.workspace / "output" / "ocr"
        out_dir.mkdir(parents=True, exist_ok=True)
        lines = [f"# 批量 OCR：{len(files)} 个文件"]
        for item in files:
            text = ocr_pdf(item, "all") if item.suffix.lower() == ".pdf" else _ocr_one(str(item))
            target = out_dir / (item.stem + ".md")
            target.write_text(f"# OCR：{item.name}\n\n{text}\n", encoding="utf-8")
            preview = text.replace("\n", " ")[:80]
            lines.append(f"- {item.name}：{len(text)} 字 → {target.relative_to(ctx.workspace)}  「{preview}」")
        return "\n".join(lines)

    suffix = source.suffix.lower()
    if suffix == ".pdf":
        text = ocr_pdf(source, pages)
    elif suffix in image_suffixes:
        text = _ocr_one(str(source))
    else:
        raise ToolError("ocr 只支持图片（png/jpg/bmp/tif/webp）和 PDF")

    if output:
        out = ctx.resolve(output)
    else:
        out = ctx.workspace / "output" / "ocr" / (source.stem + ".md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"# OCR：{source.name}\n\n{text}\n", encoding="utf-8")
    try:
        shown = out.relative_to(ctx.workspace)
    except ValueError:
        shown = out
    preview = text[:1200] + ("\n…（已截断，完整内容在文件）" if len(text) > 1200 else "")
    return f"# OCR 完成：{source.name}（{len(text)} 字）\n已保存：{shown}\n\n{preview}"


def tool_read_pdf(
    ctx: ToolContext,
    path: str,
    pages: str = "all",
    mode: str = "auto",
    max_images: int = 4,
) -> str:
    """读 PDF：抽文本层；扫描件/图片页整页渲染成图片，注入给多模态模型直接看。"""
    from .images import ImageError, encode_image
    from .pdf import PdfError, extract_pdf

    p = ctx.resolve_read(path)
    if not p.is_file():
        raise ToolError(f"文件不存在：{p}")
    try:
        result = extract_pdf(
            p,
            pages_spec=pages,
            mode=mode,
            max_images=max_images,
            cache_dir=ctx.workspace / ".what_images",
        )
    except PdfError as e:
        raise ToolError(str(e))
    except Exception as e:  # noqa: BLE001 - 加密/损坏等底层异常转成中文提示
        text = str(e).lower()
        if "encrypt" in text or "password" in text or "closed or encrypted" in text:
            raise ToolError(
                "这个 PDF 已加密/受密码保护，读不了。"
                "请先用 PDF 工具解密，或另存为无密码版本后再读。"
            ) from e
        raise ToolError(f"解析 PDF 失败：{type(e).__name__}: {e}") from e

    attached: list[str] = []
    for img in result["images"]:
        try:
            encoded = encode_image(img, ctx.workspace)
        except ImageError:
            continue
        encoded["source"] = f"PDF 第 {result['page_count']} 页渲染"
        ctx.images_out.append(encoded)
        attached.append(img.name)

    header = (
        f"# {ctx.rel(p)}  共 {result['page_count']} 页，本次读取第 "
        + "、".join(str(x) for x in result["pages"])
        + " 页"
    )
    if attached:
        header += f"\n（已附上 {len(attached)} 张页面图片，你可以直接查看图片里的文字/表格/图表）"
    if result.get("notes"):
        header += "\n提示：" + "；".join(result["notes"])

    body = result["text"]
    if len(body) > MAX_READ_CHARS:
        body = body[:MAX_READ_CHARS] + "\n...（文本已截断，可用 pages 参数分段读）"
    return header + "\n\n" + body


def tool_load_skill(ctx: ToolContext, name: str) -> str:
    """加载技能的完整说明书。"""
    from .skills import render_skill_for_model

    skills = getattr(ctx, "skills", {}) or {}
    if not skills:
        raise ToolError("当前没有任何可用技能（skills/ 目录为空）")
    key = str(name or "").strip()
    skill = skills.get(key)
    if skill is None:
        # 允许大小写/下划线宽松匹配
        for candidate in skills:
            if candidate.lower().replace("-", "_") == key.lower().replace("-", "_"):
                skill = skills[candidate]
                break
    if skill is None:
        import difflib

        close = difflib.get_close_matches(key, list(skills), n=3, cutoff=0.5)
        hint = ("\n你是不是要找：" + "、".join(close)) if close else ""
        raise ToolError(
            f"没有名为 {key!r} 的技能。可用技能：{'、'.join(sorted(skills))}{hint}"
        )
    return render_skill_for_model(skill)


def tool_list_skills(ctx: ToolContext) -> str:
    skills = getattr(ctx, "skills", {}) or {}
    if not skills:
        return "当前没有可用技能。可以在 skills/<名字>/SKILL.md 添加。"
    lines = [f"# 可用技能（{len(skills)} 个）", ""]
    for skill in sorted(skills.values(), key=lambda s: s.name):
        lines.append(f"- {skill.name}：{skill.title}")
        if skill.when:
            lines.append(f"    适用：{skill.when}")
        lines.append(f"    文件：{skill.path}")
    return "\n".join(lines)


def tool_remember(ctx: ToolContext, note: str) -> str:
    """把长期有效的约定写进 AGENTS.md，下次会话自动加载。"""
    from .context import append_memory

    text = " ".join(str(note or "").split())
    if not text:
        raise ToolError("note 不能为空")
    if len(text) > 500:
        text = text[:500]
    return append_memory(ctx.cfg, text)


def tool_find_files(
    ctx: ToolContext,
    pattern: str,
    path: str = "",
    max_depth: int = 4,
    timeout: int = 15,
    max_results: int = 20,
) -> str:
    """按文件名找文件：限深度、限时间、限结果数，避免全盘递归卡死。"""
    root = ctx.resolve(path) if path else ctx.workspace
    if root.is_file():
        return f"[F] {ctx.rel(root)}"
    if not root.exists():
        raise ToolError(f"搜索起点不存在：{root}")

    pattern_lower = str(pattern or "*").lower()
    if "*" not in pattern_lower and "?" not in pattern_lower:
        pattern_lower = f"*{pattern_lower}*"
    max_depth = max(1, min(int(max_depth), 12))
    timeout = max(2, min(int(timeout), 120))
    max_results = max(1, min(int(max_results), 200))

    base_parts = len(root.parts)
    deadline = time.monotonic() + timeout
    found: list[str] = []
    scanned_dirs = 0
    scanned_files = 0
    truncated_time = False
    truncated_depth = False

    for current, dirs, files in os.walk(root):
        if time.monotonic() > deadline:
            truncated_time = True
            break
        depth = len(Path(current).parts) - base_parts
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".dsagent")]
        if depth >= max_depth:
            dirs[:] = []
            if files:
                truncated_depth = True
        scanned_dirs += 1
        for name in files:
            scanned_files += 1
            if fnmatch.fnmatch(name.lower(), pattern_lower):
                candidate = Path(current) / name
                try:
                    size = candidate.stat().st_size
                except OSError:
                    size = 0
                found.append(f"{ctx.rel(candidate)}  ({size:,} B)")
                if len(found) >= max_results:
                    break
        if len(found) >= max_results:
            break

    head = (
        f"# 在 {ctx.rel(root)} 下查找 {pattern!r}"
        f"（深度≤{max_depth}，{timeout}s 预算）\n"
        f"扫描 {scanned_dirs} 个目录 / {scanned_files} 个文件"
    )
    if not found:
        tail = []
        if truncated_time:
            tail.append("⚠ 时间到了还没找到，说明这层目录太大")
        if truncated_depth:
            tail.append(f"⚠ 深度限制 {max_depth}，可能文件在更深的目录")
        tail.append("建议：换更具体的关键词、缩小 path（比如某个盘的某个文件夹）、或把 max_depth 调大、或直接提供文件路径。")
        return head + "\n未找到匹配文件。\n" + "\n".join(tail)

    body = "\n".join(f"- {item}" for item in found)
    notes: list[str] = []
    if truncated_time:
        notes.append("（时间预算用完，可能还有未找到的）")
    if truncated_depth:
        notes.append(f"（有目录超过深度 {max_depth} 未深入）")
    if len(found) >= max_results:
        notes.append(f"（结果已截断到 {max_results} 条）")
    suffix = ("\n" + " ".join(notes)) if notes else ""
    return head + f"\n共找到 {len(found)} 个：\n" + body + suffix


def _office_limit() -> int:
    return 40_000


_CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def _chart_xml_to_markdown(xml) -> str:
    """把 OOXML 图表 XML（docx 内嵌图表）里的缓存数据转成 markdown 文本。"""
    try:
        from lxml import etree
    except Exception:
        return ""
    try:
        root = etree.fromstring(xml if isinstance(xml, bytes) else str(xml).encode("utf-8"))
    except Exception:
        return ""
    ns = {"c": _CHART_NS}
    series = root.findall(".//c:ser", ns)
    if not series:
        return ""

    def cached_values(node) -> list[str]:
        values = []
        for point in node.findall(".//c:pt", ns):
            value = point.find("./c:v", ns)
            values.append((value.text if value is not None else "") or "")
        return values

    lines = [f"图表（{len(series)} 个系列）"]
    categories: list[str] = []
    try:
        categories = cached_values(root.find(".//c:cat", ns))
    except Exception:
        categories = []
    if categories:
        lines.append("分类：" + " | ".join(categories[:30]))
    for index, ser in enumerate(series[:6], start=1):
        name = (ser.findtext(".//c:tx//c:v", default="", namespaces=ns) or "").strip()
        values = cached_values(ser.find(".//c:val", ns))
        lines.append(f"- 系列 {name or index}：{values[:30]}")
    return "\n".join(lines)


def _pptx_chart_markdown(chart, index: int = 1) -> str:
    """python-pptx chart 对象 → markdown（类型/分类/系列数值）。"""
    lines = [f"### 图表 {index}"]
    try:
        chart_type = str(getattr(chart, "chart_type", "") or "")
        if chart_type:
            lines.append(f"类型：{chart_type}")
    except Exception:
        pass
    categories: list[str] = []
    try:
        categories = [str(item) for item in chart.plots[0].categories]
    except Exception:
        categories = []
    if categories:
        lines.append("分类：" + " | ".join(categories[:30]))
    try:
        for series in list(chart.series)[:6]:
            name = getattr(series, "name", "") or ""
            values = []
            for value in list(series.values)[:30]:
                if isinstance(value, float):
                    value = round(value, 4)
                values.append(value)
            lines.append(f"- 系列 {name}：{values}")
    except Exception:
        pass
    return "\n".join(lines)


def _collect_pptx_charts(slides, start: int = 0, limit: int | None = None):
    """收集 PPT 里的图表：(页码, chart 对象)。"""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    found: list[tuple[int, object]] = []
    indexes = range(start, start + limit) if limit is not None else range(len(slides))
    for index in indexes:
        slide = slides[index]

        def walk(shapes) -> None:
            for shape in shapes:
                try:
                    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                        walk(shape.shapes)
                        continue
                except Exception:
                    pass
                if getattr(shape, "has_chart", False):
                    try:
                        found.append((index + 1, shape.chart))
                    except Exception:
                        pass

        walk(slide.shapes)
    return found


def _docx_chart_markdowns(document) -> list[str]:
    """读取 docx 包内所有图表 XML 的缓存数据。"""
    results: list[str] = []
    try:
        parts = list(document.part.package.parts)
    except Exception:
        return results
    for part in parts:
        try:
            content_type = str(getattr(part, "content_type", "") or "")
            if "chart" not in content_type.lower():
                continue
            markdown = _chart_xml_to_markdown(getattr(part, "blob", b""))
            if markdown:
                results.append(markdown)
        except Exception:
            continue
    return results


def _xlsx_chart_summary(workbook) -> list[str]:
    """列出 Excel 每个工作表的图表数量。"""
    lines: list[str] = []
    for sheet_name in workbook.sheetnames:
        try:
            charts = list(getattr(workbook[sheet_name], "_charts", []) or [])
        except Exception:
            charts = []
        if charts:
            lines.append(f"- 工作表 {sheet_name}：{len(charts)} 个图表")
    return lines


def _read_pptx(path: Path, max_slides: int, outline: bool = False, start_slide: int = 1,
               charts_only: bool = False) -> str:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    presentation = Presentation(str(path))
    slides = presentation.slides
    total = len(slides)
    start = max(1, min(int(start_slide or 1), total)) if total else 1
    limit = min(total - start + 1, max(1, max_slides))
    last = start + limit - 1

    if charts_only:
        charts = _collect_pptx_charts(slides)
        lines = [f"# {path.name}（PPT 图表数据，共 {len(charts)} 个图表）"]
        if not charts:
            lines.append("这份 PPT 里没有可读取的图表（可能只有图片/表格）。")
        for index, (slide_no, chart) in enumerate(charts[:10], start=1):
            lines.append(f"\n第 {slide_no} 页 · " + _pptx_chart_markdown(chart, index))
        return "\n".join(lines)

    if outline:
        lines = [f"# {path.name}（PPT，共 {total} 页，大纲模式，第 {start}-{last} 页）"]
        for index in range(start - 1, start - 1 + limit):
            slide = slides[index]
            texts: list[str] = []
            images = 0
            table_rows = 0
            chart_count = 0

            def walk(shapes) -> None:
                nonlocal images, table_rows, chart_count
                for shape in shapes:
                    try:
                        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                            walk(shape.shapes)
                            continue
                    except Exception:
                        pass
                    if getattr(shape, "has_text_frame", False):
                        text = str(shape.text or "").strip()
                        if text:
                            texts.append(text)
                    if getattr(shape, "has_table", False):
                        try:
                            table_rows += len(shape.table.rows)
                        except Exception:
                            pass
                    if getattr(shape, "has_chart", False):
                        chart_count += 1
                    if getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.PICTURE:
                        images += 1

            walk(slide.shapes)
            title = texts[0][:40].replace("\n", " ") if texts else "（无标题）"
            chars = sum(len(text) for text in texts)
            lines.append(
                f"- 第 {index + 1} 页：{title}｜{chars} 字"
                + (f"｜表格 {table_rows} 行" if table_rows else "")
                + (f"｜图表 {chart_count} 个" if chart_count else "")
                + (f"｜图片 {images} 张" if images else "")
            )
        lines.append("\n需要内容时用 mode='full' 读指定页（start_slide/max_slides 控制范围）。")
        if last < total:
            lines.append(f"下一段：mode='outline', start_slide={last + 1}, max_slides={max_slides}")
        return "\n".join(lines)

    lines = [f"# {path.name}（PPT，共 {total} 页，读取第 {start}-{last} 页）"]
    for index in range(start - 1, start - 1 + limit):
        slide = slides[index]
        lines.append(f"\n--- 第 {index + 1} 页 ---")
        texts: list[str] = []
        tables: list[str] = []
        charts: list[str] = []
        images = 0

        def collect(shapes) -> None:
            nonlocal images
            for shape in shapes:
                try:
                    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                        collect(shape.shapes)
                        continue
                except Exception:
                    pass
                if getattr(shape, "has_text_frame", False):
                    text = str(shape.text or "").strip()
                    if text:
                        texts.append(text)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        cells = [str(cell.text or "").strip() for cell in row.cells]
                        tables.append(" | ".join(cells))
                if getattr(shape, "has_chart", False):
                    try:
                        charts.append(_pptx_chart_markdown(shape.chart, len(charts) + 1))
                    except Exception:
                        pass
                if getattr(shape, "shape_type", None) == MSO_SHAPE_TYPE.PICTURE:
                    images += 1

        collect(slide.shapes)
        if texts:
            lines.append("文字：\n" + "\n".join(texts))
        if tables:
            lines.append("表格：\n" + "\n".join(tables))
        if charts:
            lines.append("图表数据：\n" + "\n\n".join(charts))
        if images:
            lines.append(f"（本页有 {images} 张图片，此处只给文字；需要看图可以把该页导成图片）")
        try:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append("备注：" + notes)
        except Exception:
            pass
    content = "\n".join(lines)
    if last < total:
        content += f"\n… 还有 {total - last} 页未读（下一段：start_slide={last + 1}, max_slides={max_slides}）"
    if len(content) > _office_limit():
        content = content[:_office_limit()] + "\n…（内容过长已截断）"
    return content


def _read_docx(path: Path, outline: bool = False, charts_only: bool = False) -> str:
    import docx

    document = docx.Document(str(path))
    paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    charts = _docx_chart_markdowns(document)

    if charts_only:
        lines = [f"# {path.name}（Word 图表数据，共 {len(charts)} 个图表）"]
        if not charts:
            lines.append("这份 Word 里没有可读取的图表（可能只有图片/表格）。")
        for index, markdown in enumerate(charts[:10], start=1):
            lines.append(f"\n### 图表 {index}\n{markdown}")
        return "\n".join(lines)

    if outline:
        headings = [
            p.text.strip()
            for p in document.paragraphs
            if p.text.strip() and (p.style.name or "").lower().startswith("heading")
        ]
        lines = [
            f"# {path.name}（Word 文档，大纲模式）",
            f"- 段落数：{len(paragraphs)}，表格数：{len(document.tables)}，标题数：{len(headings)}"
            + (f"，图表数：{len(charts)}" if charts else ""),
        ]
        if headings:
            lines.append("\n## 标题结构")
            lines.extend(f"- {heading[:60]}" for heading in headings[:80])
        if document.tables:
            lines.append("\n## 表格")
            for index, table in enumerate(document.tables, 1):
                header = ""
                try:
                    header = " | ".join(cell.text.strip() for cell in table.rows[0].cells)[:80]
                except Exception:
                    pass
                lines.append(f"- 表 {index}：{len(table.rows)} 行 × {len(table.columns)} 列｜表头：{header}")
        lines.append("\n需要正文时用 mode='full' 读取。")
        return "\n".join(lines)

    lines = [f"# {path.name}（Word 文档）"]
    if paragraphs:
        lines.append("\n".join(paragraphs))
    for index, table in enumerate(document.tables, 1):
        lines.append(f"\n--- 表 {index} ---")
        for row in table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    if charts:
        lines.append("\n--- 图表数据 ---")
        for index, markdown in enumerate(charts[:10], start=1):
            lines.append(f"\n### 图表 {index}\n{markdown}")
    content = "\n".join(lines)
    if len(content) > _office_limit():
        content = content[:_office_limit()] + "\n…（内容过长已截断）"
    return content


def _read_xlsx(path: Path, max_rows: int, outline: bool = False, start_row: int = 1,
               charts_only: bool = False) -> str:
    import openpyxl

    if charts_only:
        # 图表只在非 read_only 模式下加载
        workbook = openpyxl.load_workbook(str(path), data_only=True)
        chart_lines = _xlsx_chart_summary(workbook)
        lines = [f"# {path.name}（Excel 图表清单）"]
        lines.extend(chart_lines or ["这份 Excel 里没有可读取的图表。"])
        workbook.close()
        return "\n".join(lines)

    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    chart_lines: list[str] = []
    if outline:
        try:
            normal = openpyxl.load_workbook(str(path), data_only=True)
            chart_lines = _xlsx_chart_summary(normal)
            normal.close()
        except Exception:
            chart_lines = []

    if outline:
        lines = [f"# {path.name}（Excel，大纲模式）", f"- 工作表数：{len(workbook.sheetnames)}"]
        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            rows = sheet.max_row or 0
            cols = sheet.max_column or 0
            header = ""
            try:
                first = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True))
                header = " | ".join("" if v is None else str(v) for v in first)[:100]
            except Exception:
                pass
            lines.append(f"- 工作表 {sheet_name}：约 {rows} 行 × {cols} 列｜表头：{header}")
        workbook.close()
        if chart_lines:
            lines.append("\n## 图表")
            lines.extend(chart_lines)
            lines.append("图表数据用 mode='charts' 读取。")
        lines.append("\n需要数据时用 mode='full'（max_rows 控制行数）。")
        return "\n".join(lines)

    lines = [f"# {path.name}（Excel，工作表：{', '.join(workbook.sheetnames)}）"]
    limit = max(1, max_rows)
    start = max(1, int(start_row or 1))
    last_read = start - 1
    for sheet_name in workbook.sheetnames:
        sheet = workbook[sheet_name]
        lines.append(f"\n--- 工作表 {sheet_name}（从第 {start} 行起） ---")
        rows = 0
        for row_index, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            if row_index < start:
                continue
            if rows >= limit:
                lines.append(
                    f"…（本表只读 {start}-{last_read} 行；下一段：start_row={last_read + 1}, max_rows={limit}）"
                )
                break
            cells = ["" if value is None else str(value) for value in row]
            if any(cell.strip() for cell in cells):
                lines.append(" | ".join(cells))
            rows += 1
            last_read = row_index
    workbook.close()
    content = "\n".join(lines)
    if len(content) > _office_limit():
        content = content[:_office_limit()] + "\n…（内容过长已截断）"
    return content


def _find_soffice() -> str | None:
    """找 LibreOffice（用于把 Office 页面渲染成图片；没有就退回数据表）。"""
    import shutil

    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/opt/libreoffice/program/soffice",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def tool_read_office(
    ctx: ToolContext,
    path: str,
    mode: str = "outline",
    max_slides: int = 60,
    max_rows: int = 300,
    start_slide: int = 1,
    start_row: int = 1,
) -> str:
    """读 Office 文件：默认大纲（省 token）；mode='full' 读全文；mode='charts' 只读图表数据。"""
    p = ctx.resolve_read(path)
    if not p.is_file():
        raise ToolError(f"文件不存在：{p}")
    mode = (mode or "outline").lower()
    if mode not in ("outline", "full", "auto", "charts"):
        raise ToolError(f"mode 只能是 outline / full / charts，收到 {mode!r}")
    outline = mode == "outline"
    charts_only = mode == "charts"
    suffix = p.suffix.lower()
    try:
        if suffix in (".pptx", ".pptm"):
            result = _read_pptx(p, max_slides, outline=outline, start_slide=start_slide,
                                charts_only=charts_only)
        elif suffix == ".docx":
            result = _read_docx(p, outline=outline, charts_only=charts_only)
        elif suffix in (".xlsx", ".xlsm"):
            result = _read_xlsx(p, max_rows, outline=outline, start_row=start_row,
                                charts_only=charts_only)
        else:
            result = ""
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"解析 {p.name} 失败：{type(e).__name__}: {e}")
    if suffix not in (".pptx", ".pptm", ".docx", ".xlsx", ".xlsm"):
        if suffix == ".pdf":
            raise ToolError("PDF 请用 read_pdf 工具")
        if suffix in (".doc", ".xls", ".ppt"):
            raise ToolError(f"不支持旧版格式 {suffix}，请先另存为 {suffix}x")
        raise ToolError(f"read_office 只支持 .pptx / .docx / .xlsx，收到 {suffix or '无扩展名'}")
    if charts_only:
        result += "\n\n（图表已转成数据表，模型可直接读数值；若需要看图，可在装了 LibreOffice 的机器上渲染）"
    return result


def tool_read_archive(
    ctx: ToolContext,
    path: str,
    action: str = "list",
    member: str = "",
    max_bytes: int = 200_000,
) -> str:
    """读压缩包：action='list' 列目录，action='read' 读单个文本文件。"""
    from .archives import ArchiveError, format_listing, list_archive, read_member

    p = ctx.resolve_read(path)
    if not p.is_file():
        raise ToolError(f"文件不存在：{p}")
    action = (action or "list").lower()
    try:
        if action == "list":
            return format_listing(p, list_archive(p))
        if action == "read":
            limit = max(1000, min(int(max_bytes), 1_000_000))
            return read_member(p, member, max_bytes=limit)
        raise ToolError("action 只能是 'list'（列目录）或 'read'（读文件）")
    except ArchiveError as e:
        raise ToolError(str(e)) from e


def tool_run_shell(ctx: ToolContext, command: str, timeout: int = 120) -> str:
    timeout = max(5, min(int(timeout), 1800))
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    if os.name == "nt":
        # Windows 下 PowerShell 默认按系统代码页输出，中文会变乱码。
        # 先切 UTF-8 再执行用户命令，保证工具输出能被模型正确理解。
        wrapped = (
            "chcp 65001 > $null; "
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "$OutputEncoding = [System.Text.Encoding]::UTF8; "
            + command
        )
        argv = [
            "powershell", "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-Command", wrapped,
        ]
    else:
        argv = ["bash", "-lc", command]
    def kill_tree(pid: int) -> None:
        try:
            import psutil

            parent = psutil.Process(pid)
            for child in parent.children(recursive=True):
                try:
                    child.kill()
                except Exception:  # noqa: BLE001
                    pass
            parent.kill()
            return
        except Exception:  # noqa: BLE001
            pass
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                               capture_output=True, check=False)
            else:
                import signal

                os.killpg(os.getpgid(pid), signal.SIGKILL)
        except Exception:  # noqa: BLE001
            pass

    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(ctx.workspace),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            start_new_session=(os.name != "nt"),
        )
    except FileNotFoundError as e:
        raise ToolError(f"找不到 Shell：{e}")

    # v68 进程治理：登记到全局表 + Windows Job Object（agent 进程被强杀时连带结束）
    try:
        from . import process_guard  # noqa: PLC0415 - 延迟导入，避免加载顺序问题

        process_guard.register(proc)
        has_guard = True
    except Exception:  # noqa: BLE001
        has_guard = False

    started = time.monotonic()
    cancelled = False
    out = err = ""
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            cancel_event = getattr(ctx, "cancel_event", None)
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                kill_tree(proc.pid or 0)
                try:
                    out, err = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            if time.monotonic() - started > timeout:
                kill_tree(proc.pid or 0)
                raise ToolError(f"命令执行超过 {timeout} 秒被终止：{command}")
        out = out or ""
        err = err or ""
        if err:
            out += ("\n" if out else "") + "[stderr]\n" + err
        if cancelled:
            out = "[已停止] 用户停止任务，命令及其子进程已被终止。\n" + out
        limit = ctx.cfg.max_tool_output
        if len(out) > limit:
            half = limit // 2
            out = out[:half] + f"\n...（中间省略 {len(out) - limit} 字符）...\n" + out[-half:]
        return f"exit code: {proc.returncode}\n{out}".rstrip()
    finally:
        if has_guard:
            process_guard.unregister(proc)


# ============================== 工具注册表 ==============================

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读文本文件（带行号）。大文件自动给结构索引+首段+下一段 offset，分段读省 token。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "offset": {"type": "integer", "description": "起始行号（1 起；0=自动）"},
                    "limit": {"type": "integer", "description": "每段行数，默认 300"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "写文件（覆盖；自动建父目录）。新建文件用这个。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "content": {"type": "string", "description": "完整内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "append_file",
            "description": "文件末尾追加（不存在会新建）。**长文档分块写时用**：首块 write_file，后续 append_file。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "content": {"type": "string", "description": "追加内容（每块 ≤2000 字）"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "精确字符串替换；old_string 必须在文件里唯一（除非 replace_all=true）。改已有文件优先用它。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件路径"},
                    "old_string": {"type": "string", "description": "被替换原文（须唯一，含缩进）"},
                    "new_string": {"type": "string", "description": "新内容（空=删除）"},
                    "replace_all": {"type": "boolean", "description": "替换全部，默认 false"},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列目录文件（glob），返回相对路径和大小，默认递归全部。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "目录，默认当前"},
                    "pattern": {"type": "string", "description": "glob，如 *.py"},
                    "max_results": {"type": "integer", "description": "上限，默认 200"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "正则搜索文件内容，返回 文件:行号:内容。适合找定义、找引用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "正则表达式"},
                    "path": {"type": "string", "description": "起点（目录或文件）"},
                    "include": {"type": "string", "description": "文件名过滤，如 *.py"},
                    "max_results": {"type": "integer", "description": "默认 80"},
                    "ignore_case": {"type": "boolean", "description": "忽略大小写，默认 false"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_pdf",
            "description": "读 PDF：有文本层抽文本；扫描件/图表页渲染成图片给多模态模型看；大 PDF 用 pages 分段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "PDF 路径"},
                    "pages": {"type": "string", "description": "all/1/1-3/1,3,5"},
                    "mode": {
                        "type": "string",
                        "enum": ["outline", "auto", "text", "images"],
                        "description": "outline=结构省 token；auto=默认；text=纯文本；images=每页渲染",
                    },
                    "max_images": {"type": "integer", "description": "最多渲染页数，默认 4"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "按文件名找文件（支持 *），有深度/时间预算防全盘递归卡死。找 D 盘/大目录用它，别用 shell 递归。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "如 *Hive*.pptx"},
                    "path": {"type": "string", "description": "起点，默认工作目录；搜 D 盘填 D:\\\\"},
                    "max_depth": {"type": "integer", "description": "默认 4"},
                    "timeout": {"type": "integer", "description": "秒，默认 15"},
                    "max_results": {"type": "integer", "description": "默认 20"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_office",
            "description": "读 .pptx/.docx/.xlsx：默认 outline 只看结构省 token；看内容用 full；charts 只读图表数据。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": ".pptx/.docx/.xlsx 路径"},
                    "mode": {
                        "type": "string",
                        "enum": ["outline", "full", "charts"],
                        "description": "outline=结构（默认）/full=全文/charts=图表",
                    },
                    "max_slides": {"type": "integer", "description": "PPT 默认 60"},
                    "max_rows": {"type": "integer", "description": "Excel 默认 300"},
                    "start_slide": {"type": "integer", "description": "起始页，默认 1"},
                    "start_row": {"type": "integer", "description": "起始行，默认 1"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "todo_write",
            "description": "更新任务清单（覆盖式）。复杂任务先列清单，每完成一项更新；还有未完成项不要结束回合。",
            "parameters": {
                "type": "object",
                "properties": {
                    "todos": {
                        "type": "array",
                        "description": "每项 {task, status}；status=pending/in_progress/completed",
                        "items": {
                            "type": ["object", "string"],
                            "properties": {
                                "task": {"type": "string"},
                                "status": {"type": "string"},
                            },
                            "required": ["task"],
                        },
                    }
                },
                "required": ["todos"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_archive",
            "description": "读压缩包（.zip/.tar/.tar.gz/.tgz）：list 列文件、read 读内部文本，不用先解压。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "压缩包路径"},
                    "action": {"type": "string", "enum": ["list", "read"], "description": "list（默认）/read"},
                    "member": {"type": "string", "description": "read 的文件名"},
                    "max_bytes": {"type": "integer", "description": "默认 200000"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": "读技能完整说明书（步骤/字段/检查清单）。任务匹配技能目录时必须先加载再动手。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名"}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "列出可用技能、适用场景和路径。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "把长期有效的约定写进 AGENTS.md（用户偏好/项目规范/环境坑），不记一次性任务细节。",
            "parameters": {
                "type": "object",
                "properties": {
                    "note": {"type": "string", "description": "一句话约定（≤500 字）"}
                },
                "required": ["note"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "执行 Shell 命令（Windows 用 PowerShell），返回 stdout/stderr 和退出码。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的命令"},
                    "timeout": {"type": "integer", "description": "秒，默认 120"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "history_search",
            "description": "在当前会话历史里检索更早的细节（原话/数字/路径/结论）；压缩后看不到的用它，不要编造。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "关键词"},
                    "limit": {"type": "integer", "description": "默认 8"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fill_template",
            "description": "用键值数据填充 Word/Excel 模板里的 {{占位符}}，保留样式另存。先用 read_office 看占位符名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "template": {"type": "string", "description": "模板路径"},
                    "output": {"type": "string", "description": "输出路径（后缀同模板）"},
                    "data": {"type": "object", "description": "占位符键值对"},
                    "overwrite": {"type": "boolean", "description": "覆盖，默认 false"},
                },
                "required": ["template", "output", "data"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_image",
            "description": "读本地图片交给多模态模型看（文字/表格/印章）；多张用逗号分隔，最多 4 张。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "图片路径，可逗号分隔"},
                    "max_images": {"type": "integer", "description": "默认 4"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "merge_files",
            "description": "按顺序合并多个文件（.md/.txt 拼接可加标题；.docx 保留格式）。并行子 agent 各自写完后用它合并。",
            "parameters": {
                "type": "object",
                "properties": {
                    "inputs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "文件路径（按顺序）",
                    },
                    "output": {"type": "string", "description": "输出路径"},
                    "with_headers": {"type": "boolean", "description": "加文件标题，默认 true"},
                    "overwrite": {"type": "boolean", "description": "覆盖，默认 false"},
                },
                "required": ["inputs", "output"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pdf_tables",
            "description": "抽 PDF 表格（pdfplumber），返回 Markdown 预览并另存 Excel；扫描件改用 read_pdf 渲染。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "PDF 路径"},
                    "pages": {"type": "string", "description": "all/1-3/1,3,5"},
                    "output": {"type": "string", "description": "输出 Excel（可选）"},
                    "max_tables": {"type": "integer", "description": "默认 30"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pdf_merge",
            "description": "把多个 PDF 按顺序合并成一个。",
            "parameters": {
                "type": "object",
                "properties": {
                    "inputs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "PDF 路径（按顺序）",
                    },
                    "output": {"type": "string", "description": "输出 PDF 路径"},
                    "overwrite": {"type": "boolean", "description": "覆盖"},
                },
                "required": ["inputs", "output"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ocr",
            "description": "离线 OCR（rapidocr，本地 CPU）：扫描件/PDF/文件夹 → 文字 Markdown，适合批量入库。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "图片/PDF/文件夹"},
                    "pages": {"type": "string", "description": "默认 all"},
                    "output": {"type": "string", "description": "md 路径（可选）"},
                    "max_files": {"type": "integer", "description": "默认 10"},
                },
                "required": ["path"],
            },
        },
    },
]

TASK_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "task",
        "description": "把自包含子任务交给子 agent（独立上下文和工具，只回结论）。prompt 须自包含+验收标准；小事别用。",
        "parameters": {
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "3-8 字标签"},
                "prompt": {"type": "string", "description": "自包含说明（背景/做什么/怎么验证）"},
            },
            "required": ["prompt"],
        },
    },
}


PARALLEL_TASK_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "task_parallel",
        "description": "【仅当用户明确要求并行】一次派最多 6 个独立子 agent；有依赖或写同一文件用 task 串行。",
        "parameters": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "description": "最多 6 个独立子任务",
                    "items": {
                        "type": "object",
                        "properties": {
                            "description": {"type": "string", "description": "3-8 字标签"},
                            "prompt": {"type": "string", "description": "自包含任务说明"},
                        },
                        "required": ["prompt"],
                    },
                }
            },
            "required": ["tasks"],
        },
    },
}

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def _replace_placeholders(text: str, mapping: dict, missing: list[str]) -> str:
    def sub(match):
        key = match.group(1).strip()
        if key in mapping:
            return str(mapping[key])
        if key not in missing:
            missing.append(key)
        return match.group(0)

    return _PLACEHOLDER_RE.sub(sub, text)


def _fill_docx(path: Path, mapping: dict, missing: list[str]) -> None:
    import docx

    document = docx.Document(str(path))

    def walk(container) -> None:
        for paragraph in getattr(container, "paragraphs", []):
            if "{{" not in paragraph.text:
                continue
            if paragraph.runs:
                combined = "".join(run.text for run in paragraph.runs)
                new_text = _replace_placeholders(combined, mapping, missing)
                if new_text != combined:
                    paragraph.runs[0].text = new_text
                    for run in paragraph.runs[1:]:
                        run.text = ""
            else:
                paragraph.text = _replace_placeholders(paragraph.text, mapping, missing)
        for table in getattr(container, "tables", []):
            for row in table.rows:
                for cell in row.cells:
                    walk(cell)

    walk(document)
    for section in document.sections:
        for part in (section.header, section.footer):
            walk(part)
    document.save(str(path))


def _fill_xlsx(path: Path, mapping: dict, missing: list[str]) -> None:
    import openpyxl

    workbook = openpyxl.load_workbook(str(path))
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if not isinstance(cell.value, str) or "{{" not in cell.value:
                    continue
                exact = _PLACEHOLDER_RE.fullmatch(cell.value.strip())
                if exact and exact.group(1).strip() in mapping:
                    value = mapping[exact.group(1).strip()]
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        cell.value = value
                        continue
                cell.value = _replace_placeholders(cell.value, mapping, missing)
    workbook.save(str(path))


def _parse_page_list(spec: str, total: int) -> list[int]:
    text = str(spec or "all").strip().lower()
    if text in ("", "all", "*"):
        return list(range(1, total + 1))
    pages: list[int] = []
    for part in text.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            try:
                start, end = part.split("-", 1)
                pages.extend(range(int(start), int(end) + 1))
            except ValueError:
                continue
        elif part.isdigit():
            pages.append(int(part))
    return [page for page in pages if 1 <= page <= total]


def tool_pdf_tables(ctx: ToolContext, path: str, pages: str = "all",
                    output: str = "", max_tables: int = 30) -> str:
    """用 pdfplumber 抽取 PDF 里的表格，输出 Markdown 预览并可另存 Excel。"""
    import pdfplumber

    source = ctx.resolve_read(path)
    if not source.is_file():
        raise ToolError(f"文件不存在：{path}")
    try:
        pdf = pdfplumber.open(str(source))
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"打开 PDF 失败：{type(exc).__name__}: {exc}")
    try:
        selected = _parse_page_list(pages, len(pdf.pages))
        tables = []
        for page_no in selected:
            try:
                page = pdf.pages[page_no - 1]
                for table in page.extract_tables():
                    if not table:
                        continue
                    rows = [[(cell or "").strip() for cell in row] for row in table]
                    if not any(any(cell for cell in row) for row in rows):
                        continue
                    tables.append({"page": page_no, "rows": rows})
                    if len(tables) >= max_tables:
                        break
            except Exception:  # noqa: BLE001
                continue
            if len(tables) >= max_tables:
                break
    finally:
        pdf.close()
    if not tables:
        return "没有识别到表格。可能是扫描件（用 read_pdf 渲染成图片让多模态模型看），或页面没有表格线。"

    lines = [f"# PDF 表格：共识别 {len(tables)} 个表（页码：" +
             "、".join(str(t["page"]) for t in tables[:20]) + "）", ""]
    for index, table in enumerate(tables[:3], 1):
        rows = table["rows"]
        header = rows[0] if rows else []
        lines.append(f"## 第 {index} 个表（第 {table['page']} 页，{len(rows)} 行 × {len(header)} 列）")
        if header:
            lines.append("| " + " | ".join(header) + " |")
            lines.append("|" + "|".join([" --- "] * len(header)) + "|")
            for row in rows[1:6]:
                lines.append("| " + " | ".join(row) + " |")
            if len(rows) > 6:
                lines.append(f"（其余 {len(rows) - 6} 行省略，已写入 Excel）")
        lines.append("")

    if output:
        out = ctx.resolve(output)
    else:
        out = ctx.workspace / "output" / "pdf_tables" / (source.stem + "_表格.xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    import openpyxl

    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for index, table in enumerate(tables, 1):
        sheet = workbook.create_sheet(title=f"表{index}_P{table['page']}"[:31])
        for row in table["rows"]:
            sheet.append(row)
    workbook.save(str(out))
    try:
        shown = out.relative_to(ctx.workspace)
    except ValueError:
        shown = out
    lines.append(f"已保存 Excel：{shown}（共 {len(tables)} 个表）")
    return "\n".join(lines)


def tool_pdf_merge(ctx: ToolContext, inputs, output: str, overwrite: bool = False) -> str:
    """合并多个 PDF 为一个（pypdf）。"""
    from pypdf import PdfReader, PdfWriter

    if isinstance(inputs, str):
        items = [x.strip() for x in re.split(r"[,;，；\n]", inputs) if x.strip()]
    elif isinstance(inputs, list):
        items = [str(x).strip() for x in inputs if str(x).strip()]
    else:
        raise ToolError("inputs 必须是 PDF 路径数组或逗号分隔字符串")
    if len(items) < 2:
        raise ToolError("合并 PDF 至少需要 2 个文件")
    sources = []
    for item in items:
        path = ctx.resolve_read(item)
        if not path.is_file():
            raise ToolError(f"文件不存在：{item}")
        if path.suffix.lower() != ".pdf":
            raise ToolError(f"不是 PDF：{item}")
        sources.append(path)
    out = ctx.resolve(str(output))
    if out.suffix.lower() != ".pdf":
        raise ToolError("输出文件后缀必须是 .pdf")
    if out.exists() and not overwrite:
        raise ToolError(f"输出文件已存在：{output}（需要覆盖请传 overwrite=true）")
    out.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()
    total_pages = 0
    for path in sources:
        reader = PdfReader(str(path))
        for page in reader.pages:
            writer.add_page(page)
        total_pages += len(reader.pages)
    with out.open("wb") as handle:
        writer.write(handle)
    try:
        shown = out.relative_to(ctx.workspace)
    except ValueError:
        shown = out
    return f"已合并 {len(sources)} 个 PDF（{total_pages} 页）：{shown}"


def tool_merge_files(ctx: ToolContext, inputs, output: str, with_headers: bool = True,
                     overwrite: bool = False) -> str:
    """按给定顺序把多个文件合并成一个（md/txt 直接拼接；docx 保留内容与格式）。"""
    import shutil

    if isinstance(inputs, str):
        raw_items = [item.strip() for item in re.split(r"[,;，；\n]", inputs) if item.strip()]
    elif isinstance(inputs, list):
        raw_items = [str(item).strip() for item in inputs if str(item).strip()]
    else:
        raise ToolError("inputs 必须是文件路径数组或逗号分隔字符串")
    if len(raw_items) < 2:
        raise ToolError("合并至少需要 2 个文件")
    sources = []
    for item in raw_items:
        path = ctx.resolve_read(item)
        if not path.is_file():
            raise ToolError(f"文件不存在：{item}")
        sources.append(path)
    suffixes = {path.suffix.lower() for path in sources}
    if len(suffixes) != 1:
        raise ToolError("被合并的文件后缀必须一致")
    suffix = suffixes.pop()
    if suffix not in (".md", ".txt", ".docx"):
        raise ToolError("merge_files 支持 .md/.txt/.docx；Excel 请让子 agent 先写 md/docx")
    out = ctx.resolve(str(output))
    if out.suffix.lower() != suffix:
        raise ToolError("输出文件后缀要和其他文件一致")
    if out.exists() and not overwrite:
        raise ToolError(f"输出文件已存在：{output}（需要覆盖请传 overwrite=true）")
    out.parent.mkdir(parents=True, exist_ok=True)

    if suffix in (".md", ".txt"):
        chunks = []
        for path in sources:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if with_headers:
                chunks.append(f"## {path.stem}\n\n{text}")
            else:
                chunks.append(text)
        out.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")
    else:
        import docx
        from copy import deepcopy
        from docx.oxml.ns import qn

        composed = False
        try:
            from docxcompose.composer import Composer

            master = docx.Document(str(sources[0]))
            if with_headers:
                heading = master.add_paragraph()
                heading.add_run("## " + sources[0].stem).bold = True
            composer = Composer(master)
            for path in sources[1:]:
                part = docx.Document(str(path))
                if with_headers:
                    head = part.add_paragraph()
                    head.add_run("## " + path.stem).bold = True
                composer.append(part)
            composer.save(str(out))
            composed = True
        except Exception:  # noqa: BLE001 - 没有 docxcompose 或合并失败时退回手工复制
            composed = False
        if not composed:
            shutil.copyfile(sources[0], out)
            target = docx.Document(str(out))
            body = target.element.body
            sect_pr = body.find(qn("w:sectPr"))
            for path in sources[1:]:
                source = docx.Document(str(path))
                source_body = source.element.body
                if with_headers:
                    heading = target.add_paragraph()
                    run = heading.add_run(f"## {path.stem}")
                    run.bold = True
                for child in list(source_body):
                    if child.tag == qn("w:sectPr"):
                        continue
                    clone = deepcopy(child)
                    if sect_pr is not None:
                        sect_pr.addprevious(clone)
                    else:
                        body.append(clone)
            target.save(str(out))

    try:
        shown = out.relative_to(ctx.workspace)
    except ValueError:
        shown = out
    names = " → ".join(path.stem for path in sources)
    return f"已合并 {len(sources)} 个文件：{names}\n输出：{shown}"


def tool_fill_template(ctx: ToolContext, template: str, output: str, data, overwrite: bool = False) -> str:
    """用 JSON 数据填充 Word/Excel 模板里的 {{占位符}}，保留原样式，另存为新文件。"""
    import json as _json
    import shutil

    tpl = ctx.resolve(str(template))
    if not tpl.is_file():
        raise ToolError(f"模板不存在：{template}")
    suffix = tpl.suffix.lower()
    if suffix not in (".docx", ".xlsx"):
        raise ToolError("模板只支持 .docx 和 .xlsx")
    raw = data
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("{"):
            try:
                raw = _json.loads(text)
            except _json.JSONDecodeError:
                raise ToolError("data 不是合法 JSON")
        else:
            data_path = ctx.resolve(text)
            if not data_path.is_file():
                raise ToolError("data 需要是 JSON 对象或 JSON 文件路径")
            raw = _json.loads(data_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ToolError("data 必须是 JSON 对象（键值对）")
    out = ctx.resolve(str(output))
    if out.suffix.lower() != suffix:
        raise ToolError("输出文件后缀要和模板一致（.docx / .xlsx）")
    if out.exists() and not overwrite:
        raise ToolError(f"输出文件已存在：{output}（需要覆盖请传 overwrite=true）")
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tpl, out)
    missing: list[str] = []
    try:
        if suffix == ".docx":
            _fill_docx(out, raw, missing)
        else:
            _fill_xlsx(out, raw, missing)
    except ImportError as exc:
        raise ToolError(f"缺少依赖：{exc}")
    try:
        shown = out.relative_to(ctx.workspace)
    except ValueError:
        shown = out
    replaced = sum(1 for key in raw if key not in missing)
    lines = [f"已生成：{shown}", f"替换字段：{replaced}/{len(raw)} 个"]
    if missing:
        lines.append("未匹配占位符（保持原样）：" + "、".join(missing[:20]))
    if suffix == ".xlsx":
        lines.append("提示：openpyxl 保存可能丢失模板中的图片对象，正式使用前请核对。")
    return "\n".join(lines)


def tool_history_search(ctx: ToolContext, query: str, limit: int = 8) -> str:
    """在历史记录里按关键词找更早的细节（只读，不改状态）。"""
    from . import sessions as _sess

    if not ctx.session_id:
        return "当前没有会话历史可查。"
    hits = _sess.search_transcript(ctx.session_id, str(query or ""), int(limit or 8))
    if not hits:
        return f"历史记录里没有找到包含「{query}」的内容。"
    lines = [f"# 历史检索：{query}（共 {len(hits)} 条匹配）", ""]
    for item in hits:
        lines.append(f"- [第 {item.get('turn', '?')} 轮/{item.get('role', '?')}] {item.get('snippet', '')}")
    lines.append("")
    lines.append("（以上是历史原文片段；引用时按原文，不要编造。）")
    return "\n".join(lines)


# 需要用户确认的工具
NEEDS_APPROVAL = {"write_file", "edit_file", "append_file", "run_shell", "fill_template", "merge_files", "pdf_tables", "pdf_merge", "ocr"}

# ============================== v67.6 批量读（读一整个项目/很多文件） ==============================
def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} GB"


_OVERVIEW_KEY_NAMES = {
    "readme.md", "readme.txt", "readme", "agents.md", "requirements.txt", "pyproject.toml",
    "setup.py", "setup.cfg", "package.json", "dockerfile", "makefile", ".env.example",
    ".env.intranet.example", "更新说明.md", "使用文档.md",
}
_OVERVIEW_ENTRY_NAMES = {
    "start.py", "main.py", "app.py", "manage.py", "index.html", "package.json",
    "pyproject.toml", "run-web.cmd", "start-cli.cmd", "start-cli-full.cmd",
}


def tool_project_overview(
    ctx: ToolContext,
    path: str = ".",
    depth: int = 3,
    max_files: int = 800,
) -> str:
    """一眼看懂一个项目/目录（支持多层）：目录树 + 文件类型统计 + 最大文件 + 关键文件 + 入口候选。

    v67.7：depth 支持到 6，并输出「每层目录：文件数」的树，深层目录不用逐层 list_files。
    """
    base = ctx.resolve_read(path)
    if not base.exists():
        raise ToolError(f"路径不存在：{base}")
    if base.is_file():
        return (f"# 这是一个文件：{ctx.rel(base)}（{_human_size(base.stat().st_size)}）\n"
                "看内容请用 read_file；一次读多个文件用 read_many。")
    try:
        depth = max(1, min(int(depth), 6))
        max_files = max(50, min(int(max_files), 3000))
    except (TypeError, ValueError):
        raise ToolError("depth / max_files 必须是整数")
    skip = set(SKIP_DIRS) | {"output", ".what_images", "work", "demo", "examples"}
    ext_count: dict[str, int] = {}
    ext_bytes: dict[str, int] = {}
    total = 0
    total_bytes = 0
    biggest: list[tuple[int, str]] = []
    dir_stats: dict[str, tuple[int, int]] = {}   # rel dir -> (level, 文件数)
    key_files: list[tuple[str, int, str]] = []
    entry_files: list[str] = []
    truncated = False

    for root, dirs, files in os.walk(base):
        rel_root = Path(root).relative_to(base)
        level = 0 if rel_root == Path(".") else len(rel_root.parts)
        dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
        if level >= depth:
            dirs[:] = []
        rel_dir = str(rel_root).replace("\\", "/")
        rel_dir = "." if rel_dir in (".", "") else rel_dir
        dir_stats.setdefault(rel_dir, (level, 0))
        for name in files:
            full = Path(root) / name
            try:
                size = full.stat().st_size
            except OSError:
                size = 0
            total += 1
            total_bytes += size
            ext = full.suffix.lower() or "（无扩展名）"
            ext_count[ext] = ext_count.get(ext, 0) + 1
            ext_bytes[ext] = ext_bytes.get(ext, 0) + size
            dir_stats[rel_dir] = (level, dir_stats[rel_dir][1] + 1)
            if len(biggest) < 8:
                biggest.append((size, ctx.rel(full)))
                biggest.sort(reverse=True)
            elif size > biggest[-1][0]:
                biggest[-1] = (size, ctx.rel(full))
                biggest.sort(reverse=True)
            lname = name.lower()
            if lname in _OVERVIEW_KEY_NAMES and level <= 1:
                first = ""
                if lname.startswith(("readme", "agents")) and size < 2 * 1024 * 1024:
                    try:
                        lines = full.read_text(encoding="utf-8", errors="replace").strip().splitlines()
                        first = (lines[0] if lines else "")[:80]
                    except OSError:
                        first = ""
                key_files.append((ctx.rel(full), size, first))
            if lname in _OVERVIEW_ENTRY_NAMES and level <= 2:
                entry_files.append(ctx.rel(full))
            if total >= max_files:
                truncated = True
                break
        if truncated:
            break

    lines = [f"# 项目概览：{ctx.rel(base)}",
             f"扫描 {total} 个文件，共 {_human_size(total_bytes)}，目录树展开到第 {depth} 层"
             + ("（已达扫描上限，只是部分结果）" if truncated else "")]
    tree_lines: list[str] = []
    for rel_dir, (level, count) in sorted(dir_stats.items(), key=lambda kv: (kv[1][0], kv[0])):
        if rel_dir == ".":
            tree_lines.append(f"- ./：{count} 个文件（根目录）")
        else:
            indent = "  " * max(0, level - 1)
            tree_lines.append(f"- {indent}{rel_dir}/：{count} 个文件")
    if tree_lines:
        lines.append("## 目录树（每行 = 目录：文件数）")
        lines.extend(tree_lines[:80])
        if len(tree_lines) > 80:
            lines.append(f"- …（还有 {len(tree_lines) - 80} 个目录未显示，可对子目录再跑 project_overview）")
    lines.append("## 文件类型（Top 8）")
    for ext, count in sorted(ext_count.items(), key=lambda kv: -kv[1])[:8]:
        lines.append(f"- {ext}：{count} 个 / {_human_size(ext_bytes[ext])}")
    if biggest:
        lines.append("## 最大的文件（Top 8）")
        for size, rel in biggest[:8]:
            lines.append(f"- {rel}（{_human_size(size)}）")
    if key_files:
        lines.append("## 关键文件（建议先读）")
        for rel, size, first in key_files[:12]:
            lines.append(f"- {rel}（{_human_size(size)}）" + (f"：{first}" if first else ""))
    if entry_files:
        lines.append("## 入口/配置候选")
        lines.append("- " + "、".join(dict.fromkeys(entry_files))[:800])
    lines.append("## 下一步建议")
    lines.append("- 看内容：read_many 支持一次读多个文件，也支持传目录/通配符")
    lines.append('  （如 read_many(paths=["src", "docs/**/*.md"])），会自动展开成文件批量读。')
    lines.append("- 目录更深：对某个子目录再跑 project_overview(path=\"子目录\", depth=4~6)，")
    lines.append("  不要一层层 list_files 反复列目录。")
    return "\n".join(lines)[:12000]


def _expand_bulk_paths(ctx: ToolContext, items: list[str], max_files: int) -> tuple[list[str], list[str]]:
    """把 read_many 的输入展开成文件列表：支持目录（递归收集文本文件）和通配符（* ? [）。"""
    files: list[str] = []
    notes: list[str] = []
    skip = set(SKIP_DIRS)
    for raw in items:
        if len(files) >= max_files:
            break
        value = raw.strip()
        if not value:
            continue
        try:
            if any(ch in value for ch in "*?["):
                base = Path(ctx.workspace)
                matched = 0
                for candidate in base.glob(value):
                    if len(files) >= max_files:
                        break
                    if not candidate.is_file() or _is_skipped(candidate, base):
                        continue
                    if candidate.suffix.lower() in BINARY_EXTS:
                        continue
                    files.append(ctx.rel(candidate))
                    matched += 1
                if not matched:
                    notes.append(f"{value}：通配符没有匹配到文本文件")
                continue
            full = ctx.resolve_read(value)
            if full.is_dir():
                matched = 0
                for root, dirs, names in os.walk(full):
                    dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
                    for name in sorted(names):
                        if len(files) >= max_files:
                            break
                        candidate = Path(root) / name
                        try:
                            if candidate.stat().st_size > 2 * 1024 * 1024:
                                continue
                        except OSError:
                            continue
                        if candidate.suffix.lower() in BINARY_EXTS:
                            continue
                        files.append(ctx.rel(candidate))
                        matched += 1
                notes.append(f"{value}：目录展开 {matched} 个文本文件")
                continue
            files.append(value)
        except ToolError as exc:
            notes.append(f"{value}：{str(exc)[:60]}")
    return files, notes


def _read_one_for_bulk(ctx: ToolContext, raw: str, per_file: int) -> tuple[str, str | None, str, bool]:
    """读单个文件，返回 (路径, 文本或 None, 编码/说明, 是否截断)。"""
    try:
        full = ctx.resolve_read(raw)
        if not full.exists():
            return raw, None, "不存在", False
        if full.is_dir():
            return raw, None, "是目录（用 project_overview / list_files）", False
        size = full.stat().st_size
        if full.suffix.lower() in BINARY_EXTS:
            return raw, None, f"二进制文件（{full.suffix}），用对应工具读", False
        if size > 2 * 1024 * 1024:
            return raw, None, f"文件太大（{_human_size(size)}），用 read_file 分段读", False
        data = full.read_bytes()
        if b"\x00" in data[:4096]:
            return raw, None, "二进制内容", False
        text, enc = _decode_text(data)
        return raw, text[:per_file], enc, len(text) > per_file
    except ToolError as exc:
        return raw, None, str(exc)[:100], False
    except OSError as exc:
        return raw, None, f"读取失败：{exc}"[:100], False


def tool_read_many(
    ctx: ToolContext,
    paths: list,
    max_chars_per_file: int = 2500,
    total_chars: int = 40000,
    max_files: int = 20,
) -> str:
    """一次读多个文本文件（最多 20 个/4 万字符）：并行读、自动跳过二进制/超大/不存在、逐个截断。

    v67.7：paths 里可以传目录（递归收集文本文件）或通配符（如 "src/**/*.py"），
    会自动展开成文件列表再批量读，省掉"列目录→逐个读"的来回。
    """
    if isinstance(paths, str):
        paths = [item.strip() for item in re.split(r"[,;\n，；]", paths) if item.strip()]
    if not isinstance(paths, list) or not paths:
        raise ToolError('paths 必须是非空数组，例如 ["README.md", "start.py", "src"]')
    try:
        max_files = max(1, min(int(max_files), 20))
        per_file = max(200, min(int(max_chars_per_file), 20000))
        total_limit = max(1000, min(int(total_chars), 200000))
    except (TypeError, ValueError):
        raise ToolError("max_chars_per_file / total_chars / max_files 必须是整数")
    raw_items = [str(item).strip() for item in paths if str(item).strip()]
    if not raw_items:
        raise ToolError("paths 为空")
    expanded, notes = _expand_bulk_paths(ctx, raw_items, max_files)
    seen: set[str] = set()
    items: list[str] = []
    for item in expanded:
        if item not in seen:
            seen.add(item)
            items.append(item)
    dropped = items[max_files:]
    items = items[:max_files]

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(6, max(1, len(items)))) as pool:
        results = list(pool.map(lambda raw: _read_one_for_bulk(ctx, raw, per_file), items))

    blocks: list[str] = []
    skipped: list[str] = []
    used = 0
    for raw, text, info, clipped in results:
        if text is None:
            skipped.append(f"{raw}：{info}")
            continue
        block = (
            f"## {raw}（{len(text)} 字符内容，{info}"
            + ("，已截断" if clipped else "") + "）\n"
            "```\n" + text + ("\n…（已截断，完整内容用 read_file 分段读）" if clipped else "") + "\n```"
        )
        if used + len(block) > total_limit:
            skipped.append(f"{raw}：（已达总字数上限 {total_limit}，本批未读）")
            continue
        used += len(block)
        blocks.append(block)

    head = (f"# 批量读取 {len(raw_items)} 项 → 展开 {len(items)} 个文件："
            f"成功 {len(blocks)}，跳过 {len(skipped)}（共 {used} 字符）")
    lines = [head]
    if notes:
        lines.append("展开说明：" + "；".join(notes[:8]))
    lines.extend(blocks)
    tails: list[str] = []
    if dropped:
        tails.append(f"一次最多读 {max_files} 个，剩余 {len(dropped)} 个未读（如 {', '.join(dropped[:5])}），可再发一批。")
    if skipped:
        tails.append("跳过：" + "；".join(skipped[:10]))
    if tails:
        lines.append("\n".join(tails))
    return "\n\n".join(lines)


def tool_ask_user(
    ctx: ToolContext,
    question: str,
    options: list | None = None,
    allow_custom: bool = True,
) -> str:
    """v68 决策卡：需要用户拍板/补充信息时，用结构化提问代替"回答末尾问一句"。

    本轮会**立即结束并等待用户回答**；用户回答进入下一轮。
    """
    text = str(question or "").strip()
    if not text:
        raise ToolError("question 不能为空：写清要用户决定什么")
    if len(text) > 1000:
        text = text[:1000] + "…"
    clean_options: list[str] = []
    for item in options or []:
        value = str(item.get("label") if isinstance(item, dict) else item).strip()
        if value and value not in clean_options:
            clean_options.append(value[:120])
        if len(clean_options) >= 8:
            break
    payload = {
        "question": text,
        "options": clean_options,
        "allow_custom": bool(allow_custom),
    }
    ctx.pending_ask = payload
    lines = ["【等待用户回答】已把问题发给用户，本轮结束等待回答；不要再重复提问。", "", "问题：" + text]
    if clean_options:
        lines.append("选项：")
        lines.extend(f"  {index}) {item}" for index, item in enumerate(clean_options, 1))
    if allow_custom:
        lines.append("（用户也可以直接输入自己的答案）")
    return "\n".join(lines)


TOOL_SCHEMAS.append({
    "type": "function",
    "function": {
        "name": "ask_user",
        "description": "需要用户拍板/补充关键信息时用结构化提问（问题+可选项），本轮会立即结束等待回答。不要只在回答末尾用文字提问。示例: {\"question\":\"要选哪个方案？\",\"options\":[\"方案A\",\"方案B\"]}",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "要用户决定/补充什么，写具体"},
                "options": {"type": "array", "items": {"type": "string"},
                            "description": "可选项（可选，最多 8 个）"},
                "allow_custom": {"type": "boolean", "description": "是否允许用户自己输入答案，默认 true"},
            },
            "required": ["question"],
        },
    },
})

TOOL_SCHEMAS.append({
    "type": "function",
    "function": {
        "name": "project_overview",
        "description": "一眼看懂整个项目/目录（支持多层）：目录树（每层目录的文件数）、文件类型统计、最大文件、关键文件、入口候选。读整个项目/多层目录前先用它，不要逐层 list_files。",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "项目根目录，默认当前工作区"},
                "depth": {"type": "integer", "description": "目录展开层数，默认 3（最多 6）"},
                "max_files": {"type": "integer", "description": "最多扫描多少文件，默认 800"},
            },
            "required": [],
        },
    },
})

TOOL_SCHEMAS.append({
    "type": "function",
    "function": {
        "name": "read_many",
        "description": "一次读多个文本文件（最多 20 个/共 4 万字符）：并行读取，自动跳过二进制/超大/不存在的，逐个截断。paths 可传文件、目录（递归收集）或通配符（如 src/**/*.py）。读很多文件时用它，不要一个个 read_file。",
        "parameters": {
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"},
                          "description": "要读的路径数组，可传文件、目录、通配符，例如 [\"README.md\", \"src\", \"docs/**/*.md\"]"},
                "max_chars_per_file": {"type": "integer", "description": "每个文件最多返回多少字符，默认 2500"},
                "total_chars": {"type": "integer", "description": "本批总字符上限，默认 40000"},
                "max_files": {"type": "integer", "description": "最多读多少个文件，默认 20（上限 20）"},
            },
            "required": ["paths"],
        },
    },
})



_HANDLERS: dict[str, Callable[..., str]] = {
    "read_file": tool_read_file,
    "append_file": tool_append_file,
    "read_pdf": tool_read_pdf,
    "read_image": tool_read_image,
    "read_office": tool_read_office,
    "find_files": tool_find_files,
    "read_archive": tool_read_archive,
    "todo_write": tool_todo_write,
    "load_skill": tool_load_skill,
    "list_skills": tool_list_skills,
    "remember": tool_remember,
    "fill_template": tool_fill_template,
    "merge_files": tool_merge_files,
    "pdf_tables": tool_pdf_tables,
    "pdf_merge": tool_pdf_merge,
    "ocr": tool_ocr,
    "history_search": tool_history_search,
    "write_file": tool_write_file,
    "edit_file": tool_edit_file,
    "list_files": tool_list_files,
    "grep": tool_grep,
    "run_shell": tool_run_shell,
    "project_overview": tool_project_overview,
    "read_many": tool_read_many,
    "ask_user": tool_ask_user,
}

VALID_TOOL_NAMES = frozenset(_HANDLERS)


_TOOL_MARKERS = (
    "</parameter>",
    "<parameter",
    "</tool_call>",
    "<tool_call>",
    "</function>",
    "<function=",
    "<|endoftext|>",
    "<|im_end|>",
    "<|python_tag|>",
    "<|tool_call|>",
    "</tool_response>",
    "<tool_response>",
)

# 长内容分块写的统一提示（截断检测 / 参数修复失败时都复用它）
def _env_chunk_chars() -> int:
    """单块建议字数：DSAGENT_WRITE_CHUNK_CHARS 可调（默认 2000，范围 500~20000）。

    调大能减少"写长文档时的模型往返次数"，但单块太大有被 max_tokens 截断的风险。
    """
    try:
        value = int((os.getenv("DSAGENT_WRITE_CHUNK_CHARS") or "2000").strip())
    except ValueError:
        value = 2000
    return max(500, min(value, 20000))


WRITE_CHUNK_CHARS = _env_chunk_chars()
MULTI_WRITE_HINT = (
    "同一条回复里可以连续发多个 write_file/append_file 调用（系统按顺序执行），"
    "一次写完多块，不必每块等结果再发下一块。"
)
CHUNK_WRITE_HINT = (
    f"输出被长度上限截断：长内容请分块写（write_file 写首块 + append_file 追加，"
    f"每块≤{WRITE_CHUNK_CHARS}字），不要一次输出全文。{MULTI_WRITE_HINT}"
)

_TRUNCATED_ARGUMENT_HINT = (
    "参数疑似截断（引号/括号未闭合，常见于被长度上限截断）。" + CHUNK_WRITE_HINT + "。"
)


def _strip_tool_markers(text: str) -> str:
    """去掉模型误输出的工具模板标签（Qwen 等模型偶尔会把 </parameter> 混进参数）。"""
    for marker in _TOOL_MARKERS:
        text = text.replace(marker, "")
    return text


def _escape_control_chars_in_strings(text: str) -> str:
    """把 JSON 字符串内部的原始换行/制表符等控制字符转义（模型常见手误）。"""
    out: list[str] = []
    in_string = False
    escaped = False
    mapping = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if ch == "\\":
                out.append(ch)
                escaped = True
                continue
            if ch == '"':
                out.append(ch)
                in_string = False
                continue
            if ord(ch) < 0x20:
                out.append(mapping.get(ch, "\\u%04x" % ord(ch)))
                continue
            out.append(ch)
        else:
            out.append(ch)
            if ch == '"':
                in_string = True
    return "".join(out)


def _extract_json_object(text: str) -> str | None:
    """从夹带说明文字的输出里截出第一个完整的 JSON 对象（字符串感知）。"""
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        ch = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def _normalize_fullwidth(text: str) -> str:
    """全角引号/花括号 → 半角（模型在中文语境下很常见）。"""
    for source, target in (
        ("“", '"'),
        ("”", '"'),
        ("‘", "'"),
        ("’", "'"),
        ("｛", "{"),
        ("｝", "}"),
    ):
        text = text.replace(source, target)
    return text


def _replace_single_quotes(text: str) -> str:
    """整段是 Python 单引号字面量时换成 JSON 双引号（不含双引号才安全）。"""
    if '"' in text:
        return text
    return text.replace("'", '"')


def _quote_unquoted_keys(text: str) -> str:
    """给 {path: "a"} 这种未加引号的 key 补引号（只在键位置补，字符串里的不动）。"""
    out: list[str] = []
    index = 0
    length = len(text)
    stack: list[str] = []
    in_string = False
    escaped = False
    expect_key = False
    while index < length:
        ch = text[index]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            index += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            expect_key = False
            index += 1
            continue
        if ch in "{[":
            stack.append(ch)
            out.append(ch)
            expect_key = ch == "{"
            index += 1
            continue
        if ch in "}]":
            if stack:
                stack.pop()
            out.append(ch)
            expect_key = False
            index += 1
            continue
        if ch == ",":
            out.append(ch)
            expect_key = bool(stack and stack[-1] == "{")
            index += 1
            continue
        if expect_key and not ch.isspace():
            cursor = index
            while cursor < length:
                probe = text[cursor]
                if probe in ':"{}[]' or probe == "'" or probe == ",":
                    break
                cursor += 1
            token = text[index:cursor].strip()
            if (
                token
                and not token.startswith('"')
                and cursor < length
                and text[cursor] == ":"
            ):
                out.append(json.dumps(token, ensure_ascii=False) + ":")
                index = cursor + 1
                expect_key = False
                continue
        out.append(ch)
        index += 1
    return "".join(out)


def _loads_lenient(text: str) -> Any:
    """解析一个值（数组/对象）：JSON 优先，其次 Python 字面量，最后容错尾逗号/全角。"""
    candidates = [text, re.sub(r",\s*([}\]])", r"\1", text), _normalize_fullwidth(text)]
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
        except TypeError:
            continue
    for candidate in candidates:
        try:
            import ast

            return ast.literal_eval(candidate)
        except (ValueError, SyntaxError):
            continue
    return None


def _parse_parameter_xml(text: str) -> dict[str, Any] | None:
    """解析旧式 <parameter name="path">a.txt</parameter> 形式。"""
    pairs = re.findall(
        r"<parameter\s+name=[\"']([^\"']+)[\"']\s*>(.*?)</parameter>", text, re.S
    )
    if not pairs:
        return None
    data: dict[str, Any] = {}
    for key, value in pairs:
        raw = value.strip()
        data[key.strip()] = _loads_lenient(raw) if raw[:1] in "[{\"'" else raw
    return data


def _looks_truncated(text: str) -> bool:
    """参数像不像被长度上限截断（括号/引号不配对）。"""
    cleaned = _strip_tool_markers(text)
    if cleaned.count("{") != cleaned.count("}"):
        return True
    if cleaned.count("[") != cleaned.count("]"):
        return True
    quote_count = 0
    escaped = False
    for ch in cleaned:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == '"':
            quote_count += 1
    return quote_count % 2 == 1


def _clean_arguments_dict(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    return {
        key: value
        for key, value in data.items()
        if isinstance(key, str) and key and "<" not in key and ">" not in key
    }


def repair_arguments(raw: str) -> dict[str, Any] | None:
    """尽力修复模型输出的非法 JSON 参数；修不了返回 None。"""
    if not raw or not raw.strip():
        return {}
    text = raw.strip()
    if "```" in text:
        text = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("```")
        ).strip()

    stripped = _strip_tool_markers(text)
    extracted = _extract_json_object(stripped) or ""
    candidates: list[str] = []

    def add(candidate: str | None) -> None:
        if candidate and candidate not in candidates:
            candidates.append(candidate)

    for base in (stripped, extracted):
        if not base:
            continue
        add(base)
        escaped = _escape_control_chars_in_strings(base)
        add(escaped)
        quoted = _normalize_fullwidth(escaped)
        add(quoted)
        single = _replace_single_quotes(quoted)
        add(single)
        add(_quote_unquoted_keys(quoted))
        add(_quote_unquoted_keys(single))
        add(re.sub(r",\s*([}\]])", r"\1", quoted))
        add(re.sub(r",\s*([}\]])", r"\1", _quote_unquoted_keys(single)))

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        cleaned = _clean_arguments_dict(data)
        if cleaned is not None:
            return cleaned

    xml_data = _parse_parameter_xml(text) or _parse_parameter_xml(stripped)
    if xml_data:
        return xml_data

    # Python 字面量兜底（单引号、True/False/None）
    for candidate in candidates[:6]:
        try:
            import ast

            data = ast.literal_eval(candidate)
        except (ValueError, SyntaxError):
            continue
        cleaned = _clean_arguments_dict(data)
        if cleaned is not None:
            return cleaned
    return None


def coerce_arguments(raw: str) -> tuple[str, str]:
    """把模型给的 arguments 变成**一定合法**的 JSON 字符串。

    返回 (规范化后的 JSON 文本, 错误信息)。错误信息为空表示解析成功（可能经过修复）。
    用于：① 存入历史前规范化，避免下一次请求被服务端 400 拒绝；② 修复旧会话。
    """
    if not raw or not isinstance(raw, str) or not raw.strip():
        return "{}", ""
    try:
        data = parse_arguments(raw)
    except ToolError as exc:
        return "{}", str(exc)
    if not isinstance(data, dict):
        return "{}", "工具参数必须是 JSON 对象"
    return json.dumps(data, ensure_ascii=False), ""


def parse_arguments(raw: str) -> dict[str, Any]:
    """解析模型给的 arguments JSON 字符串（带修复：控制字符/模板标签/尾逗号/未加引号 key）。"""
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        repaired = repair_arguments(raw)
        if repaired is None:
            hint = " " + _TRUNCATED_ARGUMENT_HINT if _looks_truncated(raw) else ""
            raise ToolError(
                "工具参数不是合法 JSON（自动修复失败）。"
                f"错误：{e}。原文：{str(raw)[:300]}。"
                "请输出严格 JSON 对象，字符串里的换行必须写成 \\n。" + hint
            ) from None
        return repaired
    if not isinstance(data, dict):
        raise ToolError(f"工具参数必须是 JSON 对象，收到：{type(data).__name__}")
    # 即使 JSON 合法，也清掉模型误加的模板标签键（如 "</parameter>"）
    cleaned = _clean_arguments_dict(data)
    return cleaned if cleaned is not None else data


# 常见路径字段名 → path
_PATH_ALIASES: dict[str, str] = {
    "file_path": "path",
    "filepath": "path",
    "filename": "path",
    "file_name": "path",
    "file": "path",
    "dir": "path",
    "directory": "path",
    "dir_path": "path",
    "folder": "path",
    "root": "path",
}

# 全工具别名表：alias（模型常写错的字段）→ canonical（当前 schema 里的真实参数名）。
# 方向绝不能反：canonical 必须来自 TOOL_SCHEMAS 的 properties，测试会逐条校验。
_ARG_ALIASES: dict[str, dict[str, str]] = {
    "ask_user": {
        "q": "question",
        "ask": "question",
        "question_text": "question",
        "text": "question",
        "msg": "question",
        "choices": "options",
        "items": "options",
        "custom": "allow_custom",
        "allow_input": "allow_custom",
    },
    "read_file": {
        **_PATH_ALIASES,
        "offset_lines": "offset",
        "start_line": "offset",
        "max_lines": "limit",
        "lines": "limit",
    },
    "write_file": {
        **_PATH_ALIASES,
        "text": "content",
        "data": "content",
        "body": "content",
        "file_content": "content",
    },
    "append_file": {
        **_PATH_ALIASES,
        "text": "content",
        "data": "content",
        "body": "content",
        "file_content": "content",
    },
    "edit_file": {
        **_PATH_ALIASES,
        "old": "old_string",
        "new": "new_string",
        "old_text": "old_string",
        "new_text": "new_string",
        "old_str": "old_string",
        "new_str": "new_string",
        "search": "old_string",
        "replace": "new_string",
        "all": "replace_all",
    },
    "list_files": {
        **_PATH_ALIASES,
        "glob": "pattern",
        "file_pattern": "pattern",
        "max": "max_results",
        "limit": "max_results",
    },
    "grep": {
        **_PATH_ALIASES,
        "keyword": "pattern",
        "query": "pattern",
        "search": "pattern",
        "regex": "pattern",
        "q": "pattern",
        "include_file": "include",
        "glob": "include",
        "ignorecase": "ignore_case",
        "max": "max_results",
        "limit": "max_results",
    },
    "read_pdf": {
        **_PATH_ALIASES,
        "pdf": "path",
        "pdf_path": "path",
        "page": "pages",
        "page_range": "pages",
        "pages_range": "pages",
        "max_pages": "max_images",
    },
    "find_files": {
        **_PATH_ALIASES,
        "file_pattern": "pattern",
        "keyword": "pattern",
        "query": "pattern",
        "name": "pattern",
        "glob": "pattern",
        "depth": "max_depth",
        "max_level": "max_depth",
        "time_budget": "timeout",
        "max": "max_results",
        "limit": "max_results",
    },
    "read_office": {
        **_PATH_ALIASES,
        "office_path": "path",
        "slides": "max_slides",
        "rows": "max_rows",
        "max_pages": "max_slides",
    },
    "todo_write": {
        "items": "todos",
        "list": "todos",
        "task_list": "todos",
        "tasks": "todos",
        "todo": "todos",
    },
    "read_archive": {
        **_PATH_ALIASES,
        "zip": "path",
        "archive": "path",
        "member_name": "member",
        "entry": "member",
        "inner_file": "member",
        "file_name": "member",
        "max_size": "max_bytes",
    },
    "load_skill": {"skill": "name", "skill_id": "name", "skill_name": "name"},
    "list_skills": {},
    "remember": {
        "text": "note",
        "content": "note",
        "memory": "note",
        "note_text": "note",
        "message": "note",
    },
    "run_shell": {
        "cmd": "command",
        "command_line": "command",
        "shell": "command",
        "script": "command",
        "shell_command": "command",
    },
    "history_search": {
        "q": "query",
        "keyword": "query",
        "search": "query",
        "term": "query",
        "max_results": "limit",
    },
    "fill_template": {
        "template_path": "template",
        "file": "template",
        "tpl": "template",
        "input": "template",
        "output_path": "output",
        "out": "output",
        "fields": "data",
        "values": "data",
        "vars": "data",
        "params": "data",
        "overwrite_output": "overwrite",
    },
    "read_image": {
        "files": "path",
        "images": "path",
        "image": "path",
        "image_path": "path",
        "img": "path",
        "max": "max_images",
    },
    "merge_files": {
        "files": "inputs",
        "paths": "inputs",
        "sources": "inputs",
        "input_files": "inputs",
        "src": "inputs",
        "out": "output",
        "output_path": "output",
        "output_file": "output",
        "headers": "with_headers",
        "overwrite_output": "overwrite",
    },
    "pdf_tables": {
        "pdf": "path",
        "pdf_path": "path",
        "page": "pages",
        "page_range": "pages",
        "output_path": "output",
        "output_file": "output",
        "max": "max_tables",
    },
    "pdf_merge": {
        "files": "inputs",
        "paths": "inputs",
        "sources": "inputs",
        "pdfs": "inputs",
        "output_path": "output",
        "out": "output",
        "output_file": "output",
        "overwrite_output": "overwrite",
    },
    "ocr": {
        "image": "path",
        "image_path": "path",
        "files": "path",
        "file": "path",
        "page": "pages",
        "page_range": "pages",
        "output_path": "output",
        "output_file": "output",
        "max": "max_files",
    },
    "task": {
        "instruction": "prompt",
        "task": "prompt",
        "goal": "prompt",
        "text": "prompt",
        "task_description": "prompt",
        "label": "description",
        "title": "description",
    },
    "task_parallel": {
        "items": "tasks",
        "list": "tasks",
        "jobs": "tasks",
        "subtasks": "tasks",
        "tasks_list": "tasks",
    },
}

_ARG_ALIASES.update({
    "project_overview": {"dir": "path", "root": "path", "folder": "path"},
    "read_many": {"files": "paths", "inputs": "paths", "file_list": "paths", "file": "paths"},
})

_NUMERIC_TYPES = {"integer", "number"}
_TRUE_WORDS = {"true", "yes", "1", "是", "y", "on", "真", "对"}
_FALSE_WORDS = {"false", "no", "0", "否", "n", "off", "假", "错"}

# 每个工具一段**简短、可解析**的正确 JSON 示例（会写进 description，并供 tool_example() 用）
_SCHEMA_EXAMPLES: dict[str, str] = {
    "read_file": '{"path":"output/a.md"}',
    "write_file": '{"path":"output/a.md","content":"..."}',
    "append_file": '{"path":"output/a.md","content":"..."}',
    "edit_file": '{"path":"output/a.md","old_string":"旧","new_string":"新"}',
    "list_files": '{"path":"output","pattern":"*.md"}',
    "grep": '{"pattern":"TODO"}',
    "read_pdf": '{"path":"output/a.pdf"}',
    "find_files": '{"pattern":"*.md"}',
    "read_office": '{"path":"output/a.docx"}',
    "todo_write": '{"todos":[{"task":"写报告"}]}',
    "read_archive": '{"path":"output/a.zip"}',
    "load_skill": '{"name":"report-writing"}',
    "list_skills": "{}",
    "remember": '{"note":"输出放 output/"}',
    "run_shell": '{"command":"Get-ChildItem"}',
    "history_search": '{"query":"关键词"}',
    "fill_template": '{"template":"output/t.docx","output":"output/o.docx","data":{}}',
    "read_image": '{"path":"output/a.png"}',
    "merge_files": '{"inputs":["output/a.md","output/b.md"],"output":"output/合并.md"}',
    "pdf_tables": '{"path":"output/a.pdf"}',
    "pdf_merge": '{"inputs":["output/a.pdf","output/b.pdf"],"output":"output/合并.pdf"}',
    "ocr": '{"path":"output/a.pdf"}',
    "task": '{"prompt":"统计文件并写报告"}',
    "task_parallel": '{"tasks":[{"prompt":"整理风险清单"}]}',
    "project_overview": '{"path": ".", "depth": 2}',
    "read_many": '{"paths": ["README.md", "start.py"]}',
    "ask_user": '{"question":"要选哪个方案？","options":["方案A","方案B"]}',
}


def tool_example(name: str) -> str:
    """返回某个工具的正确 JSON 参数示例（供文档/提示/错误消息用）。"""
    return _SCHEMA_EXAMPLES.get(name, "")


def _schema_example(name: str) -> str:
    return tool_example(name) or "{}"


def _inject_schema_examples() -> None:
    """把示例写进每个工具的 description（模型看工具列表时就能看到正确格式）。"""
    for item in TOOL_SCHEMAS + [TASK_TOOL, PARALLEL_TASK_TOOL]:
        function = item.get("function") or {}
        name = function.get("name") or ""
        example = _SCHEMA_EXAMPLES.get(name)
        if not example:
            continue
        description = (function.get("description") or "").rstrip()
        if "示例" in description:
            continue
        if description and not description.endswith(("。", "！", "？", ".", "：")):
            description += "。"
        function["description"] = description + " 示例: " + example




_inject_schema_examples()


def _schema_index() -> dict[str, dict[str, Any]]:
    """工具名 → parameters schema（延迟构建，避免定义顺序问题）。"""
    index: dict[str, dict[str, Any]] = {}
    for item in TOOL_SCHEMAS:
        function = item.get("function") or {}
        if function.get("name"):
            index[function["name"]] = function.get("parameters") or {}
    index[TASK_TOOL["function"]["name"]] = TASK_TOOL["function"].get("parameters") or {}
    index[PARALLEL_TASK_TOOL["function"]["name"]] = (
        PARALLEL_TASK_TOOL["function"].get("parameters") or {}
    )
    return index


def _to_number(text: str, expected: str) -> int | float | None:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        if expected == "integer":
            return int(stripped)
        return float(stripped) if any(mark in stripped for mark in ".eE") else int(stripped)
    except ValueError:
        pass
    try:
        number = float(stripped)
    except ValueError:
        return None
    if expected == "integer":
        return int(number) if number.is_integer() else None
    return number


def _to_array(value: Any, spec: dict[str, Any]) -> list[Any] | None:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text[0] in "[{":
        parsed = _loads_lenient(text)
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            return [parsed]
    parts = [item.strip() for item in re.split(r"[,;，；\n]", text) if item.strip()]
    return parts or None


def _to_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text[0] in "{[":
        parsed = _loads_lenient(text)
        return parsed if isinstance(parsed, dict) else None
    pairs: dict[str, Any] = {}
    for part in re.split(r"[,;，；\n]", text):
        part = part.strip()
        if not part:
            continue
        match = re.match(r"^[\"']?([^\"'=:：]+?)[\"']?\s*[=:：]\s*(.*)$", part)
        if not match:
            return None
        pairs[match.group(1).strip()] = match.group(2).strip()
    return pairs or None


def normalize_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """按 schema 做轻量纠正：字段别名、类型纠正（数字/布尔/数组/对象）、路径去空白。"""
    if not isinstance(arguments, dict):
        return {}
    schema = _schema_index().get(name) or {}
    properties = schema.get("properties") or {}
    normalized = dict(arguments)

    for alias, canonical in (_ARG_ALIASES.get(name) or {}).items():
        if alias not in normalized:
            continue
        value = normalized.pop(alias)
        if canonical not in normalized:
            normalized[canonical] = value

    for key, value in list(normalized.items()):
        spec = properties.get(key) or {}
        expected = spec.get("type")
        if isinstance(expected, list):
            expected = next((item for item in expected if item != "null"), None)
        if expected in _NUMERIC_TYPES and isinstance(value, str):
            converted = _to_number(value, expected)
            if converted is not None:
                normalized[key] = converted
        elif expected == "boolean" and isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in _TRUE_WORDS:
                normalized[key] = True
            elif lowered in _FALSE_WORDS:
                normalized[key] = False
        elif expected == "array":
            converted = _to_array(value, spec)
            if converted is not None:
                normalized[key] = converted
        elif expected == "object":
            converted = _to_object(value)
            if converted is not None:
                normalized[key] = converted
        elif isinstance(value, str) and key in ("path", "member", "pattern", "name"):
            stripped = value.strip()
            if stripped:
                normalized[key] = stripped
    return normalized


def _zh_schema_message(error: Any) -> str:
    """jsonschema 英文报错 → 简短中文（保留英文类型名，方便模型照着改）。"""
    message = str(getattr(error, "message", error))
    match = re.search(r"is not of type '([^']+)'", message)
    if match:
        expected = match.group(1)
        zh = {
            "integer": "整数",
            "number": "数字",
            "string": "字符串",
            "boolean": "布尔值",
            "array": "数组",
            "object": "对象",
            "null": "空值",
        }.get(expected, expected)
        instance = getattr(error, "instance", None)
        received = type(instance).__name__
        if isinstance(instance, str):
            received = f"字符串 {instance[:20]!r}"
        return f"应为 {expected}（{zh}），收到 {received}"
    match = re.search(r"is not one of \[(.*?)\]", message, re.S)
    if match:
        return f"取值必须是 {match.group(1)}"
    if "is a required property" in message:
        return "缺少必填字段"
    if "is not valid under any of the given schemas" in message:
        return "类型不符合允许的形式"
    return message[:120]


def _suggest_tool(name: str, arguments: dict[str, Any]) -> str:
    """参数看起来更像另一个工具时给出建议（不自动执行）。"""
    index = _schema_index()
    own_properties = set(((index.get(name) or {}).get("properties") or {}).keys())
    own_hits = len(set(arguments) & own_properties)
    best = ""
    best_score = 0
    for other, schema in index.items():
        if other == name:
            continue
        properties = set((schema.get("properties") or {}).keys())
        required = set(schema.get("required") or [])
        if not required:
            continue
        hits = len(set(arguments) & properties)
        if hits == 0:
            continue
        score = hits + (2 if required <= set(arguments) else 0)
        if score > best_score and score > own_hits:
            best = other
            best_score = score
    return best


def _suggest_tool_name(name: str) -> str:
    """未知工具名 → 提示最接近的可用工具。"""
    import difflib

    candidates = sorted(set(_HANDLERS) | {"task", "task_parallel"})
    matches = difflib.get_close_matches(name, candidates, n=1, cutoff=0.6)
    return matches[0] if matches else ""


_VALIDATOR_CACHE: dict[str, Any] = {}


def _validator_for(name: str, schema: dict[str, Any]):
    """按工具缓存 jsonschema 校验器（v67.3 提速；jsonschema 不可用时返回 None）。"""
    if _Draft7Validator is None:
        return None
    validator = _VALIDATOR_CACHE.get(name)
    if validator is None:
        try:
            validator = _Draft7Validator(schema)
        except Exception:  # noqa: BLE001
            return None
        _VALIDATOR_CACHE[name] = validator
    return validator


def validate_arguments(name: str, arguments: dict[str, Any]) -> str:
    """按工具 JSON Schema 校验参数；返回错误说明（空字符串=通过）。

    错误文案统一带「允许字段 + 正确 JSON 示例」，对模型可操作。
    v67.3：jsonschema 校验器按工具缓存（避免每次调用都 import + 新建校验器）。
    """
    schema = _schema_index().get(name)
    if not schema:
        return ""
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    allowed = "、".join(properties.keys())
    example = _schema_example(name)
    missing = [field for field in required if field not in arguments]
    unknown = [field for field in arguments if field not in properties]
    if missing:
        suggestion = _suggest_tool(name, arguments)
        text = (
            f"工具 {name} 缺少必填参数：{'、'.join(missing)}。"
            f"可用参数：{allowed}。"
            f"示例：{example}。"
            f"你传的是：{list(arguments.keys()) or '空参数'}。"
        )
        if suggestion:
            text += f" 你传的参数看起来是给 {suggestion} 用的，请改用 {suggestion}。"
        return text
    if unknown:
        suggestion = _suggest_tool(name, arguments)
        text = (
            f"工具 {name} 参数不合法：不认识参数 {'、'.join(unknown)}。"
            f"只接受：{allowed}。"
            f"示例：{example}。"
        )
        if suggestion:
            text += f" 如果你要调用 {suggestion}，请改用那个工具。"
        return text
    try:
        validator = _validator_for(name, schema)
        if validator is None:
            return ""
        errors = sorted(validator.iter_errors(arguments), key=lambda item: list(item.path))
    except Exception:  # jsonschema 不可用时跳过严格校验
        return ""
    if not errors:
        return ""
    first = errors[0]
    location = ".".join(str(part) for part in first.path) or "参数"
    reason = _zh_schema_message(first)
    return (
        f"工具 {name} 参数不合法：{location} {reason}。"
        f"允许字段：{allowed}。"
        f"示例：{example}。"
    )


def execute_tool(ctx: ToolContext, name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    """返回 (是否成功, 结果文本)。异常统一转成给模型看的错误文本。"""
    handler = _HANDLERS.get(name)
    if handler is None:
        suggestion = _suggest_tool_name(name)
        hint = f" 你是不是想调用 {suggestion}？" if suggestion else ""
        return False, (
            f"错误：不存在名为 {name!r} 的工具。{hint}"
            f"可用工具：{', '.join(sorted(_HANDLERS))}"
        )
    arguments = normalize_arguments(name, arguments)
    schema_error = validate_arguments(name, arguments)
    if schema_error:
        return False, f"错误：{schema_error}请按上面的字段名重新调用。"
    try:
        return True, handler(ctx, **arguments)
    except ToolError as e:
        return False, f"错误：{e}"
    except TypeError as e:
        return False, f"错误：工具 {name} 的参数不匹配 —— {e}"
    except Exception as e:  # 兜底：绝不让工具异常把整个 agent 打挂
        return False, f"错误：{type(e).__name__}: {e}"


def approval_detail(name: str, arguments: dict[str, Any]) -> str:
    """生成给人看的操作摘要。"""
    if name == "read_pdf":
        return f"读取 PDF {arguments.get('path')}（页={arguments.get('pages', 'all')}, mode={arguments.get('mode', 'auto')}）"
    if name == "run_shell":
        return arguments.get("command", "")
    if name == "write_file":
        content = str(arguments.get("content", ""))
        preview = content[:400] + ("\n..." if len(content) > 400 else "")
        return f"写入 {arguments.get('path')}（{len(content)} 字符）\n{preview}"
    if name == "append_file":
        content = str(arguments.get("content", ""))
        preview = content[:400] + ("\n..." if len(content) > 400 else "")
        return f"追加到 {arguments.get('path')}（{len(content)} 字符）\n{preview}"
    if name == "edit_file":
        old = str(arguments.get("old_string", ""))[:300]
        new = str(arguments.get("new_string", ""))[:300]
        return f"修改 {arguments.get('path')}\n- 旧：{old}\n+ 新：{new}"
    return json.dumps(arguments, ensure_ascii=False)[:400]
