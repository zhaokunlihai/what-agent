"""PDF 表格智能选择测试。

用法：python tests/test_pdf_smart.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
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


def main() -> int:
    import fitz
    from PIL import Image

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_pdfsmart_"))
    ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=True))

    print("\n== 1. 造一个 3 页 PDF：文本页 / 图片页 / 表格页 ==")
    png = tmp / "blue.png"
    Image.new("RGB", (300, 200), (0, 0, 255)).save(png)

    doc = fitz.open()
    page1 = doc.new_page()
    for index in range(20):
        page1.insert_text((72, 80 + index * 16), f"Text page line {index + 1}: this is body content.")

    page2 = doc.new_page()
    page2.insert_image(fitz.Rect(50, 50, 350, 250), filename=str(png))

    page3 = doc.new_page()
    # 画 3x3 表格（线条 + 单元格文字），让 find_tables 能识别
    xs = [72, 200, 330, 460]
    ys = [80, 110, 140, 170]
    for x in xs:
        page3.draw_line(fitz.Point(x, ys[0]), fitz.Point(x, ys[-1]))
    for y in ys:
        page3.draw_line(fitz.Point(xs[0], y), fitz.Point(xs[-1], y))
    headers = ["Metric", "2025", "2026"]
    rows = [["NIM", "1.8%", "1.9%"], ["NPL", "1.2%", "1.1%"]]
    for col, text in enumerate(headers):
        page3.insert_text((xs[col] + 5, ys[0] + 20), text)
    for r, row in enumerate(rows):
        for col, text in enumerate(row):
            page3.insert_text((xs[col] + 5, ys[r + 1] + 20), text)
    doc.save(str(tmp / "smart.pdf"))

    print("\n== 2. auto 模式：每页自动判断 ==")
    ok, out = execute_tool(ctx, "read_pdf", {"path": "smart.pdf"})
    check("读取成功", ok, out[:80])
    check("文本页抽出正文", "Text page line 1" in out, out[:80])
    check("有自动判断说明", "自动判断" in out, out[:120])
    check("图片页被渲染", "已渲染本页为图片" in out, out[-200:])
    check("表格页识别出表格", "自动识别的表格" in out, out[-300:])
    check("表格转成 markdown", "| Metric |" in out or "| NIM |" in out, out[-300:])

    print("\n== 3. outline 模式也报表格 ==")
    ok, out2 = execute_tool(ctx, "read_pdf", {"path": "smart.pdf", "mode": "outline"})
    check("大纲成功", ok)
    check("大纲标注表格", "表格" in out2, out2[:300])

    print("\n== 4. text 模式不渲染图片 ==")
    ok, out3 = execute_tool(ctx, "read_pdf", {"path": "smart.pdf", "mode": "text"})
    check("text 模式成功", ok)
    check("text 模式不附图片说明", "已渲染本页为图片" not in out3, out3[-150:])

    print("\n== 5. 图片数上限生效 ==")
    ok, out4 = execute_tool(ctx, "read_pdf", {"path": "smart.pdf", "max_images": 0})
    check("max_images=0 不渲染", ok and "已渲染本页为图片" not in out4, out4[-150:])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
