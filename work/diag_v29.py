# -*- coding: utf-8 -*-
import sys
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
A = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx")
B = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx")
def hdrs(doc):
    out = []
    for t in doc.tables:
        out.append((len(t.rows), len(t.columns), tuple(c.text.strip()[:10] for c in t.rows[0].cells)))
    return out
ha, hb = hdrs(A), hdrs(B)
print("v28 tables:", len(ha), "| v29 tables:", len(hb))
import collections
ca, cb = collections.Counter(ha), collections.Counter(hb)
print("missing in v29:", list((ca - cb).elements()))
print("\nbody order around 4.8 (v29):")
seq = []
for child in B.element.body.iterchildren():
    if child.tag == qn("w:p"): seq.append(("p", Paragraph(child, B)))
    elif child.tag == qn("w:tbl"): seq.append(("t", Table(child, B)))
show = False
for k, (kind, o) in enumerate(seq):
    if kind == "p" and o.style.name == "Heading 2" and o.text.strip().startswith("4.8"):
        show = True
    if show:
        if kind == "p":
            img = bool(o._p.findall('.//' + qn('w:drawing')))
            print(f"  {k:3d} P [{o.style.name}] img={img} {o.text.strip()[:60]!r}")
            if o.style.name == "Heading 2" and o.text.strip().startswith("4.9"):
                break
        else:
            print(f"  {k:3d} T {len(o.rows)}x{len(o.columns)} {[c.text.strip()[:10] for c in o.rows[0].cells]}")
