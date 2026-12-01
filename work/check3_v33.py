# -*- coding: utf-8 -*-
import re, sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
A = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v32_20261123.docx")
B = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v33_20261123.docx")
norm = lambda s: re.sub(r"\s+", "", s)
Bpieces = [norm(p.text) for p in B.paragraphs if p.text.strip()]
for t in B.tables:
    for row in t.rows:
        for c in row.cells:
            if c.text.strip(): Bpieces.append(norm(c.text))
Btext = "\n".join(Bpieces)
in15 = False
missing = []
for p in A.paragraphs:
    t = p.text.strip()
    if p.style.name == "Heading 1":
        in15 = t.startswith("15.")
        if in15: continue
    if not t or in15: continue
    if p.style.name.lower().startswith("toc"): continue
    if norm(t) and norm(t) not in Btext:
        missing.append(t)
print("v32 paragraphs missing in v33 (outside ch15, non-TOC):", len(missing))
for m in missing[:10]: print("  MISS:", m[:90])
# refs check
for pat in ["见 15.3", "见 15.4", "第 16 章：查库", "第 17 章：查文档", "第 18 章：读知识页"]:
    hits = [p.text.strip()[:60] for p in B.paragraphs if pat in p.text]
    print(f"  {pat!r}: {len(hits)}")
print("TOC entries:", sum(1 for p in B.paragraphs if p.style.name.lower().startswith("toc")))
