"""Office 读取 + 限时找文件 测试。

用法：python tests/test_office.py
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


def build_pptx(path: pathlib.Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide1 = prs.slides.add_slide(prs.slide_layouts[5])
    slide1.shapes.title.text = "第7章 Hive数据仓库工具"
    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "Hive 优缺点"
    textbox = slide2.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    textbox.text_frame.text = "优点：支持标准 SQL\n缺点：延迟高"
    slide3 = prs.slides.add_slide(prs.slide_layouts[5])
    slide3.shapes.title.text = "数据存储"
    table = slide3.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    table.cell(0, 0).text = "概念"
    table.cell(0, 1).text = "说明"
    table.cell(1, 0).text = "分区"
    table.cell(1, 1).text = "按列值划分目录"
    prs.save(str(path))


def main() -> int:
    from docx import Document
    from openpyxl import Workbook

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_office_"))
    cfg = Config(workspace=tmp, api_key="test", allow_outside=True)
    ctx = ToolContext(cfg)
    print(f"临时目录: {tmp}")

    print("\n== 1. 读 pptx ==")
    pptx_path = tmp / "第7章 Hive数据仓库工具.pptx"
    build_pptx(pptx_path)
    ok, out = execute_tool(ctx, "read_office", {"path": str(pptx_path), "mode": "full"})
    check("调用成功", ok, out[:80])
    check("有总页数", "共 3 页" in out, out.splitlines()[0] if out else "")
    check("第1页标题", "第7章 Hive数据仓库工具" in out)
    check("第2页正文", "支持标准 SQL" in out)
    check("第3页表格", "分区" in out and "按列值划分目录" in out)
    check("页号标注", "第 2 页" in out and "第 3 页" in out)

    print("\n== 2. 读 docx ==")
    docx_path = tmp / "说明.docx"
    doc = Document()
    doc.add_paragraph("第一段：项目说明")
    doc.add_paragraph("第二段：数据仓库")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "字段"
    table.cell(0, 1).text = "含义"
    table.cell(1, 0).text = "hive"
    table.cell(1, 1).text = "数据仓库工具"
    doc.save(str(docx_path))
    ok, out = execute_tool(ctx, "read_office", {"path": str(docx_path), "mode": "full"})
    check("调用成功", ok, out[:60])
    check("段落提取", "第一段：项目说明" in out and "第二段：数据仓库" in out)
    check("表格提取", "hive" in out and "数据仓库工具" in out)

    print("\n== 3. 读 xlsx ==")
    xlsx_path = tmp / "数据.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "观点"
    ws.append(["经理", "股票", "立场"])
    ws.append(["张三", "某锂矿", "看好"])
    wb.save(str(xlsx_path))
    ok, out = execute_tool(ctx, "read_office", {"path": str(xlsx_path), "mode": "full"})
    check("调用成功", ok, out[:60])
    check("工作表名", "观点" in out)
    check("数据行", "张三" in out and "某锂矿" in out)

    print("\n== 4. 错误处理 ==")
    ok, out = execute_tool(ctx, "read_office", {"path": "nope.pptx"})
    check("文件不存在报错", (not ok) and ("不存在" in out or "找不到" in out), out[:60])
    txt = tmp / "a.txt"
    txt.write_text("x", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_office", {"path": "a.txt"})
    check("不支持格式报错", (not ok) and "只支持" in out, out[:60])
    pdf = tmp / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    ok, out = execute_tool(ctx, "read_office", {"path": "x.pdf"})
    check("PDF 提示用 read_pdf", (not ok) and "read_pdf" in out, out[:60])

    print("\n== 5. find_files 限深度/限时 ==")
    deep = tmp / "a" / "b" / "c" / "d"
    deep.mkdir(parents=True)
    (deep / "target-hive.pptx").write_bytes(b"fake")
    (tmp / "top-hive.pptx").write_bytes(b"fake")

    ok, out = execute_tool(ctx, "find_files",
                           {"pattern": "*hive*.pptx", "path": str(tmp), "max_depth": 2})
    check("浅层找到顶层文件", ok and "top-hive.pptx" in out, out.splitlines()[0] if out else "")
    check("深层被深度限制", "target-hive.pptx" not in out, "深度2时不应找到 4 层深的文件")

    ok, out = execute_tool(ctx, "find_files",
                           {"pattern": "*hive*.pptx", "path": str(tmp), "max_depth": 6})
    check("放宽深度后能找到", ok and "target-hive.pptx" in out)

    ok, out = execute_tool(ctx, "find_files",
                           {"pattern": "*hive*.pptx", "path": str(tmp), "max_results": 1})
    check("max_results 生效", ok and out.count("\n- ") == 1, str(out.count("\n- ")))

    ok, out = execute_tool(ctx, "find_files", {"pattern": "完全不存在的文件xyz*", "path": str(tmp)})
    check("找不到时有建议", ok and "未找到" in out and "建议" in out, out[:80])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
