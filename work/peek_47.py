# -*- coding: utf-8 -*-
import sys, re
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx")
seq = []
for child in doc.element.body.iterchildren():
    if child.tag == qn("w:p"): seq.append(("p", Paragraph(child, doc)))
    elif child.tag == qn("w:tbl"): seq.append(("t", Table(child, doc)))
start = None
for i, (k, o) in enumerate(seq):
    if k == "p" and o.style.name == "Heading 2" and o.text.strip().startswith("4.8"):
        start = i; break
for j in range(start, start + 8):
    k, o = seq[j]
    if k == "p":
        has_img = bool(o._p.findall(".//" + qn("w:drawing")))
        print(f"{j:3d} P [{o.style.name}] img={has_img} {o.text.strip()[:70]!r}")
    else:
        print(f"{j:3d} T {len(o.rows)}x{len(o.columns)} hdr={[c.text.strip()[:10] for c in o.rows[0].cells]}")
print("\n== text refs to 4.8/4.9/4.10/4.11 ==")
for p in doc.paragraphs:
    t = p.text
    for m in re.finditer(r"4\.(8|9|10|11)", t):
        print("  ", m.group(0), "<-", t.strip()[:90])
