# -*- coding: utf-8 -*-
"""v33: compress chapter 15 (sub-question walkthrough) and add slot-reuse table.

New structure (7 H2 -> 5 H2):
  15.1 原始问题与拆分结果   (old 15.1 + 15.2 table)
  15.2 模型输出与校验       (old 15.3, kept)
  15.3 换 ID 与槽位生成     (old 15.4 + 15.5 table, 2nd SQL removed)
  15.4 同一份槽位，四条路各自用 (new: 5-col table)
  15.5 反例与路由           (old 15.6 + trimmed 15.7 table)
"""
import re
import sys
import traceback

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Cm, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v32_20261123.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v33_20261123.docx"
FONT = "微软雅黑"

TBLPR_AFTER_LAYOUT = ("w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
TBLPR_AFTER_CELLMAR = ("w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
TCPR_AFTER_SHD = ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign",
                  "w:hideMark", "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge", "w:tcPrChange")
TRPR_BEFORE_CANTSPLIT = ("w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc", "w:hidden",
                         "w:ins", "w:del", "w:trPrChange")
TRPR_BEFORE_TBLHEADER = ("w:tblCellSpacing", "w:jc", "w:hidden", "w:ins", "w:del", "w:trPrChange")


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


def style_table(tbl, widths):
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tblPr = tbl._tbl.tblPr
    layout = tblPr.find(qn("w:tblLayout"))
    if layout is None:
        layout = make_elm("w:tblLayout")
        insert_ordered(tblPr, layout, TBLPR_AFTER_LAYOUT)
    layout.set(qn("w:type"), "fixed")
    for ci, w in enumerate(widths):
        tbl.columns[ci].width = Cm(w)
    mar = tblPr.find(qn("w:tblCellMar"))
    if mar is None:
        mar = make_elm("w:tblCellMar")
        insert_ordered(tblPr, mar, TBLPR_AFTER_CELLMAR)
        for side in ("top", "left", "bottom", "right"):
            mar.append(make_elm(f"w:{side}", **{"w:w": "90", "w:type": "dxa"}))
    for ri, row in enumerate(tbl.rows):
        tr = row._tr
        trPr = tr.find(qn("w:trPr"))
        if trPr is None:
            trPr = make_elm("w:trPr")
            tr.insert(0, trPr)
        if ri == 0 and trPr.find(qn("w:tblHeader")) is None:
            insert_ordered(trPr, make_elm("w:tblHeader"), TRPR_BEFORE_TBLHEADER)
        if trPr.find(qn("w:cantSplit")) is None:
            insert_ordered(trPr, make_elm("w:cantSplit"), TRPR_BEFORE_CANTSPLIT)
        for cell in row.cells:
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if ri == 0:
                cell_shading(cell, "E8EDF5")
            for p in cell.paragraphs:
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.05
                for r in p.runs:
                    set_run_font(r, 8.5, True if ri == 0 else "keep", RGBColor(0x26, 0x26, 0x26))


def set_h2_text(p, text):
    p.text = text
    for r in p.runs:
        set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))


def set_h1_text(p, text):
    p.text = text
    for r in p.runs:
        set_run_font(r, 16, True, RGBColor(0x1F, 0x38, 0x64))


