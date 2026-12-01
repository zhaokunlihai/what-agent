# -*- coding: utf-8 -*-
"""Third pass: styles, numbering, images, table styles, captions, code blocks."""
import sys
from collections import Counter
from docx import Document
from docx.oxml.ns import qn

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v25_20261120.docx"
doc = Document(PATH)

print("== styles in use ==")
print(Counter(p.style.name for p in doc.paragraphs))
print("== Normal style ==")
n = doc.styles["Normal"]
print("font:", n.font.name, "size:", n.font.size, "bold:", n.font.bold)
pf = n.paragraph_format
print("spacing before/after:", pf.space_before, pf.space_after, "line:", pf.line_spacing, "first_line:", pf.first_line_indent, "align:", pf.alignment)

print("== styles defined ==")
for s in doc.styles:
    try:
        if s.type is not None and s.name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3", "Heading 4", "Caption", "Table Grid", "List Paragraph"):
            f = s.font
            print(f"  {s.name:<14} type={s.type} font={f.name} size={f.size} bold={f.bold} color={f.color.rgb if f.color and f.color.type else None}")
    except Exception as e:
        print("  err", e)

print("== table styles ==")
print(Counter(t.style.name if t.style is not None else "<none>" for t in doc.tables))

print("== images ==")
for i, sh in enumerate(doc.inline_shapes):
    print(f"  img{i}: type={sh.type} w={sh.width.cm:.2f}cm h={sh.height.cm:.2f}cm")

print("== headers/footers ==")
for si, sec in enumerate(doc.sections):
    hdr = " | ".join(p.text.strip() for p in sec.header.paragraphs if p.text.strip())
    ftr = " | ".join(p.text.strip() for p in sec.footer.paragraphs if p.text.strip())
    print(f"  sec{si}: header={hdr!r} footer={ftr!r}")

print("== body children tags ==")
print(Counter(el.tag.split('}')[-1] for el in doc.element.body.iterchildren()))

# code blocks: consecutive groups of Consolas-only paragraphs
paras = doc.paragraphs
groups = []
cur = []
for i, p in enumerate(paras):
    is_code = bool(p.runs) and all((r.font.name == "Consolas") or (not r.text.strip()) for r in p.runs if r.text.strip())
    if is_code:
        cur.append(i)
    else:
        if cur:
            groups.append((cur[0], cur[-1], len(cur)))
            cur = []
if cur:
    groups.append((cur[0], cur[-1], len(cur)))
print("== code blocks (%d) ==" % len(groups))
for g in groups:
    print("  P%d-P%d (%d lines)" % g)

# caption-ish: 8.5pt paragraphs
caps = [(i, p.text.strip()[:60]) for i, p in enumerate(paras)
        if p.text.strip() and p.runs and all((r.font.size and abs(r.font.size.pt - 8.5) < 0.01) for r in p.runs if r.text.strip())]
print("== 8.5pt paragraphs (%d) ==" % len(caps))
for c in caps[:20]:
    print("  P%d %s" % c)
