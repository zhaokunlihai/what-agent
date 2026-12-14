"""Office 图表理解测试（PPT/Word/Excel 图表转数据表）。

用法：python tests/test_office_charts.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
from what.tools import (  # noqa: E402
    ToolContext,
    _chart_xml_to_markdown,
    execute_tool,
)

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


CHART_XML = """<?xml version="1.0" encoding="UTF-8"?>
<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">
 <c:chart><c:plotArea><c:barChart><c:ser><c:idx val="0"/>
  <c:tx><c:strRef><c:strCache><c:pt idx="0"><c:v>Sales</c:v></c:pt></c:strCache></c:strRef></c:tx>
  <c:cat><c:strRef><c:strCache>
    <c:pt idx="0"><c:v>Q1</c:v></c:pt><c:pt idx="1"><c:v>Q2</c:v></c:pt>
  </c:strCache></c:strRef></c:cat>
  <c:val><c:numRef><c:numCache>
    <c:pt idx="0"><c:v>10</c:v></c:pt><c:pt idx="1"><c:v>20</c:v></c:pt>
  </c:numCache></c:numRef></c:val>
 </c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>"""


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_chart_"))
    ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=True))

    print("\n== 1. chart XML 解析（docx 内嵌图表） ==")
    markdown = _chart_xml_to_markdown(CHART_XML)
    check("能解析出系列", "Sales" in markdown, markdown[:80])
    check("能解析分类", "Q1" in markdown and "Q2" in markdown, markdown[:80])
    check("能解析数值", "10" in markdown and "20" in markdown, markdown[:80])
    check("坏 XML 返回空", _chart_xml_to_markdown("<坏掉>") == "")

    print("\n== 2. PPT 图表 ==")
    try:
        from pptx import Presentation
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.util import Inches

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = "Sales chart"
        data = CategoryChartData()
        data.categories = ["Q1", "Q2", "Q3"]
        data.add_series("Sales", (10, 20, 30))
        slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2),
                               Inches(5), Inches(3), data)
        prs.save(str(tmp / "chart.pptx"))

        ok, out = execute_tool(ctx, "read_office", {"path": "chart.pptx", "mode": "charts"})
        check("PPT charts 模式成功", ok, out[:80])
        check("PPT 识别图表", "图表 1" in out, out[:120])
        check("PPT 图表分类", "Q1" in out and "Q3" in out, out[:150])
        check("PPT 图表系列数值", "Sales" in out and "30" in out, out[:200])

        ok, outline = execute_tool(ctx, "read_office", {"path": "chart.pptx"})
        check("PPT 大纲标出图表数", ok and "图表 1 个" in outline, outline[:150])

        ok, full = execute_tool(ctx, "read_office", {"path": "chart.pptx", "mode": "full"})
        check("PPT full 带图表数据", ok and "图表数据" in full and "Q2" in full, full[:200])
    except Exception as exc:  # noqa: BLE001
        check("PPT 图表测试可运行", False, f"{type(exc).__name__}: {exc}")

    print("\n== 3. Excel 图表 ==")
    try:
        import openpyxl
        from openpyxl.chart import BarChart, Reference

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Quarter", "Sales"])
        for row in [("Q1", 10), ("Q2", 20), ("Q3", 30)]:
            ws.append(row)
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=4), titles_from_data=True)
        chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=4))
        ws.add_chart(chart, "E2")
        wb.save(str(tmp / "chart.xlsx"))

        ok, out = execute_tool(ctx, "read_office", {"path": "chart.xlsx", "mode": "charts"})
        check("Excel charts 模式成功", ok and "1 个图表" in out, out[:100])

        ok, outline = execute_tool(ctx, "read_office", {"path": "chart.xlsx"})
        check("Excel 大纲标出图表", ok and "图表" in outline, outline[:200])
    except Exception as exc:  # noqa: BLE001
        check("Excel 图表测试可运行", False, f"{type(exc).__name__}: {exc}")

    print("\n== 4. Word 没有图表时正常 ==")
    try:
        from docx import Document

        document = Document()
        document.add_heading("Report", level=1)
        document.add_paragraph("body text")
        document.save(str(tmp / "plain.docx"))
        ok, out = execute_tool(ctx, "read_office", {"path": "plain.docx"})
        check("普通 docx 大纲成功", ok and "Report" in out, out[:80])
        ok, out = execute_tool(ctx, "read_office", {"path": "plain.docx", "mode": "charts"})
        check("docx charts 模式无图不崩", ok and "没有可读取的图表" in out, out[:100])
    except Exception as exc:  # noqa: BLE001
        check("Word 图表测试可运行", False, f"{type(exc).__name__}: {exc}")

    print("\n== 5. 非法 mode ==")
    ok, out = execute_tool(ctx, "read_office", {"path": "chart.pptx", "mode": "bad"})
    check("非法 mode 有提示", (not ok) and ("is not one of" in out or "mode" in out), out[:80])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