def main():
    doc = Document(BASE)
    styles = doc.styles

    # ---- body order
    seq = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            seq.append(("p", Paragraph(child, doc)))
        elif child.tag == qn("w:tbl"):
            seq.append(("t", Table(child, doc)))

    def find_h2(prefix):
        for kind, o in seq:
            if kind == "p" and o.style.name == "Heading 2" and o.text.strip().startswith(prefix):
                return o
        return None

    def find_h1(prefix):
        for kind, o in seq:
            if kind == "p" and o.style.name == "Heading 1" and o.text.strip().startswith(prefix):
                return o
        return None

    h1 = find_h1("15.")
    set_h1_text(h1, "15. 起点：问题 → 拆分 → 换 ID → 复用槽位")

    # ---- rename / delete headings
    h_151 = find_h2("15.1")
    set_h2_text(h_151, "15.1　原始问题与拆分结果")
    # insert lead-in before split table
    tbl_split = None
    for kind, o in seq:
        if kind == "t" and o.rows and o.rows[0].cells[0].text.strip() == "线索":
            tbl_split = o
            break
    lead1 = doc.add_paragraph()
    r = lead1.add_run("拆开看是四件事：")
    set_run_font(r, 10.5, "keep")
    tbl_split._tbl.addprevious(lead1._p)

    h_152 = find_h2("15.2")
    h_152._p.getparent().remove(h_152._p)

    h_153 = find_h2("15.3")
    set_h2_text(h_153, "15.2　模型输出与校验")

    h_154 = find_h2("15.4")
    set_h2_text(h_154, "15.3　换 ID 与槽位生成")
    # drop the metric SQL code block (keep its lead-in paragraph)
    for kind, o in seq:
        if kind == "p" and o.style.name == "Code Block" and "ontology_metric" in o.text:
            o._p.getparent().remove(o._p)
            break

    # remove old 15.5 heading, keep slot table; add lead-in after period paragraph
    h_155 = find_h2("15.5")
    h_155._p.getparent().remove(h_155._p)
    tbl_slots = None
    for kind, o in seq:
        if kind == "t" and o.rows and o.rows[0].cells[0].text.strip() == "子问" and len(o.columns) == 6:
            tbl_slots = o
            break
    lead2 = doc.add_paragraph()
    r = lead2.add_run("落地成槽位（下一步各通道的输入）：")
    set_run_font(r, 10.5, "keep")
    tbl_slots._tbl.addprevious(lead2._p)

    # fix stale chapter references in slot table's last column
    fix = {"第 13 节": "第 16 章", "第 14 节": "第 17 章", "第 15 节": "第 18 章"}
    for row in tbl_slots.rows[1:]:
        cell = row.cells[-1]
        for old, new in fix.items():
            if old in cell.text:
                for p in cell.paragraphs:
                    for r in p.runs:
                        if old in r.text:
                            r.text = r.text.replace(old, new)
                if old in cell.text:
                    cell.text = cell.text.replace(old, new)
                    for p in cell.paragraphs:
                        for r in p.runs:
                            set_run_font(r, 8.5, "keep")

    # ---- new 15.4 slot reuse table, inserted before old 15.6 heading
    h_156 = find_h2("15.6")
    new_items = []

    def body(text):
        p = doc.add_paragraph()
        r = p.add_run(text)
        set_run_font(r, 10.5, "keep")
        new_items.append(p._p)

    def h2(text):
        p = doc.add_paragraph(style=styles["Heading 2"])
        r = p.add_run(text)
        set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))
        new_items.append(p._p)

    h2("15.4　同一份槽位，四条路各自用")
    body("契约只生成一次槽位；四个通道按自己的用法消费同一份槽位，不需要各自再理解一遍问题。")
    tbl = doc.add_table(rows=5, cols=5, style="Table Grid")
    data = [
        ["槽位（示例）", "查表（数据库）", "文档 RAG", "知识页 Wiki", "对话兜底"],
        ["公司 = C100088", "拼进 SQL 条件", "当检索词“招商银行”", "拼公司页 ID", "—（只带上下文）"],
        ["指标 = M_NIM", "查 M_NIM 的值", "当检索词“净息差”", "拼指标页 ID metric.M_NIM", "—"],
        ["期间 = 2026Q3", "过滤期间", "当检索词“2026Q3”", "—", "—"],
        ["概念 = 净息差口径", "—", "改写检索词时加入", "算候选页 ID 就是这个概念", "—"],
    ]
    for ri, values in enumerate(data):
        for ci, v in enumerate(values):
            p = tbl.rows[ri].cells[ci].paragraphs[0]
            run = p.add_run(v)
            set_run_font(run, 8.5, True if ri == 0 else "keep", RGBColor(0x26, 0x26, 0x26))
    style_table(tbl, [3.6, 3.4, 3.6, 3.8, 2.6])
    new_items.append(tbl._tbl)
    body("这也是第 14 章强调“语义层共用”的原因：别名、口径、期间只在契约层做一次，四个通道复用同一份结果。")

    for el in new_items:
        h_156._p.addprevious(el)

    # ---- old 15.6 -> 15.5 反例与路由; drop old 15.7 heading, trim its table
    set_h2_text(h_156, "15.5　反例与路由")
    h_157 = find_h2("15.7")
    h_157._p.getparent().remove(h_157._p)
    tbl_types = None
    for kind, o in seq:
        if kind == "t" and o.rows and o.rows[0].cells[0].text.strip() == "契约的值":
            tbl_types = o
            break
    keep_rows = {1, 2, 3, 6, 7, 11}  # 查数/问出处/问原因/对比/排名/口径
    for ri in range(len(tbl_types.rows) - 1, 0, -1):
        if ri not in keep_rows:
            tr = tbl_types.rows[ri]._tr
            tr.getparent().remove(tr)

    # ---- update cross references (body only): 见 15.4、15.5 -> 见 15.3
    for p in doc.paragraphs:
        if p.style.name and p.style.name.startswith("Heading"):
            continue
        if "见 15.4、15.5" in p.text:
            p.text = p.text.replace("见 15.4、15.5", "见 15.3")
            for r in p.runs:
                set_run_font(r, 10.5, "keep")

    doc.save(DST)
    print("saved:", DST)
    print("tables:", len(doc.tables), "| images:", len(doc.inline_shapes))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
