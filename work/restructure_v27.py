# -*- coding: utf-8 -*-
"""v27: content restructure per plan A.

- 5 parts, 18 chapters, contract chapter extracted from ch3
- move 对标 after 代码改动; move 产物 before walkthrough
- fix duplicate JSON in old 12.3
- renumber H1/H2, update the single cross-reference
"""
import re
import sys
import traceback

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v27_20261120.docx"
FONT = "微软雅黑"

H1_MAP = {1: 1, 2: 2, 3: 3, 4: 5, 5: 6, 6: 7, 7: 8, 8: 9, 9: 10,
          10: 12, 11: 11, 12: 14, 13: 15, 14: 16, 15: 17, 16: 18, 17: 13}

PART_TITLES = [
    (1, "第一部分　方案总览"),
    (4, "第二部分　契约（理解层）"),
    (5, "第三部分　四个通道"),
    (9, "第四部分　工程细节与对标"),
    (14, "第五部分　一次完整走查"),
]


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


def h1_paragraphs(doc):
    return [p for p in doc.paragraphs if p.style.name == "Heading 1"]


def h1_elem_by_prefix(doc, prefix):
    for p in doc.paragraphs:
        if p.style.name == "Heading 1" and p.text.strip().startswith(prefix):
            return p._p
    return None


def body_children(doc):
    return list(doc.element.body.iterchildren())


def move_block(doc, start_el, end_el_exclusive, dest_el):
    """Move [start_el, end_el_exclusive) before dest_el preserving order."""
    children = body_children(doc)
    s = children.index(start_el)
    e = children.index(end_el_exclusive) if end_el_exclusive is not None else len(children)
    # exclude sectPr from moved range
    moving = [el for el in children[s:e] if el.tag != qn("w:sectPr")]
    for el in moving:
        el.getparent().remove(el)
    for el in moving:
        dest_el.addprevious(el)


