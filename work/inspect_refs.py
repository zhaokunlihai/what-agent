# -*- coding: utf-8 -*-
"""Fourth pass: figure refs, duplicates context, table/paragraph formatting samples."""
import re
import sys
from collections import Counter
from docx import Document
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
doc = Document(PATH)
paras = doc.paragraphs

print("== 图 refs in text ==")
for i, p in enumerate(paras):
    t = p.text.strip()
    for m in re.finditer(r"图\s*([0-9]{1,2})", t):
        print(f"  P{i}: 图{m.group(1)}  <- {t[:70]}")

print("\n== duplicate text positions ==")
seen = {}
for i, p in enumerate(paras):
    t = re.sub(r"\s+", " ", p.text).strip()
    if len(t) >= 10:
        seen.setdefault(t, []).append(i)
for t, idxs in seen.items():
    if len(idxs) > 1:
        print(f"  {idxs}: {t[:70]}")

print("\n== paragraph alignment counter ==")
print(Counter((p.paragraph_format.alignment.name if p.paragraph_format.alignment is not None else "inherit") for p in paras))

print("\n== sample table cell formatting (T0,T2,T18) ==")
for ti in (0, 2, 18):
    tbl = doc.tables[ti]
    fonts, sizes, bolds = Counter(), Counter(), Counter()
    for row in tbl.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                for r in p.runs:
                    fonts[r.font.name] += 1
                    if r.font.size:
                        sizes[round(r.font.size.pt, 1)] += 1
                    bolds[bool(r.bold)] += 1
    print(f"  T{ti}: fonts={dict(fonts)} sizes={dict(sizes)} bold={dict(bolds)}")

print("\n== paragraphs containing images ==")
for i, p in enumerate(paras):
    if p._p.findall('.//' + qn('w:drawing')):
        print(f"  P{i} align={p.paragraph_format.alignment} runs={len(p.runs)} text={p.text[:50]!r}")

print("\n== first-row header repeat flags ==")
repeat = 0
for ti, tbl in enumerate(doc.tables):
    trPr = tbl.rows[0]._tr.trPr
    has = False
    if trPr is not None:
        has = trPr.find(qn('w:tblHeader')) is not None
    repeat += 1 if has else 0
print("tables with header repeat:", repeat, "/", len(doc.tables))

print("\n== empty paragraph positions ==")
print([i for i, p in enumerate(paras) if not p.text.strip()])
