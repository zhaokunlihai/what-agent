# -*- coding: utf-8 -*-
import sys
from docx import Document
from docx.oxml.ns import qn
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v31_目录版_20261123.docx")
print("paragraphs:", len(doc.paragraphs))
print("fields(simple):", len(doc.element.body.findall('.//' + qn('w:fldSimple'))))
print("fldChar:", len(doc.element.body.findall('.//' + qn('w:fldChar'))))
start = None
for i,p in enumerate(doc.paragraphs):
    if p.style.name == "TOC Title":
        start = i; break
print("TOC title index:", start)
for k in range(max(0,start), min(start+25, len(doc.paragraphs))):
    p = doc.paragraphs[k]
    print(f"P{k:3d} [{p.style.name}] {p.text[:90]!r}")
styles = {}
for p in doc.paragraphs:
    styles[p.style.name] = styles.get(p.style.name,0)+1
print("styles:", styles)
