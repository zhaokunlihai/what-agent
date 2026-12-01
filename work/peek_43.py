# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v27_20261120.docx")
paras = doc.paragraphs
start = None
for i, p in enumerate(paras):
    if p.style.name == "Heading 2" and p.text.strip().startswith("4.3"):
        start = i; break
for k in range(start, min(start + 10, len(paras))):
    p = paras[k]
    print(f"P{k:3d} [{p.style.name}] {p.text.strip()[:110]!r}")
