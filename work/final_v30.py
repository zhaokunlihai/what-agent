# -*- coding: utf-8 -*-
import sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
B = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx")
print("counts: H1=%d H2=%d tables=%d images=%d captions=%d" % (
    sum(1 for p in B.paragraphs if p.style.name=="Heading 1"),
    sum(1 for p in B.paragraphs if p.style.name=="Heading 2"),
    len(B.tables), len(B.inline_shapes),
    sum(1 for p in B.paragraphs if p.style.name=="Caption")))
bad = [p.text.strip() for p in B.paragraphs if "15.x" in p.text or "×1.3" in p.text]
print("15.x placeholders:", sum(1 for p in B.paragraphs if "15.x" in p.text))
# 检查图片所在段落和 captions 顺序
print("\ncaptions order:")
for p in B.paragraphs:
    if p.style.name == "Caption":
        print("  ", p.text.strip()[:60])
# 检查新章 14 的表格行
print("\nch14 tables row counts:")
import re
on = False
for p in B.paragraphs:
    if p.style.name == "Heading 1":
        on = p.text.strip().startswith("14.")
print("H1 14 exists:", any(p.style.name=="Heading 1" and p.text.startswith("14.") for p in B.paragraphs))
print("15.x check done")
