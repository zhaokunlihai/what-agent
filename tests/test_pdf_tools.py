"""PDF 表格抽取（pdfplumber）与 PDF 合并（pypdf）测试。"""
from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fitz

from dsagent.config import Config
from dsagent.tools import ToolContext, ToolError, tool_pdf_merge, tool_pdf_tables

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def make_table_pdf(path: pathlib.Path, rows: list[list[str]]) -> None:
    doc = fitz.open()
    page = doc.new_page(width=500, height=300)
    x0, y0, cell_w, cell_h = 40, 60, 140, 30
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            rect = fitz.Rect(x0 + c * cell_w, y0 + r * cell_h,
                             x0 + (c + 1) * cell_w, y0 + (r + 1) * cell_h)
            page.draw_rect(rect, color=(0, 0, 0), width=1)
            page.insert_text((rect.x0 + 6, rect.y0 + 20), text, fontsize=11)
    doc.save(str(path))
    doc.close()


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_pdf_"))
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)

    # ---------- PDF 表格抽取 ----------
    table_pdf = tmp / "清单.pdf"
    make_table_pdf(table_pdf, [
        ["Customer", "Product", "Amount"],
        ["Alice", "FundA", "100"],
        ["Bob", "FundB", "200"],
    ])
    result = tool_pdf_tables(ctx, "清单.pdf")
    out = tmp / "output" / "pdf_tables" / "清单_表格.xlsx"
    check("识别到表格", "共识别" in result, result[:60])
    check("表格内容进入预览", "Alice" in result and "FundA" in result)
    check("Excel 已生成", out.is_file(), str(out))
    if out.is_file():
        import openpyxl

        wb = openpyxl.load_workbook(str(out))
        values = [cell.value for row in wb.active.iter_rows() for cell in row]
        check("Excel 内容正确", "Alice" in values and "Amount" in values, str(values[:6]))
    try:
        tool_pdf_tables(ctx, "不存在.pdf")
        check("不存在文件报错", False)
    except ToolError:
        check("不存在文件报错", True)

    # ---------- PDF 合并 ----------
    pdf1 = tmp / "a.pdf"
    pdf2 = tmp / "b.pdf"
    make_table_pdf(pdf1, [["A1", "A2"], ["A3", "A4"]])
    make_table_pdf(pdf2, [["B1", "B2"], ["B3", "B4"]])
    tool_pdf_merge(ctx, ["a.pdf", "b.pdf"], "合并.pdf")
    merged = fitz.open(str(tmp / "合并.pdf"))
    check("合并成功", merged.page_count == 2, str(merged.page_count))
    merged.close()
    try:
        tool_pdf_merge(ctx, ["a.pdf", "b.pdf"], "合并.pdf")
        check("覆盖保护", False)
    except ToolError:
        check("覆盖保护", True)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
