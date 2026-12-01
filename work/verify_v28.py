# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx")
print("tables:", len(doc.tables), "| paragraphs:", len(doc.paragraphs))
for i, p in enumerate(doc.paragraphs):
    if p.style.name == "Heading 2" and p.text.strip().startswith("4.3"):
        for k in range(i, i+4):
            print(f"P{k} [{doc.paragraphs[k].style.name}] {doc.paragraphs[k].text.strip()[:60]!r}")
        break
t = doc.tables[-1] if False else None
# find the new table: 5 rows x 4 cols with header 用户问题
for ti, tb in enumerate(doc.tables):
    hdr = [c.text.strip() for c in tb.rows[0].cells]
    if hdr[:2] == ["用户问题", "期间状态"]:
        print("new table index:", ti, "rows:", len(tb.rows), "cols:", len(tb.columns))
        for r in tb.rows:
            print("  ", [c.text.strip()[:26] for c in r.cells])
