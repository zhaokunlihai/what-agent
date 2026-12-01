# -*- coding: utf-8 -*-
import re, sys
from docx import Document
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
A = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx")
B = Document(r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v32_20261123.docx")
norm = lambda s: re.sub(r"\s+", "", s)
Bpieces = [norm(p.text) for p in B.paragraphs if p.text.strip()]
for t in B.tables:
    for row in t.rows:
        for c in row.cells:
            if c.text.strip(): Bpieces.append(norm(c.text))
Btext = "\n".join(Bpieces)
# v30 ch14 block
in14 = False
missing = []
for p in A.paragraphs:
    t = p.text.strip()
    if p.style.name == "Heading 1":
        in14 = t.startswith("14.")
        if in14: continue
    if not t or in14: continue
    if "打开文档后目录会自动生成" in t: continue
    if norm(t) and norm(t) not in Btext:
        missing.append(t)
print("v30 paras missing in v32 (outside ch14):", len(missing))
for m in missing[:10]: print("  MISS:", m[:90])
# old ch14 signature text should be gone
for sig in ["两种知识形态的分工", "为什么 RAG 需要 Wiki 增强", "Wiki 的代价与风险", "混合路由怎么做（参考实现：WeKnora）"]:
    hits = [p.text.strip()[:50] for p in B.paragraphs if sig in p.text]
    print(f"old sig {sig!r}: {len(hits)}")
print("\nv32 ch14 headings:")
on = False
for p in B.paragraphs:
    if p.style.name == "Heading 1":
        on = p.text.strip().startswith("14.")
        if on: print("  ", p.text.strip())
    elif on and p.style.name == "Heading 2":
        print("     ", p.text.strip())
    elif on and p.style.name == "Heading 1":
        break
print("\ncounts: H1=%d H2=%d tables=%d images=%d toc=%d" % (
    sum(1 for p in B.paragraphs if p.style.name=="Heading 1"),
    sum(1 for p in B.paragraphs if p.style.name=="Heading 2"),
    len(B.tables), len(B.inline_shapes),
    sum(1 for p in B.paragraphs if p.style.name.lower().startswith("toc"))))
