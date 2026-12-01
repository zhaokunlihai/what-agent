# -*- coding: utf-8 -*-
import re, sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v33_20261123.docx")
toc = [p for p in doc.paragraphs if p.style.name.lower().startswith("toc")]
print("TOC entries:", len(toc))
print("\nchapter 15 TOC entries:")
for i,p in enumerate(toc):
    if p.text.strip().startswith("15."):
        for q in toc[i:i+6]:
            print("  ", q.text.strip()[:70])
        break
# part5 / last pages
print("\nlast TOC:", [p.text.strip()[:40] for p in toc[-3:]])
print("\ncounts H1=%d H2=%d tables=%d images=%d" % (
    sum(1 for p in doc.paragraphs if p.style.name=="Heading 1"),
    sum(1 for p in doc.paragraphs if p.style.name=="Heading 2"),
    len(doc.tables), len(doc.inline_shapes)))
# stale refs
bad = []
for p in doc.paragraphs:
    for pat in ["第 13 节", "第 14 节", "第 15 节", "见 15.4", "见 15.5", "15.6", "15.7"]:
        if pat in p.text and not p.style.name.lower().startswith("toc"):
            bad.append((pat, p.text.strip()[:70]))
print("\nstale refs (non-TOC):", len(bad))
for b in bad[:10]: print("  ", b)
# new 15.4 table check
for t in doc.tables:
    if t.rows and t.rows[0].cells[0].text.strip() == "槽位（示例）":
        print("\nslot-reuse table:", len(t.rows), "x", len(t.columns))
        for r in t.rows:
            print("  ", [c.text.strip()[:22] for c in r.cells])
        break
