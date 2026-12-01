import sys, docx
p = sys.argv[1]
d = docx.Document(p)
paras = d.paragraphs
body_chars = sum(len(x.text) for x in paras)
print("FILE:", p)
print("段落总数:", len(paras), "| 正文字符数:", body_chars, "| 表格数:", len(d.tables),
      "| 内嵌图片数:", len(d.inline_shapes))
print("---- 标题/样式分布 ----")
from collections import Counter
c = Counter(x.style.name for x in paras)
for k, v in c.most_common():
    print(f"  {k}: {v}")
print("---- 大纲(标题段落) ----")
for i, x in enumerate(paras):
    st = x.style.name or ""
    t = x.text.strip()
    if not t:
        continue
    if st.startswith("Heading") or st in ("Title", "Subtitle") or (len(t) < 40 and ("标题" in st or "题" in st)):
        print(f"[{i}] ({st}) {t[:80]}")
print("---- 表格概览 ----")
for ti, tb in enumerate(d.tables):
    hdr = " | ".join(cell.text.strip().replace("\n", " ")[:18] for cell in tb.rows[0].cells) if tb.rows else ""
    print(f"表{ti+1}: {len(tb.rows)}行 x {len(tb.columns)}列 | 表头: {hdr[:150]}")
print("---- 前 25 个非空段落(前80字) ----")
n = 0
for i, x in enumerate(paras):
    t = x.text.strip()
    if not t:
        continue
    print(f"[{i}] {t[:80]}")
    n += 1
    if n >= 25:
        break