def main():
    doc = Document(SRC)

    # ---------- part heading style
    styles = doc.styles
    part_st = styles.add_style("Part Heading", WD_STYLE_TYPE.PARAGRAPH)
    part_st.base_style = styles["Normal"]
    set_run_font(part_st, 20, True, RGBColor(0x1F, 0x38, 0x64))
    pf = part_st.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.space_before = Pt(24)
    pf.space_after = Pt(14)
    pf.page_break_before = False
    pf.keep_with_next = True

    # ---------- 1. dedupe old 12.3 JSON block
    h23 = None
    for p in doc.paragraphs:
        if p.style.name == "Heading 2" and p.text.strip().startswith("12.3"):
            h23 = p
            break
    if h23 is not None:
        # find next sibling paragraph that is a Code Block
        nxt = h23._p.getnext()
        code_el = None
        while nxt is not None and nxt.tag == qn("w:p"):
            pp = Paragraph(nxt, doc)
            if pp.style.name == "Code Block":
                code_el = nxt
                break
            nxt = nxt.getnext()
        if code_el is not None:
            new_p = doc.add_paragraph(style=styles["Normal"])
            sent = ("模型输出与第 3 章「拆分」中的示例一致：同样 4 个子问，字段为 "
                    "原文 / 意图 / 公司 / 指标 / 期间 / 概念。本例唯一差异是第 4 个子问的"
                    "「公司」字段为空（由后续槽位继承补全），因此这里不再重复贴出 JSON。")
            r = new_p.add_run(sent)
            set_run_font(r, 10.5, "keep")
            code_el.addnext(new_p._p)
            code_el.getparent().remove(code_el)

    # ---------- 2. move blocks: old 10 after old 11; old 17 before old 12
    children = body_children(doc)
    h1_elems = {}
    for child in children:
        if child.tag == qn("w:p"):
            p = Paragraph(child, doc)
            if p.style.name == "Heading 1":
                m = re.match(r"^(\d{1,2})\.", p.text.strip())
                if m:
                    h1_elems[int(m.group(1))] = child

    def next_h1_el(num):
        for n in sorted(h1_elems):
            if n > num:
                return h1_elems[n]
        return None

    # move 10 to before 12
    start10 = h1_elems[10]
    end10 = next_h1_el(10)
    dest12 = next_h1_el(11)  # H1 12
    move_block(doc, start10, end10, dest12)

    # recompute h1 elements after move
    children = body_children(doc)
    h1_elems = {}
    for child in children:
        if child.tag == qn("w:p"):
            p = Paragraph(child, doc)
            if p.style.name == "Heading 1":
                m = re.match(r"^(\d{1,2})\.", p.text.strip())
                if m:
                    h1_elems[int(m.group(1))] = child

    # move 17 to before 12 (now after moved 10)
    start17 = h1_elems[17]
    dest12 = h1_elems[12]
    move_block(doc, start17, None, dest12)

    # ---------- 3. insert contract H1 placeholder before "先把契约讲清楚"
    intro = None
    for p in doc.paragraphs:
        if p.style.name == "Normal" and p.text.strip().startswith("先把契约讲清楚"):
            intro = p
            break
    if intro is None:
        raise RuntimeError("contract intro paragraph not found")
    contract_h1 = doc.add_paragraph(style=styles["Heading 1"])
    contract_h1.add_run("契约全貌：生成、校验与消费")
    intro._p.addprevious(contract_h1._p)

    # ---------- 4. renumber H1 and prefixed H2
    def renum_h1(p):
        m = re.match(r"^(\d{1,2})\.\s*", p.text.strip())
        if not m:
            return
        old = int(m.group(1))
        if old in H1_MAP:
            p.text = f"{H1_MAP[old]}. " + re.sub(r"^\d{1,2}\.\s*", "", p.text.strip())

    for p in doc.paragraphs:
        if p.style.name == "Heading 1":
            renum_h1(p)

    def renum_h2(p):
        m = re.match(r"^(\d{1,2})\.(\d{1,2})\s*", p.text.strip())
        if not m:
            return
        old_ch, sub = int(m.group(1)), m.group(2)
        if old_ch in H1_MAP:
            rest = re.sub(r"^\d{1,2}\.\d{1,2}\s*", "", p.text.strip())
            p.text = f"{H1_MAP[old_ch]}.{sub} " + rest

    for p in doc.paragraphs:
        if p.style.name == "Heading 2":
            renum_h2(p)

    # ---------- 5. contract chapter: renumber its H2 as 4.x, rename 一句话->小结
    # locate contract H1 element and next H1
    contract_h1_para = None
    for p in doc.paragraphs:
        if p.style.name == "Heading 1" and p.text.strip() == "契约全貌：生成、校验与消费":
            contract_h1_para = p
            break
    # next H1 after contract
    nxt_h1 = None
    el = contract_h1_para._p.getnext()
    while el is not None:
        if el.tag == qn("w:p"):
            pp = Paragraph(el, doc)
            if pp.style.name == "Heading 1":
                nxt_h1 = el
                break
        el = el.getnext()
    # collect H2 between
    contract_h2 = []
    el = contract_h1_para._p.getnext()
    while el is not None and el is not nxt_h1:
        if el.tag == qn("w:p"):
            pp = Paragraph(el, doc)
            if pp.style.name == "Heading 2":
                contract_h2.append(pp)
        el = el.getnext()
    for i, p in enumerate(contract_h2, 1):
        t = p.text.strip()
        if t == "一句话":
            t = "小结"
        p.text = f"4.{i}　{t}"
        for r in p.runs:
            set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))
    # give the contract H1 its number
    contract_h1_para.text = "4. 契约全貌：生成、校验与消费"
    for r in contract_h1_para.runs:
        set_run_font(r, 16, True, RGBColor(0x1F, 0x38, 0x64))

    # ---------- 6. insert part headings
    for num, title in PART_TITLES:
        target = None
        for p in doc.paragraphs:
            if p.style.name == "Heading 1" and p.text.strip().startswith(f"{num}. "):
                target = p._p
                break
        if target is None:
            raise RuntimeError(f"target H1 not found for part {num}")
        pp = doc.add_paragraph(style=part_st)
        pp.add_run(title)
        if num == 1:
            pp.paragraph_format.page_break_before = True
        target.addprevious(pp._p)

    # ---------- 7. remove old page-break paragraph before first chapter
    for p in list(doc.paragraphs):
        if p.text.strip():
            continue
        brs = p._p.findall(".//" + qn("w:br"))
        if any(b.get(qn("w:type")) == "page" for b in brs):
            p._p.getparent().remove(p._p)
            break

    # ---------- 8. cross reference: 第 16 节 -> 第 18 节
    for p in doc.paragraphs:
        if "第 16 节" in p.text:
            for r in p.runs:
                if "第 16 节" in r.text:
                    r.text = r.text.replace("第 16 节", "第 18 节")
            if "第 16 节" in p.text:  # split across runs
                p.text = p.text.replace("第 16 节", "第 18 节")
                for r in p.runs:
                    set_run_font(r, 10.5, "keep")

    # ---------- 9. TOC range stays 1-3; ensure Part Heading excluded (no outline level)
    doc.save(DST)
    print("saved:", DST)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
