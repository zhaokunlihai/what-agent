# -*- coding: utf-8 -*-
"""Clean v25 -> v26: heading styles, code blocks, tables, captions, TOC, footer.

Presentation-only: text content is preserved. Output goes to output/.
"""
import re
import sys
import traceback

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_BREAK
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Cm, RGBColor

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx"
FONT = "微软雅黑"

# ---- schema-order helpers -------------------------------------------------
PPR_AFTER_SHD = ("w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
                 "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
                 "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
                 "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
                 "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
                 "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
                 "w:pPrChange")
TCPR_AFTER_SHD = ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign",
                  "w:hideMark", "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge",
                  "w:tcPrChange")
TRPR_BEFORE_CANTSPLIT = ("w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc",
                         "w:hidden", "w:ins", "w:del", "w:trPrChange")
TRPR_BEFORE_TBLHEADER = ("w:tblCellSpacing", "w:jc", "w:hidden", "w:ins", "w:del",
                         "w:trPrChange")
TBLPR_AFTER_LAYOUT = ("w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription",
                      "w:tblPrChange")
TBLPR_AFTER_CELLMAR = ("w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
SETTINGS_AFTER_UPDATEFIELDS = ("w:hdrShapeDefaults", "w:footnotePr", "w:endnotePr",
                               "w:compat", "w:docVars", "w:rsids", "w:mathPr",
                               "w:themeFontLang", "w:clrSchemeMapping",
                               "w:doNotIncludeSubdocsInStats", "w:captions",
                               "w:readModeInkLockDown", "w:shapeDefaults",
                               "w:decimalSymbol", "w:listSeparator")


def insert_ordered(parent, elm, successors):
    tags = {qn(t) for t in successors}
    idx = len(parent)
    for i, child in enumerate(parent):
        if child.tag in tags:
            idx = i
            break
    parent.insert(idx, elm)


def make_elm(tag, **attrs):
    elm = OxmlElement(tag)
    for k, v in attrs.items():
        elm.set(qn(k), v)
    return elm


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


def para_shading(p, fill):
    pPr = p._p.get_or_add_pPr()
    shd = pPr.find(qn("w:shd"))
    if shd is None:
        shd = make_elm("w:shd")
        insert_ordered(pPr, shd, PPR_AFTER_SHD)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)


def cell_shading(cell, fill):
    tcPr = cell._tc.find(qn("w:tcPr"))
    if tcPr is None:
        tcPr = make_elm("w:tcPr")
        cell._tc.insert(0, tcPr)
    shd = tcPr.find(qn("w:shd"))
    if shd is None:
        shd = make_elm("w:shd")
        insert_ordered(tcPr, shd, TCPR_AFTER_SHD)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)


def has_drawing(p):
    return p._p.findall(".//" + qn("w:drawing")) != []


def is_code_line(p):
    runs = [r for r in p.runs if r.text.strip()]
    return bool(runs) and all(r.font.name == "Consolas" for r in runs)


def max_size(p):
    sizes = [r.font.size.pt for r in p.runs if r.font.size and r.text.strip()]
    return max(sizes) if sizes else 0.0


def any_bold(p):
    return any(r.bold for r in p.runs if r.text.strip())


def add_field(p, instr):
    """Simple field (PAGE / NUMPAGES): viewer updates it itself."""
    fld = make_elm("w:fldSimple", **{"w:instr": instr})
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = " "
    r.append(t)
    fld.append(r)
    p._p.append(fld)


def add_toc_field(p, placeholder):
    """Complex field with a visible placeholder result; Word refreshes it."""
    r1 = p.add_run()
    fc1 = make_elm("w:fldChar", **{"w:fldCharType": "begin"})
    r1._element.append(fc1)
    r2 = p.add_run()
    it = make_elm("w:instrText")
    it.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    it.text = ' TOC \\o "1-3" \\h \\z \\u '
    r2._element.append(it)
    r3 = p.add_run()
    fc3 = make_elm("w:fldChar", **{"w:fldCharType": "separate"})
    r3._element.append(fc3)
    r4 = p.add_run(placeholder)
    set_run_font(r4, 9, False, RGBColor(0x80, 0x80, 0x80))
    r5 = p.add_run()
    fc5 = make_elm("w:fldChar", **{"w:fldCharType": "end"})
    r5._element.append(fc5)


