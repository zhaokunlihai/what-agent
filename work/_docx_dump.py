import sys, docx
d = docx.Document(sys.argv[1])
body = d.element.body
from docx.table import Table
from docx.text.paragraph import Paragraph
out = []
ti = 0
for child in body.iterchildren():
    tag = child.tag.split('}')[-1]
    if tag == 'p':
        p = Paragraph(child, d)
        st = p.style.name or ""
        if st.startswith('toc') or st == 'TOC Title':
            continue
        t = p.text.strip()
        if not t:
            continue
        if st.startswith('Heading') or st in ('Title', 'Subtitle', 'Part Heading'):
            out.append(f"\n{'#'*(1 if st=='Heading 1' else 2) if st.startswith('Heading') else '=='} {t}")
        elif st.startswith('Code'):
            out.append(f"    [code] {t[:200]}")
        elif st == 'Caption':
            out.append(f"    <{t}>")
        else:
            out.append(t)
    elif tag == 'tbl':
        ti += 1
        tb = Table(child, d)
        rows = []
        for r in tb.rows:
            rows.append(" | ".join(c.text.strip().replace("\n", " ") for c in r.cells))
        out.append(f"    <<表{ti} {len(tb.rows)}x{len(tb.columns)}>>")
        for r in rows[:12]:
            out.append("    " + r[:400])
print("\n".join(out))
