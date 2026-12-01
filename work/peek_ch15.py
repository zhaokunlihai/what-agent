# -*- coding: utf-8 -*-
import sys
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v32_20261123.docx")
seq = []
for child in doc.element.body.iterchildren():
    if child.tag == qn("w:p"): seq.append(("p", Paragraph(child, doc)))
    elif child.tag == qn("w:tbl"): seq.append(("t", Table(child, doc)))
on = False
for k,(kind,o) in enumerate(seq):
    if kind == "p" and o.style.name == "Heading 1":
        on = o.text.strip().startswith("15.")
        print(("\n=== " + o.text.strip()) if on else "")
        continue
    if not on: continue
    if kind == "p":
        t = o.text.strip()
        print(f"  {k:3d} P [{o.style.name}] {t[:90]!r}")
    else:
        print(f"  {k:3d} T {len(o.rows)}x{len(o.columns)}")
        for ri,row in enumerate(o.rows):
            print("       ", [c.text.strip()[:26] for c in row.cells])
