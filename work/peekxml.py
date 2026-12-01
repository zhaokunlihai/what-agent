# -*- coding: utf-8 -*-
import sys
from docx import Document
from docx.oxml.ns import qn
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx")
merged = 0
for t in doc.tables:
    for tc in t._tbl.iter(qn("w:tc")):
        tcPr = tc.find(qn("w:tcPr"))
        if tcPr is not None and (tcPr.find(qn("w:gridSpan")) is not None or tcPr.find(qn("w:vMerge")) is not None):
            merged += 1
print("cells with merge:", merged)
for i,t in enumerate(doc.tables[:3]):
    tblPr = t._tbl.tblPr
    print("T%d tblPr children: %s" % (i, [c.tag.split('}')[-1] for c in tblPr]))
    tr = t.rows[0]._tr
    print("  row0 trPr:", [c.tag.split('}')[-1] for c in (tr.find(qn('w:trPr')) if tr.find(qn('w:trPr')) is not None else [])])
    tc = t.rows[0].cells[0]._tc
    tcPr = tc.find(qn('w:tcPr'))
    print("  cell tcPr:", [c.tag.split('}')[-1] for c in tcPr] if tcPr is not None else None)
p = doc.paragraphs[0]
pPr = p._p.pPr
print("P0 pPr:", [c.tag.split('}')[-1] for c in pPr] if pPr is not None else None)
