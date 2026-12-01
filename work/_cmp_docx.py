import sys, os, docx
from docx.table import Table
from docx.text.paragraph import Paragraph
from collections import Counter

folder = sys.argv[1]
files = sorted(os.listdir(folder))
for f in files:
    if not f.endswith('.docx'):
        continue
    p = os.path.join(folder, f)
    d = docx.Document(p)
    paras = d.paragraphs
    chars = sum(len(x.text) for x in paras)
    tchars = 0
    for tb in d.tables:
        for r in tb.rows:
            for c in r.cells:
                tchars += len(c.text)
    h1 = [x.text.strip() for x in paras if x.style.name == 'Heading 1']
    print(f"{f}\n  段落{len(paras)} 正文{chars}字 表格{len(d.tables)}({tchars}字) 图{len(d.inline_shapes)} 一级标题{len(h1)}")
    print("  H1: " + " / ".join(h1))
