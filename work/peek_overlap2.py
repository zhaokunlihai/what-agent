# -*- coding: utf-8 -*-
import sys
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx")
seq = []
for child in doc.element.body.iterchildren():
    if child.tag == qn("w:p"):
        seq.append(("p", Paragraph(child, doc)))
    elif child.tag == qn("w:tbl"):
        seq.append(("t", Table(child, doc)))
h1 = h2 = None
printing = False
for kind, obj in seq:
    if kind == "p" and obj.style.name == "Heading 1":
        h1 = obj.text.strip(); h2 = None
        printing = h1.startswith(("8.", "18."))
        if printing: print(f"\n===== {h1} =====")
        continue
    if kind == "p" and obj.style.name == "Heading 2":
        h2 = obj.text.strip()
        printing = h1.startswith(("8.", "18.")) or h2.startswith(("4.7", "4.8", "4.9"))
        if printing: print(f"\n-- {h2} --")
        continue
    if not printing: continue
    if kind == "p":
        t = obj.text.strip()
        if t: print(f"  [{obj.style.name}] {t[:150]}")
    else:
        print(f"  TABLE {len(obj.rows)}x{len(obj.columns)}")
        for ri, row in enumerate(obj.rows):
            cells = [c.text.strip()[:38] for c in row.cells]
            print(f"    {ri}: {cells}")
            if ri > 8 and len(obj.rows) > 12: print("    ..."); break
