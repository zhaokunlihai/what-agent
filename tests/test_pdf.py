"""PDF 解析测试：文本层 + 图片页渲染。

用法：python tests/test_pdf.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
from what.pdf import PdfError, extract_pdf, parse_pages  # noqa: E402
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


def build_pdf(path: pathlib.Path) -> None:
    """造一个 2 页 PDF：第 1 页纯文本，第 2 页嵌一张带文字的图片。"""
    import fitz
    from PIL import Image, ImageDraw, ImageFont

    # 造一张图片（图里写字）
    img = Image.new("RGB", (900, 360), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 42)
    except OSError:
        font = ImageFont.load_default()
    draw.text((40, 50), "图片里的秘密编号：6789", fill="black", font=font)
    draw.text((40, 160), "基金经理：张三  观点：看好锂矿", fill=(180, 0, 0), font=font)
    img_path = path.parent / "_pdf_test_image.png"
    img.save(img_path)

    doc = fitz.open()
    page1 = doc.new_page()
    try:
        page1.insert_text((72, 100), "第一页 文本层：这是一份基金经理内部观点周报。", fontsize=15, fontname="china-s")
    except Exception:
        page1.insert_text((72, 100), "Page1 text layer: fund manager weekly report.", fontsize=15)
    page2 = doc.new_page()
    page2.insert_image(fitz.Rect(60, 60, 540, 260), filename=str(img_path))
    doc.save(str(path))
    doc.close()
    img_path.unlink(missing_ok=True)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_pdf_"))
    pdf_path = tmp / "report.pdf"
    build_pdf(pdf_path)
    print(f"测试 PDF: {pdf_path} ({pdf_path.stat().st_size} bytes)")

    print("\n== 1. 页码范围解析 ==")
    check("all", parse_pages("all", 5) == [0, 1, 2, 3, 4])
    check("单页", parse_pages("2", 5) == [1])
    check("区间", parse_pages("2-3", 5) == [1, 2])
    check("混合+去重+越界", parse_pages("1,3,3-10", 5) == [0, 2, 3, 4])
    try:
        parse_pages("9-12", 3)
        check("全部越界应报错", False)
    except PdfError:
        check("全部越界应报错", True)

    print("\n== 2. extract_pdf ==")
    result = extract_pdf(pdf_path, pages_spec="all", mode="auto", max_images=4, cache_dir=tmp / "img")
    check("页数正确", result["page_count"] == 2, str(result["page_count"]))
    check("抽到文本层", "第一页" in result["text"] or "Page1" in result["text"], result["text"][:60])
    check("图片页被渲染", len(result["images"]) >= 1, str([p.name for p in result["images"]]))
    check("渲染文件真实存在", all(p.is_file() and p.stat().st_size > 1000 for p in result["images"]))
    check("第 2 页有渲染标记", 2 in result["rendered"], str(result["rendered"]))

    print("\n== 3. mode 参数 ==")
    text_only = extract_pdf(pdf_path, mode="text", cache_dir=tmp / "img2")
    check("mode=text 不渲染图片", len(text_only["images"]) == 0)
    all_img = extract_pdf(pdf_path, mode="images", max_images=2, cache_dir=tmp / "img3")
    check("mode=images 每页都渲染", len(all_img["images"]) == 2, str(len(all_img["images"])))
    limited = extract_pdf(pdf_path, mode="images", max_images=1, cache_dir=tmp / "img4")
    check("max_images 生效", len(limited["images"]) == 1)

    print("\n== 4. 注册为工具（含图片注入） ==")
    cfg = Config(workspace=tmp, api_key="test")
    ctx = ToolContext(cfg)
    ok, out = execute_tool(ctx, "read_pdf", {"path": "report.pdf", "pages": "2", "mode": "auto"})
    check("工具调用成功", ok, out[:80])
    check("返回带图片提示", "已附上" in out, out[:80])
    check("图片进入 images_out", len(ctx.images_out) == 1, str(len(ctx.images_out)))
    check("图片是可用的 data url", ctx.images_out[0]["data_url"].startswith("data:image/png;base64,"))
    check("图片带来源标记", "PDF" in ctx.images_out[0].get("source", ""))

    print("\n== 5. 错误处理 ==")
    ok, out = execute_tool(ctx, "read_pdf", {"path": "nope.pdf"})
    check("不存在的 PDF 报错", (not ok) and ("不存在" in out or "找不到" in out), out[:60])
    txt = tmp / "a.txt"
    txt.write_text("hello", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_pdf", {"path": "a.txt"})
    check("非 PDF 报错", (not ok) and "不是 PDF" in out, out[:60])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
