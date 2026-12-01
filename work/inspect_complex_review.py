# -*- coding: utf-8 -*-
"""Inspect the target docx: structure, styles, tables, headings, anomalies."""
import json
import re
import sys
from collections import Counter

from docx import Document
from docx.shared import Pt

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
OUT = r"E:\deepseek_harsee\deepseek_agent\work\docx_report.json"

doc = Document(PATH)

paras = doc.paragraphs
styles = Counter(p.style.name if p.style is not None else "<none>" for p in paras)
empty = sum(1 for p in paras if not p.text.strip())
total_chars = sum(len(p.text) for p in paras)
empty_runs = sum(1 for p in paras for r in p.runs if not r.text)

def num_pr(p):
    pPr = p._p.pPr
    if pPr is None:
        return None
    numPr = pPr.numPr
    if numPr is None:
        return None
    ilvl = numPr.ilvl.val if numPr.ilvl is not None else None
    numId = numPr.numId.val if numPr.numId is not None else None
    return {"ilvl": ilvl, "numId": numId}

headings = []
for i, p in enumerate(paras):
    t = p.text.strip()
    if not t:
        continue
    st = p.style.name if p.style is not None else ""
    is_h = st.lower().startswith("heading") or st in ("Title", "Subtitle") or num_pr(p) is not None
    if is_h:
        headings.append({"idx": i, "style": st, "level": (p.style.style_id if p.style else ""),
                         "text": t[:120]})

# tables
tables = []
for ti, tbl in enumerate(doc.tables):
    rows = len(tbl.rows)
    cols = len(tbl.columns) if rows else 0
    cells_text = []
    empty_cells = 0
    for r in tbl.rows:
        for c in r.cells:
            txt = c.text.strip()
            if not txt:
                empty_cells += 1
    tables.append({"index": ti, "rows": rows, "cols": cols,
                   "style": (tbl.style.name if tbl.style is not None else ""),
                   "empty_cells": empty_cells,
                   "first_row": [c.text.strip()[:40] for c in tbl.rows[0].cells][:8] if rows else []})

# fonts used
fonts = Counter()
sizes = Counter()
for p in paras:
    for r in p.runs:
        if r.font.name:
            fonts[r.font.name] += 1
        if r.font.size:
            sizes[round(r.font.size.pt, 1)] += 1

# duplicate paragraph texts
norm = Counter()
for p in paras:
    t = re.sub(r"\s+", " ", p.text).strip()
    if len(t) >= 10:
        norm[t] += 1
dups = [(t, c) for t, c in norm.items() if c >= 2]
dups.sort(key=lambda x: -x[1])

# consecutive empty paragraphs
max_consec_empty = 0
run_empty = 0
for p in paras:
    if not p.text.strip():
        run_empty += 1
        max_consec_empty = max(max_consec_empty, run_empty)
    else:
        run_empty = 0

# inline shapes
try:
    shapes = len(doc.inline_shapes)
except Exception:
    shapes = -1

sections = []
for s in doc.sections:
    sections.append({
        "page_w_cm": round(s.page_width.cm, 2) if s.page_width else None,
        "page_h_cm": round(s.page_height.cm, 2) if s.page_height else None,
        "left_cm": round(s.left_margin.cm, 2) if s.left_margin else None,
        "right_cm": round(s.right_margin.cm, 2) if s.right_margin else None,
    })

outline = [{"i": i, "style": p.style.name, "text": p.text.strip()[:110],
            "chars": len(p.text.strip())}
           for i, p in enumerate(paras) if p.text.strip()][:120]

report = {
    "file": PATH,
    "paragraphs": len(paras),
    "empty_paragraphs": empty,
    "max_consecutive_empty": max_consec_empty,
    "empty_runs": empty_runs,
    "total_chars": total_chars,
    "inline_shapes": shapes,
    "tables_count": len(tables),
    "tables": tables,
    "styles": dict(styles.most_common()),
    "heading_count": len(headings),
    "headings": headings[:120],
    "fonts": dict(fonts.most_common(20)),
    "sizes": dict(sizes.most_common(20)),
    "duplicate_paragraphs": [{"text": t, "count": c} for t, c in dups[:30]],
    "sections": sections,
    "first_paragraphs": outline,
}

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)

print("paragraphs:", len(paras))
print("empty paragraphs:", empty, "| max consecutive empty:", max_consec_empty)
print("total chars:", total_chars)
print("inline shapes/images:", shapes)
print("tables:", len(tables))
print("styles:", dict(styles.most_common(12)))
print("headings:", len(headings))
print("fonts:", dict(fonts.most_common(10)))
print("sizes:", dict(sizes.most_common(10)))
print("duplicate paragraph texts:", len(dups), "| top:", dups[:5])
print("sections:", sections)
print("\nHEADINGS (first 60):")
for h in headings[:60]:
    print(f"  [{h['idx']:4d}] {h['style']:<14} {h['text']}")
print("\nREPORT ->", OUT)