def style_font(st, size, bold, color):
    st.font.name = FONT
    st.font.size = Pt(size)
    st.font.bold = bold
    st.font.color.rgb = color
    rPr = st.element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia"):
        rFonts.set(qn(attr), FONT)


def main():
    doc = Document(SRC)
    styles = doc.styles

    # ---------------- styles
    normal = styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(10.5)
    style_font(normal, 10.5, None, RGBColor(0x1A, 0x1A, 0x1A))
    pf = normal.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    pf.line_spacing = 1.4
    pf.space_before = Pt(0)
    pf.space_after = Pt(4)
    pf.first_line_indent = Pt(0)

    h1, h2, h3 = styles["Heading 1"], styles["Heading 2"], styles["Heading 3"]
    for st, size, color, before, after in (
        (h1, 16, RGBColor(0x1F, 0x38, 0x64), 18, 8),
        (h2, 13.5, RGBColor(0x2E, 0x54, 0x96), 12, 5),
        (h3, 12, RGBColor(0x1F, 0x4E, 0x79), 9, 4),
    ):
        style_font(st, size, True, color)
        st.paragraph_format.space_before = Pt(before)
        st.paragraph_format.space_after = Pt(after)
        st.paragraph_format.line_spacing = 1.25
        st.paragraph_format.keep_with_next = True

    title_st = styles["Title"]
    style_font(title_st, 22, True, RGBColor(0x1F, 0x38, 0x64))
    title_st.paragraph_format.space_before = Pt(0)
    title_st.paragraph_format.space_after = Pt(4)

    sub_st = styles["Subtitle"]
    style_font(sub_st, 12.5, False, RGBColor(0x59, 0x59, 0x59))
    sub_st.paragraph_format.space_after = Pt(2)

    cap_st = styles["Caption"]
    style_font(cap_st, 9, False, RGBColor(0x59, 0x59, 0x59))
    cap_st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap_st.paragraph_format.space_before = Pt(2)
    cap_st.paragraph_format.space_after = Pt(12)

    code_st = styles.add_style("Code Block", WD_STYLE_TYPE.PARAGRAPH)
    code_st.base_style = normal
    code_st.font.name = "Consolas"
    code_st.font.size = Pt(9)
    code_st.font.color.rgb = RGBColor(0x33, 0x33, 0x33)
    cpf = code_st.paragraph_format
    cpf.line_spacing = 1.1
    cpf.space_before = Pt(0)
    cpf.space_after = Pt(0)
    cpf.left_indent = Cm(0.2)
    cpf.keep_together = True

    label_st = styles.add_style("Code Label", WD_STYLE_TYPE.PARAGRAPH)
    label_st.base_style = normal
    style_font(label_st, 9, True, RGBColor(0x40, 0x40, 0x40))
    label_st.paragraph_format.space_before = Pt(8)
    label_st.paragraph_format.space_after = Pt(2)
    label_st.paragraph_format.keep_with_next = True

    toc_title_st = styles.add_style("TOC Title", WD_STYLE_TYPE.PARAGRAPH)
    toc_title_st.base_style = normal
    style_font(toc_title_st, 16, True, RGBColor(0x1F, 0x38, 0x64))
    toc_title_st.paragraph_format.space_before = Pt(6)
    toc_title_st.paragraph_format.space_after = Pt(8)

    # ---------------- classify original paragraphs
    paras = list(doc.paragraphs)
    special_h2 = {"契约的消费与答案回查", "用填表来理解契约", "现有契约字段与三处加固"}
    kinds = {}
    for i, p in enumerate(paras):
        t = p.text.strip()
        if i == 0:
            k = "title"
        elif i == 1:
            k = "subtitle"
        elif i == 2:
            k = "date"
        elif not t and not has_drawing(p):
            k = "blank"
        elif has_drawing(p):
            k = "image"
        elif max_size(p) >= 14.5:
            k = "h1"
        elif max_size(p) >= 10.9:
            k = "h2"
        elif max_size(p) >= 9.9 and t in special_h2:
            k = "h2"
        elif 8.9 <= max_size(p) < 9.9 and any_bold(p) and len(t) <= 20:
            k = "code_label"
        elif abs(max_size(p) - 8.5) < 0.2:
            k = "caption"
        elif is_code_line(p):
            k = "code"
        else:
            k = "body"
        kinds[i] = k

    # ---------------- format paragraphs (skip code; handled by merge)
    for i, p in enumerate(paras):
        k = kinds[i]
        if k in ("blank", "code"):
            continue
        if k == "image":
            p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = True
        elif k == "title":
            p.style = title_st
            for r in p.runs:
                set_run_font(r, 22, True, RGBColor(0x1F, 0x38, 0x64))
        elif k == "subtitle":
            p.style = sub_st
            for r in p.runs:
                set_run_font(r, 12.5, False, RGBColor(0x59, 0x59, 0x59))
        elif k == "date":
            p.style = normal
            p.paragraph_format.space_after = Pt(14)
            for r in p.runs:
                set_run_font(r, 9.5, False, RGBColor(0x80, 0x80, 0x80))
        elif k == "h1":
            p.style = h1
            for r in p.runs:
                set_run_font(r, 16, True, RGBColor(0x1F, 0x38, 0x64))
        elif k == "h2":
            p.style = h2
            for r in p.runs:
                set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))
        elif k == "code_label":
            p.style = label_st
            for r in p.runs:
                set_run_font(r, 9, True, RGBColor(0x40, 0x40, 0x40))
        elif k == "caption":
            p.style = cap_st
            p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for r in p.runs:
                set_run_font(r, 9, False, RGBColor(0x59, 0x59, 0x59))
        else:  # body
            p.style = normal
            for r in p.runs:
                set_run_font(r, 10.5, "keep")

    # ---------------- merge code blocks
    groups = []
    i, n = 0, len(paras)
    while i < n:
        if kinds.get(i) == "code":
            members = [i]
            k = i + 1
            while k < n:
                if kinds.get(k) == "code":
                    members.append(k)
                    k += 1
                elif kinds.get(k) == "blank" and k + 1 < n and kinds.get(k + 1) == "code":
                    members.append(k)
                    k += 1
                else:
                    break
            groups.append(members)
            i = k
        else:
            i += 1

    for members in groups:
        first = paras[members[0]]
        new_p = doc.add_paragraph(style=code_st)
        first._p.addprevious(new_p._p)
        for pos, idx in enumerate(members):
            run = new_p.add_run(paras[idx].text)
            set_run_font(run, 9, False, RGBColor(0x33, 0x33, 0x33), name="Consolas")
            rPr = run._element.get_or_add_rPr()
            rF = rPr.find(qn("w:rFonts"))
            rF.set(qn("w:eastAsia"), FONT)
            if pos != len(members) - 1:
                run.add_break(WD_BREAK.LINE)
        para_shading(new_p, "F5F7FA")
        for idx in members:
            p = paras[idx]
            p._p.getparent().remove(p._p)

    # ---------------- captions renumber (appearance order)
    captions = [paras[i] for i in range(len(paras)) if kinds.get(i) == "caption"]
    for order, p in enumerate(captions, 1):
        old = p.text.strip()
        p.text = re.sub(r"^图\s*\d+[\s\u3000:：]*", f"图 {order}\u3000", old)
        p.style = cap_st
        for r in p.runs:
            set_run_font(r, 9, False, RGBColor(0x59, 0x59, 0x59))

    # ---------------- delete blank paragraphs
    for p in list(doc.paragraphs):
        if not p.text.strip() and not has_drawing(p):
            p._p.getparent().remove(p._p)

    # ---------------- tables
    for tbl in doc.tables:
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        tblPr = tbl._tbl.tblPr
        # fixed layout
        layout = tblPr.find(qn("w:tblLayout"))
        if layout is None:
            layout = make_elm("w:tblLayout")
            insert_ordered(tblPr, layout, TBLPR_AFTER_LAYOUT)
        layout.set(qn("w:type"), "fixed")
        # width
        target = int(17.0 * 567)
        grid = tbl._tbl.tblGrid
        cols = grid.findall(qn("w:gridCol"))
        cur = sum(int(c.get(qn("w:w")) or 0) for c in cols) or 1
        factor = target / cur
        widths = []
        for c in cols:
            w = max(400, int(int(c.get(qn("w:w")) or 0) * factor))
            widths.append(w)
            c.set(qn("w:w"), str(w))
        tblW = tblPr.find(qn("w:tblW"))
        if tblW is None:
            tblW = make_elm("w:tblW")
            tblPr.append(tblW)
        tblW.set(qn("w:w"), str(sum(widths)))
        tblW.set(qn("w:type"), "dxa")
        # cell margins
        mar = tblPr.find(qn("w:tblCellMar"))
        if mar is None:
            mar = make_elm("w:tblCellMar")
            insert_ordered(tblPr, mar, TBLPR_AFTER_CELLMAR)
            for side in ("top", "left", "bottom", "right"):
                node = make_elm(f"w:{side}", **{"w:w": "100", "w:type": "dxa"})
                mar.append(node)
        # cell widths
        for row in tbl.rows:
            cell_idx = 0
            for tc in row._tr.findall(qn("w:tc")):
                tcPr = tc.find(qn("w:tcPr"))
                if tcPr is None:
                    tcPr = make_elm("w:tcPr")
                    tc.insert(0, tcPr)
                span = 1
                gs = tcPr.find(qn("w:gridSpan"))
                if gs is not None:
                    span = int(gs.get(qn("w:val")) or 1)
                tcW = tcPr.find(qn("w:tcW"))
                if tcW is None:
                    tcW = make_elm("w:tcW")
                    tcPr.insert(0, tcW)
                tcW.set(qn("w:w"), str(sum(widths[cell_idx:cell_idx + span])))
                tcW.set(qn("w:type"), "dxa")
                cell_idx += span
        # header repeat + rows cantSplit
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
        # cell formatting
        for ri, row in enumerate(tbl.rows):
            for cell in row.cells:
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                if ri == 0:
                    cell_shading(cell, "E8EDF5")
                for p in cell.paragraphs:
                    p.paragraph_format.space_before = Pt(0)
                    p.paragraph_format.space_after = Pt(0)
                    p.paragraph_format.line_spacing = 1.05
                    for r in p.runs:
                        set_run_font(r, 8.5, True if ri == 0 else "keep",
                                     RGBColor(0x26, 0x26, 0x26))

    # ---------------- spacing around tables
    body = doc.element.body
    children = list(body.iterchildren())
    for idx, el in enumerate(children):
        if el.tag != qn("w:tbl"):
            continue
        prev = children[idx - 1] if idx > 0 else None
        nxt = children[idx + 1] if idx + 1 < len(children) else None
        from docx.text.paragraph import Paragraph
        if nxt is not None and nxt.tag == qn("w:p"):
            Paragraph(nxt, doc).paragraph_format.space_before = Pt(8)
        if prev is not None and prev.tag == qn("w:p"):
            Paragraph(prev, doc).paragraph_format.space_after = Pt(8)

    # ---------------- TOC
    date_p = None
    for p in doc.paragraphs:
        if p.text.strip() == "2026-11-20":
            date_p = p
            break
    if date_p is not None:
        toc_title = doc.add_paragraph(style=toc_title_st)
        toc_title.add_run("目　录")
        toc = doc.add_paragraph()
        toc.paragraph_format.space_after = Pt(12)
        add_toc_field(toc, "打开文档后目录会自动生成；若未显示，请在此处右键 → 更新域（或按 F9）。")
        date_p._p.addnext(toc_title._p)
        toc_title._p.addnext(toc._p)
        first_h1 = None
        for p in doc.paragraphs:
            if p.style.name == "Heading 1":
                first_h1 = p
                break
        if first_h1 is not None:
            brk = doc.add_paragraph()
            brk.paragraph_format.space_after = Pt(0)
            brk.add_run().add_break(WD_BREAK.PAGE)
            first_h1._p.addprevious(brk._p)

    # ---------------- footer page numbers
    section = doc.sections[0]
    section.footer.is_linked_to_previous = False
    ft = section.footer.paragraphs[0] if section.footer.paragraphs else section.footer.add_paragraph()
    ft.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r1 = ft.add_run("第 ")
    set_run_font(r1, 8, False, RGBColor(0x80, 0x80, 0x80))
    add_field(ft, " PAGE ")
    r2 = ft.add_run(" 页 / 共 ")
    set_run_font(r2, 8, False, RGBColor(0x80, 0x80, 0x80))
    add_field(ft, " NUMPAGES ")
    r3 = ft.add_run(" 页")
    set_run_font(r3, 8, False, RGBColor(0x80, 0x80, 0x80))

    # ---------------- update fields on open
    settings = doc.settings.element
    uf = settings.find(qn("w:updateFields"))
    if uf is None:
        uf = make_elm("w:updateFields")
        insert_ordered(settings, uf, SETTINGS_AFTER_UPDATEFIELDS)
    uf.set(qn("w:val"), "true")

    doc.save(DST)
    print("saved:", DST)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
