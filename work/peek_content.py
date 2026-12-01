# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx")
blocks = [p for p in doc.paragraphs if p.style.name == "Code Block"]
print("code blocks:", len(blocks))
for i, p in enumerate(blocks):
    txt = p.text
    if "子问题列表" in txt:
        print(f"--- block #{i} ({len(txt)} chars) ---")
        print(txt[:900])
        print("......")
print("\n== '一句话' section context ==")
for i, p in enumerate(doc.paragraphs):
    if p.style.name in ("Heading 2",) and p.text.strip() == "一句话":
        for k in range(i, min(i+3, len(doc.paragraphs))):
            print(f"  [{doc.paragraphs[k].style.name}] {doc.paragraphs[k].text.strip()[:160]}")
print("\n== chapter 9/11 tables ==")
print("T9? locate:")
for ti, t in enumerate(doc.tables):
    hdr = [c.text.strip()[:12] for c in t.rows[0].cells]
    if hdr and hdr[0] in ("情况",) or (hdr and hdr[0] == "新增/修改"):
        print(f"  T{ti} {len(t.rows)}x{len(t.columns)} hdr={hdr}")
