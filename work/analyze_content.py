# -*- coding: utf-8 -*-
"""Content-structure analysis of v26: per-chapter stats, cross refs, duplicates."""
import re
import sys
from collections import Counter, defaultdict
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v26_整理版_20261120.docx"
doc = Document(PATH)

# walk body order, split by Heading 1
sections = []
cur = {"title": "(front)", "paras": 0, "tables": 0, "images": 0, "chars": 0, "h2": []}
for child in doc.element.body.iterchildren():
    if child.tag == qn("w:p"):
        p = Paragraph(child, doc)
        t = p.text.strip()
        if p.style.name == "Heading 1":
            sections.append(cur)
            cur = {"title": t, "paras": 0, "tables": 0, "images": 0, "chars": 0, "h2": []}
            continue
        if p.style.name == "Heading 2":
            cur["h2"].append(t)
        cur["paras"] += 1
        cur["chars"] += len(t)
        if p._p.findall(".//" + qn("w:drawing")):
            cur["images"] += 1
    elif child.tag == qn("w:tbl"):
        cur["tables"] += 1
sections.append(cur)

print("== chapters ==")
for i, s in enumerate(sections):
    print(f"[{i:02d}] {s['title'][:46]:<46} paras={s['paras']:<3} tables={s['tables']:<2} imgs={s['images']} chars={s['chars']}")
    for h in s["h2"]:
        print(f"       - {h[:60]}")

# cross references
print("\n== cross references (第X节/章/步) ==")
for p in doc.paragraphs:
    t = p.text.strip()
    for m in re.finditer(r"第\s*([0-9]{1,2}|[一二三四五六七八九十]{1,2})\s*(节|章|步|部分)", t):
        print(f"  {m.group(0)}  <- {t[:80]}")

# duplicate paragraphs
print("\n== duplicate paragraph texts (len>=25) ==")
seen = defaultdict(list)
for i, p in enumerate(doc.paragraphs):
    t = re.sub(r"\s+", " ", p.text).strip()
    if len(t) >= 25:
        seen[t].append(i)
for t, idxs in seen.items():
    if len(idxs) > 1:
        print(f"  {idxs}: {t[:70]}")

# duplicate tables by header + first col
print("\n== tables fingerprint ==")
fp = defaultdict(list)
for ti, tbl in enumerate(doc.tables):
    try:
        hdr = tuple(c.text.strip() for c in tbl.rows[0].cells)
        first = tuple(r.cells[0].text.strip() for r in tbl.rows[1:4])
        fp[(len(tbl.rows), len(tbl.columns), hdr[:4], first)].append(ti)
    except Exception:
        pass
for k, idxs in fp.items():
    if len(idxs) > 1:
        print(f"  duplicate-ish tables {idxs}: {k[2]}")
print("total tables:", len(doc.tables))

# 12.3 context
print("\n== context around duplicate JSON (12.3) ==")
for p in doc.paragraphs:
    if p.style.name in ("Heading 2",) and "12.3" in p.text:
        start = p
        break
else:
    start = None
if start is not None:
    nxt = []
    el = start._p.getnext()
    cnt = 0
    while el is not None and cnt < 8:
        if el.tag == qn("w:p"):
            pp = Paragraph(el, doc)
            nxt.append((pp.style.name, pp.text.strip()[:70]))
            cnt += 1
        el = el.getnext()
    for s, t in nxt:
        print(f"  [{s}] {t!r}")
