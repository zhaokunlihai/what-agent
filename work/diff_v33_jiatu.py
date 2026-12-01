# -*- coding: utf-8 -*-
import re, sys, zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from docx import Document
from docx.oxml.ns import qn
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

A_PATH = r"E:\xwechat_files\wxid_298whxvbdx5922_a6e0\temp\RWTemp\2026-11\ec33ee5908eccc97519acb78db3ba875\加图.docx"
B_PATH = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v33_20261123.docx"

def pages(path):
    try:
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("docProps/app.xml"))
            ns = {"ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"}
            for tag in ("Pages", "Words", "Characters"):
                el = root.find(f"ep:{tag}", ns)
                if el is not None:
                    yield tag, el.text
    except Exception as e:
        yield "err", str(e)

A, B = Document(A_PATH), Document(B_PATH)
for name, path in (("加图", A_PATH), ("v33", B_PATH)):
    print(name, "app.xml:", dict(pages(path)))

def info(doc):
    heads = [(p.style.name, p.text.strip()) for p in doc.paragraphs if p.style.name in ("Part Heading","Heading 1","Heading 2")]
    return len(doc.paragraphs), len(doc.tables), len(doc.inline_shapes), heads

for name, doc in (("加图", A), ("v33", B)):
    p, t, i, h = info(doc)
    print(f"{name}: paragraphs={p} tables={t} images={i} headings={len(h)}")

def norm(s): return re.sub(r"\s+", "", s)
def texts(doc):
    out = []
    for p in doc.paragraphs:
        st = p.style.name or ""
        if st.lower().startswith("toc"):
            continue
        if p.text.strip():
            out.append(norm(p.text))
    return out

ta, tb = texts(A), texts(B)
seta, setb = set(ta), set(tb)
new_in_b = [x for x in tb if x not in seta]
only_in_a = [x for x in ta if x not in setb]
print("\n加图 paragraphs:", len(ta), "| v33 paragraphs:", len(tb))
print("only in 加图:", len(only_in_a))
for x in only_in_a[:25]: print("  -", x[:80])
print("only in v33:", len(new_in_b))
for x in new_in_b[:25]: print("  +", x[:80])

# headings diff
_,_,_,ha = info(A); _,_,_,hb = info(B)
sa = [h[1] for h in ha]; sb = [h[1] for h in hb]
print("\nheadings only in 加图:")
for x in sa:
    if x not in sb: print("  -", x[:60])
print("headings only in v33:")
for x in sb:
    if x not in sa: print("  +", x[:60])
