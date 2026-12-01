# -*- coding: utf-8 -*-
import sys, re
from docx import Document
from docx.oxml.ns import qn
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx")
print("tables:", len(doc.tables), "| images:", len(doc.inline_shapes), "| H2:", sum(1 for p in doc.paragraphs if p.style.name=="Heading 2"))
print("\nchapter 4 outline:")
in4 = False
for p in doc.paragraphs:
    if p.style.name == "Heading 1":
        in4 = p.text.strip().startswith("4.")
        if in4: print(" ", p.text.strip())
    elif p.style.name == "Heading 2" and in4:
        print("   ", p.text.strip())
        if p.text.strip().startswith("4.10"): break
print("\n4.7 section:")
h = None
for i,p in enumerate(doc.paragraphs):
    if p.style.name=="Heading 2" and p.text.strip().startswith("4.7"):
        h=i; break
for k in range(h, h+12):
    p = doc.paragraphs[k]
    print(f"  [{p.style.name}] {p.text.strip()[:90]!r}")
print("\ncode block first lines:")
for p in doc.paragraphs:
    if p.style.name=="Code Block" and "_contract_check" in p.text:
        for line in p.text.split("\n")[:8]: print("   ", line)
        break
print("\n4.8(new) section end / figure placement:")
for i,p in enumerate(doc.paragraphs):
    if p.style.name=="Heading 2" and p.text.strip().startswith("4.8"):
        for k in range(i, i+6):
            q = doc.paragraphs[k]
            img = bool(q._p.findall('.//' + qn('w:drawing')))
            print(f"  [{q.style.name}] img={img} {q.text.strip()[:70]!r}")
        break
