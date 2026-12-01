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
        seq.append(("P", Paragraph(child, doc)))
    elif child.tag == qn("w:tbl"):
        seq.append(("T", Table(child, doc)))
for i, (k, o) in enumerate(seq):
    if k == "P" and o.text.strip().startswith("「期间状态」"):
        for j in range(max(0,i-2), min(len(seq), i+6)):
            kk, oo = seq[j]
            if kk == "P":
                print(f"{j:3d} P [{oo.style.name}] {oo.text.strip()[:70]!r}")
            else:
                print(f"{j:3d} T {len(oo.rows)}x{len(oo.columns)} hdr={[c.text.strip()[:10] for c in oo.rows[0].cells]}")
        tb = None
        for kk, oo in seq[i+1:]:
            if kk == "T":
                tb = oo; break
        if tb is not None:
            grid = tb._tbl.tblGrid
            w = sum(int(c.get(qn("w:w")) or 0) for c in grid.findall(qn("w:gridCol"))) / 567.0
            print("table width cm:", round(w,2))
            trPr = tb.rows[0]._tr.trPr
            print("header repeat:", trPr is not None and trPr.find(qn("w:tblHeader")) is not None)
        break
