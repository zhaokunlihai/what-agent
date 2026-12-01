# -*- coding: utf-8 -*-
"""Verify v26 output: styles, headings, tables, code, captions, footer, content counts."""
import sys
from collections import Counter
from docx import Document
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx"

src = Document(SRC)
dst = Document(DST)

def total_chars(d):
    return sum(len(p.text) for p in d.paragraphs)

print("paragraphs: src=%d dst=%d" % (len(src.paragraphs), len(dst.paragraphs)))
print("tables: src=%d dst=%d" % (len(src.tables), len(dst.tables)))
print("chars: src=%d dst=%d" % (total_chars(src), total_chars(dst)))
print("styles:", dict(Counter(p.style.name for p in dst.paragraphs)))

print("\nheadings:")
for p in dst.paragraphs:
    if p.style.name.startswith("Heading") or p.style.name in ("Title", "Subtitle", "TOC Title"):
        print(f"  [{p.style.name:<10}] {p.text.strip()[:60]}")

print("\ncaption order:")
for p in dst.paragraphs:
    if p.style.name == "Caption":
        print("  ", p.text.strip()[:50])

print("\ncode blocks:", sum(1 for p in dst.paragraphs if p.style.name == "Code Block"))
for p in dst.paragraphs:
    if p.style.name == "Code Block":
        print("  first block text:", p.text[:80].replace("\n", " | "))
        break

print("\ntable widths:")
ws = []
for t in dst.tables:
    grid = t._tbl.tblGrid
    w = sum(int(c.get(qn("w:w")) or 0) for c in grid.findall(qn("w:gridCol"))) / 567.0
    ws.append(round(w, 2))
print("  min/max:", min(ws), max(ws), "| count 17.0:", sum(1 for x in ws if abs(x - 17.0) < 0.05))
print("  header repeat:", sum(1 for t in dst.tables if t.rows[0]._tr.trPr is not None and t.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None))

print("\nempty paragraphs:", sum(1 for p in dst.paragraphs if not p.text.strip() and not p._p.findall('.//' + qn('w:drawing'))))
print("image paragraphs:", sum(1 for p in dst.paragraphs if p._p.findall('.//' + qn('w:drawing'))))

print("\nfooter:", [p.text for p in dst.sections[0].footer.paragraphs])
print("TOC field:", len(dst.element.body.findall('.//' + qn('w:fldSimple'))))
for fld in dst.element.body.findall('.//' + qn('w:fldSimple')):
    print("  instr:", fld.get(qn("w:instr")))

print("\nfirst 6 paragraphs:")
for p in dst.paragraphs[:6]:
    print(f"  [{p.style.name}] {p.text.strip()[:60]!r}")

# duplicates still present? (content check)
import re
from collections import Counter as C
norm = C()
for p in dst.paragraphs:
    t = re.sub(r"\s+", " ", p.text).strip()
    if len(t) >= 10:
        norm[t] += 1
print("\nduplicate paragraph groups:", sum(1 for c in norm.values() if c >= 2))

# settings updateFields
print("updateFields:", dst.settings.element.find(qn("w:updateFields")) is not None)
