# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx")
print("== P0-P2 ==")
for i in range(3):
    p = doc.paragraphs[i]
    print(i, repr(p.text[:80]))
print("\n== paragraphs with max run size in [9.9,11.2) and text len<=30 ==")
for i,p in enumerate(doc.paragraphs):
    mx = max([r.font.size.pt for r in p.runs if r.font.size and r.text.strip()] or [0])
    t = p.text.strip()
    if 9.9 <= mx < 11.2 and 0 < len(t) <= 30:
        b = any(r.bold for r in p.runs if r.text.strip())
        print(f"  P{i:3d} size={mx} bold={b} {t}")
print("\n== 9pt bold labels ==")
for i,p in enumerate(doc.paragraphs):
    mx = max([r.font.size.pt for r in p.runs if r.font.size and r.text.strip()] or [0])
    t = p.text.strip()
    if 8.8 <= mx < 9.3 and t and len(t) <= 30:
        print(f"  P{i:3d} size={mx} {t}")
