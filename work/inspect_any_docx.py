# -*- coding: utf-8 -*-
"""Quick inspector for an arbitrary docx: outline, tables, images, sample text."""
import sys
from collections import Counter
from docx import Document
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = sys.argv[1] if len(sys.argv) > 1 else r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx"
doc = Document(PATH)

print("file:", PATH)
print("paragraphs:", len(doc.paragraphs), "| tables:", len(doc.tables), "| images:", len(doc.inline_shapes))
print("styles:", dict(Counter(p.style.name for p in doc.paragraphs)))

print("\n== outline (headings / pseudo headings) ==")
for p in doc.paragraphs:
    t = p.text.strip()
    if not t:
        continue
    st = p.style.name
    sz = max([r.font.size.pt for r in p.runs if r.font.size and r.text.strip()] or [0])
    if st in ("Title", "Subtitle", "Part Heading", "Heading 1", "Heading 2", "Heading 3") or sz >= 14:
        print(f"  [{st:<12} {sz:>4}] {t[:70]}")

print("\n== tables ==")
for i, tb in enumerate(doc.tables):
    hdr = [c.text.strip()[:14] for c in tb.rows[0].cells]
    print(f"  T{i}: {len(tb.rows)}x{len(tb.columns)} {hdr}")

print("\n== non-empty paragraphs (first 60) ==")
n = 0
for p in doc.paragraphs:
    t = p.text.strip()
    if not t:
        continue
    n += 1
    if n > 60:
        break
    print(f"  [{p.style.name}] {t[:100]}")
