# -*- coding: utf-8 -*-
import re, sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
A = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx")
B = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v27_20261120.docx")
def norm(s): return re.sub(r"\s+", "", s)
pieces = [norm(p.text) for p in B.paragraphs if p.text.strip()]
for t in B.tables:
    for row in t.rows:
        for c in row.cells:
            if c.text.strip(): pieces.append(norm(c.text))
alltext = "\n".join(pieces)
missing = [p.text.strip() for p in A.paragraphs if p.text.strip() and norm(p.text) and norm(p.text) not in alltext]
print("A non-empty paragraphs:", sum(1 for p in A.paragraphs if p.text.strip()))
print("missing in B:", len(missing))
for m in missing: print("  MISS:", m[:100])
# tables/images counts
print("tables:", len(A.tables), "->", len(B.tables))
print("images:", len(A.inline_shapes), "->", len(B.inline_shapes))
