# -*- coding: utf-8 -*-
"""Content-preservation check: every source text piece must still appear in v26."""
import re
import sys
from docx import Document
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx"

src = Document(SRC)
dst = Document(DST)

def norm(s):
    return re.sub(r"\s+", "", s)

dst_pieces = [norm(p.text) for p in dst.paragraphs if p.text.strip()]
for t in dst.tables:
    for row in t.rows:
        for c in row.cells:
            if c.text.strip():
                dst_pieces.append(norm(c.text))
dst_all = "\n".join(dst_pieces)

missing = []
for p in src.paragraphs:
    t = p.text.strip()
    if not t:
        continue
    if norm(t) and norm(t) not in dst_all:
        missing.append(t)

print("source non-empty paragraphs:", sum(1 for p in src.paragraphs if p.text.strip()))
print("missing paragraph texts:", len(missing))
for m in missing[:15]:
    print("  MISS:", m[:90])

# source code lines specifically
code_lines = []
for p in src.paragraphs:
    runs = [r for r in p.runs if r.text.strip()]
    if runs and all(r.font.name == "Consolas" for r in runs):
        code_lines.append(p.text)
miss_code = [c for c in code_lines if norm(c) and norm(c) not in dst_all]
print("\nsource code lines:", len(code_lines), "| missing:", len(miss_code))
for m in miss_code[:10]:
    print("  MISS_CODE:", m[:90])

# table cell texts preserved?
miss_cells = []
for t in src.tables:
    for row in t.rows:
        for c in row.cells:
            if c.text.strip() and norm(c.text) not in dst_all:
                miss_cells.append(c.text.strip()[:60])
print("\nmissing table cell texts:", len(miss_cells))
for m in miss_cells[:10]:
    print("  MISS_CELL:", m)
