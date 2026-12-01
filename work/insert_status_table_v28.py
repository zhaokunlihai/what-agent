# -*- coding: utf-8 -*-
"""v28: insert the 期间状态 examples table into section 4.3."""
import sys
import traceback

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Cm, RGBColor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v27_20261120.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx"
FONT = "微软雅黑"

TBLPR_AFTER_LAYOUT = ("w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription",
                      "w:tblPrChange")
TBLPR_AFTER_CELLMAR = ("w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")


def make_elm(tag, **attrs):
    elm = OxmlElement(tag)
    for k, v in attrs.items():
        elm.set(qn(k), v)
    return elm


def insert_ordered(parent, elm, successors):
    tags = {qn(t) for t in successors}
    idx = len(parent)
    for i, child in enumerate(parent):
        if child.tag in tags:
            idx = i
            break
    parent.insert(idx, elm)


def set_run_font(run, size, bold="keep", color=None, name=FONT):
    run.font.name = name
    run.font.size = Pt(size)
    if bold != "keep":
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia"):
        rFonts.set(qn(attr), name)


TCPR_AFTER_SHD = ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText",
                  "w:vAlign", "w:hideMark", "w:headers", "w:cellIns", "w:cellDel",
                  "w:cellMerge", "w:tcPrChange")
TRPR_BEFORE_CANTSPLIT = ("w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc",
                         "w:hidden", "w:ins", "w:del", "w:trPrChange")
TRPR_BEFORE_TBLHEADER = ("w:tblCellSpacing", "w:jc", "w:hidden", "w:ins", "w:del",
                         "w:trPrChange")


def cell_shading(cell, fill):
    tcPr = cell._tc.find(qn("w:tcPr"))
    if tcPr is None:
        tcPr = make_elm("w:tcPr")
        cell._tc.insert(0, tcPr)
    shd = make_elm("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    insert_ordered(tcPr, shd, TCPR_AFTER_SHD)


def main():
    doc = Document(SRC)
    styles = doc.styles

    # locate insertion point: paragraph after "作废（返回 None）"
    anchor = None
    for p in doc.paragraphs:
        if p.text.strip().startswith("作废（返回 None）"):
            anchor = p
            break
    if anchor is None:
        raise RuntimeError("anchor paragraph not found")
    # find the following Heading 2 (4.4) as insertion target
    target_el = None
    el = anchor._p.getnext()
    while el is not None:
        if el.tag == qn("w:p"):
            from docx.text.paragraph import Paragraph
            pp = Paragraph(el, doc)
            if pp.style.name in ("Heading 1", "Heading 2"):
                target_el = el
                break
        el = el.getnext()
    if target_el is None:
        raise RuntimeError("next heading not found")

    # lead-in paragraph
    lead = doc.add_paragraph()
    r = lead.add_run("「期间状态」这三个取值放到真实问题里长这样：")
    set_run_font(r, 10.5, "keep")
    lead.paragraph_format.space_before = Pt(6)
    lead.paragraph_format.space_after = Pt(4)
    target_el.addprevious(lead._p)

    # table
    headers = ["用户问题", "期间状态", "期间字段", "系统怎么处理"]
    rows = [
        ["招商银行 2026Q3 净息差多少", "明确", "2026Q3", "直接按季度查表"],
        ["招行 春季 净息差多少", "模糊", "空", "不能猜，反问“请说明具体季度，如 2026Q1~Q4”"],
        ["招行净息差多少", "没说", "空", "用最新一期，或反问"],
        ["招行 去年 净息差多少", "模糊", "空", "“去年”能推成年份但推不出季度，归模糊"],
    ]
    tbl = doc.add_table(rows=len(rows) + 1, cols=4, style="Table Grid")
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER

    # widths: 5.6 / 2.4 / 2.4 / 6.6 = 17cm
    widths = [Cm(5.6), Cm(2.4), Cm(2.4), Cm(6.6)]
    for ci, w in enumerate(widths):
        tbl.columns[ci].width = w

    # tblPr: fixed layout + cell margins
    tblPr = tbl._tbl.tblPr
    layout = tblPr.find(qn("w:tblLayout"))
    if layout is None:
        layout = make_elm("w:tblLayout")
        insert_ordered(tblPr, layout, TBLPR_AFTER_LAYOUT)
    layout.set(qn("w:type"), "fixed")
    mar = tblPr.find(qn("w:tblCellMar"))
    if mar is None:
        mar = make_elm("w:tblCellMar")
        insert_ordered(tblPr, mar, TBLPR_AFTER_CELLMAR)
        for side in ("top", "left", "bottom", "right"):
            mar.append(make_elm(f"w:{side}", **{"w:w": "90", "w:type": "dxa"}))

    all_rows = [headers] + rows
    for ri, values in enumerate(all_rows):
        for ci, value in enumerate(values):
            cell = tbl.rows[ri].cells[ci]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if ri == 0:
                cell_shading(cell, "E8EDF5")
            # clear default paragraph and write
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.05
            run = p.add_run(value)
            set_run_font(run, 8.5, True if ri == 0 else "keep",
                         RGBColor(0x26, 0x26, 0x26))

    # header repeat + rows cantSplit
    tr = tbl.rows[0]._tr
    trPr = tr.find(qn("w:trPr"))
    if trPr is None:
        trPr = make_elm("w:trPr")
        tr.insert(0, trPr)
    insert_ordered(trPr, make_elm("w:tblHeader"), TRPR_BEFORE_TBLHEADER)
    for row in tbl.rows:
        tr2 = row._tr
        trPr2 = tr2.find(qn("w:trPr"))
        if trPr2 is None:
            trPr2 = make_elm("w:trPr")
            tr2.insert(0, trPr2)
        if trPr2.find(qn("w:cantSplit")) is None:
            insert_ordered(trPr2, make_elm("w:cantSplit"), TRPR_BEFORE_CANTSPLIT)

    target_el.addprevious(tbl._tbl)
    doc.save(DST)
    print("saved:", DST)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
