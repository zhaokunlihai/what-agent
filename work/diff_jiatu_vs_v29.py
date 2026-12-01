# -*- coding: utf-8 -*-
"""Compare 加图.docx with v29: new/deleted paragraphs, table diff, new images."""
import re
import sys
from collections import Counter
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

A_PATH = r"E:\xwechat_files\wxid_298whxvbdx5922_a6e0\temp\RWTemp\2026-11\ec33ee5908eccc97519acb78db3ba875\加图.docx"
B_PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx"

A = Document(A_PATH)
B = Document(B_PATH)


def seq(doc):
    out = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            p = Paragraph(child, doc)
            img = bool(p._p.findall(".//" + qn("w:drawing")))
            out.append(("p", p.text.strip(), img, p.style.name))
        elif child.tag == qn("w:tbl"):
            t = Table(child, doc)
            out.append(("t", tuple(c.text.strip()[:12] for c in t.rows[0].cells), len(t.rows), len(t.columns)))
    return out


sa, sb = seq(A), seq(B)
print("A items:", len(sa), "| B items:", len(sb))
print("A images:", sum(1 for x in sa if x[0] == "p" and x[2]), "| B images:", sum(1 for x in sb if x[0] == "p" and x[2]))
print("A tables:", sum(1 for x in sa if x[0] == "t"), "| B tables:", sum(1 for x in sb if x[0] == "t"))

ta = [x[1] for x in sa if x[0] == "p" and x[1]]
tb = [x[1] for x in sb if x[0] == "p" and x[1]]
norm = lambda s: re.sub(r"\s+", "", s)
setb = {norm(x) for x in tb}
new = [x for x in ta if norm(x) not in setb]
seta = {norm(x) for x in ta}
deleted = [x for x in tb if norm(x) not in seta]
print("\nnew paragraphs in A (not in B):", len(new))
for x in new[:60]:
    print("  +", x[:110])
print("\ndeleted from B:", len(deleted))
for x in deleted[:30]:
    print("  -", x[:110])

print("\n== A body order around first 20 items ==")
for i, x in enumerate(sa[:20]):
    if x[0] == "p":
        print(f"  {i:3d} P img={x[2]} [{x[3]}] {x[1][:70]!r}")
    else:
        print(f"  {i:3d} T {x[2]}x{x[3]} {x[1]}")

print("\n== positions of Title/Part/extra content ==")
for i, x in enumerate(sa):
    if x[0] == "p" and x[1] in ("复杂问题怎么走", "第一部分　方案总览"):
        print(f"  {i}: [{x[3]}] {x[1]!r}")
print("\n== image positions in A ==")
for i, x in enumerate(sa):
    if x[0] == "p" and x[2]:
        nxt = sa[i + 1] if i + 1 < len(sa) else None
        cap = nxt[1][:60] if nxt and nxt[0] == "p" else ""
        print(f"  {i}: caption={cap!r}")
