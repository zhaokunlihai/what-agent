"""PDF 解析：文本层 + 页面渲染成图片（喂给多模态模型）。

设计取舍：
- 有文本层的 PDF → 直接抽文本，便宜又快。
- 扫描件 / 图片型页面 → 把整页渲染成 PNG，交给多模态模型直接"看"。
  比 OCR 更强：表格结构、K 线图、截图里的文字/数字都能理解。
- 只渲染需要的页，默认最多 4 张，避免一条消息塞爆。
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_MAX_IMAGES = 4
DEFAULT_DPI = 140


class PdfError(Exception):
    pass


def parse_pages(spec: str | None, page_count: int) -> list[int]:
    """解析页码范围：'all' / '1' / '1-3' / '1,3,5' / '2-4,7'。返回 0-based 页索引。"""
    if not spec or str(spec).strip().lower() in ("all", "*", ""):
        return list(range(page_count))
    out: list[int] = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                start_s, end_s = part.split("-", 1)
                start = int(start_s)
                end = int(end_s)
                out.extend(range(start - 1, end))
            else:
                out.append(int(part) - 1)
        except ValueError:
            raise PdfError(f"页码范围写法不对：{part!r}（示例：1-3,5）") from None
    seen: set[int] = set()
    pages: list[int] = []
    for index in out:
        if 0 <= index < page_count and index not in seen:
            seen.add(index)
            pages.append(index)
    if not pages:
        raise PdfError(f"页码范围 {spec!r} 在 1-{page_count} 页里没有匹配项")
    return pages


def _tables_markdown(page, max_tables: int = 5, max_rows: int = 30) -> tuple[list[str], int]:
    """从 PDF 页里抽表格转 markdown（PyMuPDF 1.23+ 的 find_tables）。"""
    try:
        finder = page.find_tables()
    except Exception:
        return [], 0
    blocks: list[str] = []
    count = 0
    for table in list(getattr(finder, "tables", []))[:max_tables]:
        try:
            data = table.extract()
        except Exception:
            continue
        rows = [row for row in data if any((cell or "").strip() for cell in row)]
        if len(rows) < 2:
            continue
        count += 1
        width = max(len(row) for row in rows)
        lines = []
        for index, row in enumerate(rows[:max_rows]):
            cells = [
                str(cell or "").replace("|", "\\|").replace("\n", " ").strip()
                for cell in row
            ]
            cells += [""] * (width - len(cells))
            lines.append("| " + " | ".join(cells) + " |")
            if index == 0:
                lines.append("| " + " | ".join(["---"] * width) + " |")
        blocks.append(f"（自动识别的表格 {count}）\n" + "\n".join(lines))
    return blocks, count


def _page_table_count(page) -> int:
    try:
        finder = page.find_tables()
    except Exception:
        return 0
    return len(list(getattr(finder, "tables", []) or []))


def extract_pdf(
    path: Path,
    pages_spec: str | None = None,
    mode: str = "auto",
    max_images: int = DEFAULT_MAX_IMAGES,
    dpi: int = DEFAULT_DPI,
    cache_dir: Path | None = None,
) -> dict:
    """返回 {page_count, pages, text, images:[Path], rendered:[页号]}。"""
    try:
        import fitz  # PyMuPDF
    except ImportError as e:  # pragma: no cover
        raise PdfError("没有安装 PyMuPDF，无法解析 PDF（pip install pymupdf）") from e

    if not path.is_file():
        raise PdfError(f"PDF 不存在：{path}")
    if path.suffix.lower() != ".pdf":
        raise PdfError(f"不是 PDF 文件：{path.name}")

    mode = (mode or "auto").lower()
    if mode not in ("auto", "text", "images", "outline"):
        raise PdfError(f"mode 只能是 auto / text / images / outline，收到 {mode!r}")

    cache_dir = cache_dir or (path.parent / ".what_images")
    try:
        doc = fitz.open(str(path))
    except Exception as e:
        raise PdfError(f"打不开 PDF（可能已损坏或加密）：{e}") from e

    try:
        page_count = doc.page_count
        if page_count == 0:
            raise PdfError("PDF 里没有任何页面")
        indexes = parse_pages(pages_spec, page_count)
        max_images = max(0, min(int(max_images), 12))

        # 大 PDF 没指定页范围时自动先给大纲，避免一次渲染/抽取太多内容
        if (
            mode == "auto"
            and page_count > 10
            and str(pages_spec or "all").strip().lower() in ("", "all")
        ):
            mode = "outline"

        # 大纲模式：只给每页字数/图片数/首行，不渲染图片（省 token 的第一步）
        if mode == "outline":
            lines = [f"# {path.name}（共 {page_count} 页，大纲模式）"]
            for index in indexes:
                page = doc[index]
                try:
                    text = (page.get_text("text") or "").strip()
                except Exception:
                    text = ""
                try:
                    image_count = len(page.get_images(full=True))
                except Exception:
                    image_count = 0
                first_line = ""
                for line in text.splitlines():
                    if line.strip():
                        first_line = line.strip()[:40]
                        break
                chars = len(text)
                table_count = _page_table_count(page)
                kind = "文本页" if chars >= 30 else ("图片/扫描页" if image_count else "空白页")
                if table_count:
                    kind = "表格页" if chars < 30 else "文本+表格页"
                lines.append(
                    f"- 第 {index + 1} 页：{kind}，{chars} 字，{image_count} 张图"
                    + (f"，表格 {table_count} 个" if table_count else "")
                    + (f"，首行：{first_line}" if first_line else "")
                )
            return {
                "page_count": page_count,
                "pages": [i + 1 for i in indexes],
                "text": "\n".join(lines),
                "images": [],
                "rendered": [],
                "notes": ["大纲模式：先看结构，需要内容时再用 mode='text' 或 'auto' 读指定页"],
            }

        text_blocks: list[str] = []
        images: list[Path] = []
        rendered: list[int] = []
        notes: list[str] = []
        decisions: list[str] = []

        for index in indexes:
            page = doc[index]
            page_no = index + 1
            try:
                text = page.get_text("text") or ""
            except Exception:
                text = ""
            chars = len(text.strip())
            has_images = False
            try:
                has_images = bool(page.get_images(full=True))
            except Exception:
                pass

            # 智能表格：有文本层就抽表格（markdown），不额外依赖
            table_blocks: list[str] = []
            table_count = 0
            if mode in ("auto", "text") and chars:
                table_blocks, table_count = _tables_markdown(page)
                if table_count:
                    decisions.append(f"第{page_no}页表格×{table_count}")

            want_image = mode == "images"
            decision = "图片"
            if mode == "auto":
                if chars < 30 and has_images:
                    want_image = True
                    decision = "扫描件→渲染图片"
                elif chars < 200 and has_images and table_count == 0:
                    want_image = True
                    decision = "图片/图表页→渲染"
                else:
                    want_image = False
                    decision = "文本层" + ("+表格" if table_count else "")
            elif mode == "text":
                want_image = False
                decision = "文本层"
            if mode != "images":
                decisions.append(f"第{page_no}页{decision}")

            image_note = ""
            if want_image:
                if len(images) >= max_images:
                    image_note = f"\n（本页有图片，但已达 {max_images} 张上限，未渲染）"
                else:
                    try:
                        cache_dir.mkdir(parents=True, exist_ok=True)
                        target = cache_dir / f"{path.stem}-p{page_no}.png"
                        pixmap = page.get_pixmap(dpi=max(72, min(int(dpi), 300)))
                        pixmap.save(str(target))
                        images.append(target)
                        rendered.append(page_no)
                        image_note = f"\n（已渲染本页为图片：第 {page_no} 页）"
                    except Exception as e:
                        image_note = f"\n（本页渲染失败：{type(e).__name__}）"

            body = text.strip()
            if not body:
                body = "（本页没有文本层，可能是扫描件或纯图片）"
            if table_blocks:
                body += "\n\n" + "\n\n".join(table_blocks)
            text_blocks.append(f"--- 第 {page_no} 页 ---\n{body}{image_note}")

        if decisions:
            notes.append("自动判断：" + "；".join(decisions[:12]))

        if mode == "text" and any(
            not (doc[i].get_text("text") or "").strip() for i in indexes
        ):
            notes.append("部分页面没有文本层（扫描件），可加 mode='images' 渲染成图片再看")

        return {
            "page_count": page_count,
            "pages": [i + 1 for i in indexes],
            "text": "\n\n".join(text_blocks),
            "images": images,
            "rendered": rendered,
            "notes": notes,
        }
    finally:
        doc.close()
