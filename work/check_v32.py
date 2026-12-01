# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v32_20261123.docx")
print("paragraphs:", len(doc.paragraphs), "| tables:", len(doc.tables), "| images:", len(doc.inline_shapes))
toc_paras = [p for p in doc.paragraphs if p.style.name.lower().startswith("toc")]
print("TOC paragraphs:", len(toc_paras))
print("\nTOC head:")
for p in toc_paras[:12]:
    print("  ", p.style.name, "|", p.text.strip()[:70])
print("\nTOC around chapter 14:")
for i,p in enumerate(toc_paras):
    if "14." in p.text[:5]:
        for q in toc_paras[i:i+10]:
            print("  ", q.text.strip()[:70])
        break
print("\nlast TOC entries:")
for p in toc_paras[-8:]:
    print("  ", p.text.strip()[:70])
