import sys, docx
from collections import Counter
d = docx.Document(sys.argv[1])
paras = d.paragraphs
print("样式分布:", dict(Counter((x.style.name or "?") for x in paras).most_common()))
print("--- 大纲 ---")
for i, x in enumerate(paras):
    st = (x.style.name or "")
    t = x.text.strip()
    if not t:
        continue
    if st.lower().startswith(("heading", "title", "subtitle", "part")) or "标题" in st:
        print(f"[{i}] ({st}) {t[:90]}")
