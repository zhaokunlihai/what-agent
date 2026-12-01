# -*- coding: utf-8 -*-
import re, sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
A = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx")
B = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx")
norm = lambda s: re.sub(r"\s+", "", s)
pieces = [norm(p.text) for p in B.paragraphs if p.text.strip()]
for t in B.tables:
    for row in t.rows:
        for c in row.cells:
            if c.text.strip(): pieces.append(norm(c.text))
alltext = "\n".join(pieces)
missing = [p.text.strip() for p in A.paragraphs if p.text.strip() and norm(p.text) and norm(p.text) not in alltext]
print("v29 paragraphs:", sum(1 for p in A.paragraphs if p.text.strip()))
print("missing in v30:", len(missing))
for m in missing: print("  MISS:", m[:90])
print("\ncounts: H1=%d H2=%d tables=%d images=%d captions=%d" % (
    sum(1 for p in B.paragraphs if p.style.name=="Heading 1"),
    sum(1 for p in B.paragraphs if p.style.name=="Heading 2"),
    len(B.tables), len(B.inline_shapes),
    sum(1 for p in B.paragraphs if p.style.name=="Caption")))
print("\nrefs check:")
for pat in ["第 18 节", "第 19 节", "见 14.4", "见 15.4", "第 8 章", "13.2", "15.4", "15.5"]:
    hits = [p.text.strip() for p in B.paragraphs if pat in p.text]
    print(f"  {pat!r}: {len(hits)}", ("| " + hits[0][:80]) if hits else "")
print("\nH1 list:")
for p in B.paragraphs:
    if p.style.name == "Heading 1":
        print("  ", p.text.strip())
