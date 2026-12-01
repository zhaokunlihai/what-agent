# -*- coding: utf-8 -*-
"""Second pass: body order, pseudo-headings, table geometry, code blocks."""
import json
import sys
from docx import Document
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
doc = Document(PATH)
body = doc.element.body

# map body-order: paragraph index / table index
from docx.table import Table
from docx.text.paragraph import Paragraph

items = []
pi = ti = 0
for child in body.iterchildren():
    if child.tag == qn("w:p"):
        items.append(("p", pi, Paragraph(child, doc)))
        pi += 1
    elif child.tag == qn("w:tbl"):
        items.append(("t", ti, Table(child, doc)))
        ti += 1

def max_size(p):
    mx = 0
    bold_cnt = 0
    runs = [r for r in p.runs if r.text.strip()]
    for r in runs:
        if r.font.size:
            mx = max(mx, r.font.size.pt)
        if r.bold:
            bold_cnt += 1
    return mx, bold_cnt, len(runs)

def table_width_cm(tbl):
    grid = tbl._tbl.tblGrid
    if grid is None:
        return None
    total = 0
    for col in grid.findall(qn("w:gridCol")):
        w = col.get(qn("w:w"))
        if w:
            total += int(w)
    return total / 567.0  # twips -> cm

usable = 17.2
rows_out = []
for kind, idx, obj in items:
    if kind == "p":
        txt = obj.text.strip()
        if not txt:
            rows_out.append({"k": "empty"})
            continue
        mx, bold, nruns = max_size(obj)
        rows_out.append({"k": "p", "i": idx, "size": mx, "bold": bold, "n": nruns,
                         "t": txt[:80], "chars": len(txt)})
    else:
        r = len(obj.rows); c = len(obj.columns) if r else 0
        try:
            w = table_width_cm(obj)
        except Exception:
            w = None
        hdr = [cell.text.strip()[:24] for cell in obj.rows[0].cells][:6] if r else []
        rows_out.append({"k": "t", "i": idx, "rows": r, "cols": c,
                         "w_cm": round(w, 2) if w else None,
                         "overflow": (w is not None and w > usable + 0.3),
                         "hdr": hdr})

with open(r"E:\deepseek_harsee\deepseek_agent\work\body_flow.json", "w", encoding="utf-8") as f:
    json.dump(rows_out, f, ensure_ascii=False, indent=1)

# candidate pseudo headings
cand = []
for r in rows_out:
    if r["k"] != "p":
        continue
    t = r["t"]
    if r["size"] >= 13 or (r["bold"] and r["chars"] <= 40 and not t.endswith("。")) or \
       any(t.startswith(x) for x in ("第", "一、", "二、", "三、", "四、", "五、", "六、", "七、", "八、", "九、", "十、")):
        cand.append(r)

print("body items:", len(items), "| paragraphs:", pi, "| tables:", ti)
print("\nPSEUDO HEADINGS (%d):" % len(cand))
for r in cand[:80]:
    print(f"  P{r['i']:3d} size={r['size']:<4} bold={r['bold']:<2} {r['t'][:70]}")

print("\nTABLES:")
for r in rows_out:
    if r["k"] == "t":
        print(f"  T{r['i']:3d} {r['rows']}x{r['cols']} w={r['w_cm']}cm overflow={r['overflow']} hdr={r['hdr']}")

# structural sequence (compact): show non-empty items with kind/short text
print("\nSEQUENCE (first 90 non-empty):")
n = 0
for r in rows_out:
    if r["k"] == "empty":
        continue
    n += 1
    if n > 90:
        break
    if r["k"] == "p":
        print(f"  P{r['i']:3d} [{r['size']}] {r['t'][:60]}")
    else:
        print(f"  >>> T{r['i']} {r['rows']}x{r['cols']} {r['hdr']}")
