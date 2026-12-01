# -*- coding: utf-8 -*-
"""Verify v27 outline order and content fixes."""
import sys
from collections import Counter
from docx import Document

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v27_20261120.docx"
doc = Document(PATH)

print("styles:", dict(Counter(p.style.name for p in doc.paragraphs)))
print("\n== outline ==")
for p in doc.paragraphs:
    st = p.style.name
    if st in ("Part Heading", "Heading 1", "Heading 2"):
        indent = {"Part Heading": "", "Heading 1": "  ", "Heading 2": "    "}[st]
        print(f"{indent}{p.text.strip()}")

print("\n== checks ==")
print("第 16 节:", sum(1 for p in doc.paragraphs if "第 16 节" in p.text))
print("第 18 节:", sum(1 for p in doc.paragraphs if "第 18 节" in p.text))
json_blocks = [p for p in doc.paragraphs if p.style.name == "Code Block" and "子问题列表" in p.text]
print("JSON 子问题列表 code blocks:", len(json_blocks))
for b in json_blocks:
    print("  len:", len(b.text), "| 4th item 公司:", "null" if '"公司":null' in b.text else "non-null")
print("parts:", sum(1 for p in doc.paragraphs if p.style.name == "Part Heading"))
print("H1:", sum(1 for p in doc.paragraphs if p.style.name == "Heading 1"))
print("H2:", sum(1 for p in doc.paragraphs if p.style.name == "Heading 2"))
print("tables:", len(doc.tables), "| images:", len(doc.inline_shapes))
print("total chars:", sum(len(p.text) for p in doc.paragraphs))
