# -*- coding: utf-8 -*-
"""v31 step 1: prepare outline levels so TOC shows 部分/章/节 hierarchy.

Part Heading -> outline level 1
Heading 1    -> outline level 2
Heading 2    -> outline level 3
"""
import sys
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v31_目录版_20261123.docx"

STYLE_AFTER = ("w:rPr", "w:tblPr", "w:trPr", "w:tcPr", "w:tblStylePr")


def insert_ordered(parent, elm, successors):
    tags = {qn(t) for t in successors}
    idx = len(parent)
    for i, child in enumerate(parent):
        if child.tag in tags:
            idx = i
            break
    parent.insert(idx, elm)


def set_outline_level(style, level):
    el = style.element
    pPr = el.find(qn("w:pPr"))
    if pPr is None:
        pPr = OxmlElement("w:pPr")
        insert_ordered(el, pPr, STYLE_AFTER)
    lvl = pPr.find(qn("w:outlineLvl"))
    if lvl is None:
        lvl = OxmlElement("w:outlineLvl")
        insert_ordered(pPr, lvl, ("w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange"))
    lvl.set(qn("w:val"), str(level))
    print(f"  style {style.name}: outline level {level + 1}")


doc = Document(SRC)
for name, level in (("Part Heading", 0), ("Heading 1", 1), ("Heading 2", 2), ("Heading 3", 3)):
    try:
        set_outline_level(doc.styles[name], level)
    except KeyError:
        print("  style not found:", name)

doc.save(DST)
print("saved:", DST)
