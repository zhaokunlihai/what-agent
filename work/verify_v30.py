# -*- coding: utf-8 -*-
import sys, re
from docx import Document
from docx.oxml.ns import qn
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx")
print("tables:", len(doc.tables), "| images:", len(doc.inline_shapes), "| H1:", sum(1 for p in doc.paragraphs if p.style.name=="Heading 1"), "| H2:", sum(1 for p in doc.paragraphs if p.style.name=="Heading 2"))
print("\nchapter 14 + part5 outline:")
on = False
for p in doc.paragraphs:
    if p.style.name == "Heading 1" and p.text.strip().startswith("14. "):
        on = True
    elif p.style.name == "Heading 1" and p.text.strip().startswith("15. "):
        on = False
    if on or p.style.name == "Part Heading":
        print(f"  [{p.style.name}] {p.text.strip()}")
print("\ncaptions:")
for p in doc.paragraphs:
    if p.style.name == "Caption":
        print("  ", p.text.strip())
