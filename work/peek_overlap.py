# -*- coding: utf-8 -*-
import sys
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
doc = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx")
seq = []
for child in doc.element.body.iterchildren():
    if child.tag == qn("w:p"):
        seq.append(("p", Paragraph(child, doc)))
    elif child.tag == qn("w:tbl"):
        seq.append(("t", Table(child, doc)))
cur = None
wanted = {"8. 核对与日志", "18. 合并、核对、最终答案", "4.7", "4.9"}
for kind, obj in seq:
    if kind == "p" and obj.style.name == "Heading 1":
        cur = obj.text.strip()
    if kind == "p" and obj.style.name == "Heading 2":
        print(f"\n### H2: {obj.text.strip()}")
        continue
    if cur not in wanted:
        continue
    if kind == "p":
        t = obj.text.strip()
        if t:
            print(f"  [{obj.style.name}] {t[:120]}")
    else:
        hdr = [c.text.strip()[:16] for c in obj.rows[0].cells]
        print(f"  >>> TABLE {len(obj.rows)}x{len(obj.columns)} hdr={hdr}")
