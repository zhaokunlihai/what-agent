import sys, os, docx, difflib
from docx.table import Table
from docx.text.paragraph import Paragraph

def lines(path):
    d = docx.Document(path)
    out = []
    for child in d.element.body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p':
            t = Paragraph(child, d).text.strip()
            if t:
                out.append(t)
        elif tag == 'tbl':
            tb = Table(child, d)
            out.append(f"[表 {len(tb.rows)}x{len(tb.columns)}]")
            for r in tb.rows:
                out.append("  " + " | ".join(c.text.strip().replace("\n", " ") for c in r.cells))
    return out

folder = sys.argv[1]
files = sorted([f for f in os.listdir(folder) if f.endswith('.docx')],
               key=lambda x: int(''.join(ch for ch in x.split('_v')[1].split('_')[0])))
prev = None
for f in files:
    cur = lines(os.path.join(folder, f))
    tag = f.split('_v')[1].split('_')[0]
    if prev is None:
        print(f"=== v{tag} (首版, {len(cur)} 行) ===")
        prev = cur
        continue
    diff = list(difflib.unified_diff(prev, cur, lineterm='', n=0))
    add = [x[1:] for x in diff if x.startswith('+') and not x.startswith('+++')]
    rem = [x[1:] for x in diff if x.startswith('-') and not x.startswith('---')]
    print(f"\n=== v{tag}: -{len(rem)} +{len(add)} 行, 总行数 {len(cur)} ===")
    for x in rem[:20]:
        print("  - " + x.strip()[:100])
    if len(rem) > 20:
        print(f"  ... 还有 {len(rem)-20} 行删除")
    for x in add[:25]:
        print("  + " + x.strip()[:100])
    if len(add) > 25:
        print(f"  ... 还有 {len(add)-25} 行新增")
    prev = cur
