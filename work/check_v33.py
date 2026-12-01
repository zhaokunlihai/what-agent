# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v33_20261123.docx")
print("paragraphs:", len(doc.paragraphs), "| tables:", len(doc.tables), "| images:", len(doc.inline_shapes))
on = False
for p in doc.paragraphs:
    if p.style.name == "Heading 1":
        on = p.text.strip().startswith("15.")
        if on: print("\n" + p.text.strip())
    elif on and p.style.name == "Heading 2":
        print("  ", p.text.strip())
    elif on and p.style.name == "Heading 1":
        break
# stale refs scan
print("\nstale refs:")
import re
for p in doc.paragraphs:
    for pat in ["第 13 节", "第 14 节", "第 15 节", "见 15.4", "见 15.5", "15.6", "15.7"]:
        if pat in p.text:
            print("  ", pat, "->", p.text.strip()[:80])
