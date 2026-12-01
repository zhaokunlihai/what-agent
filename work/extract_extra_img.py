# -*- coding: utf-8 -*-
import sys, zipfile, os
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
A = r"E:\xwechat_files\wxid_298whxvbdx5922_a6e0\temp\RWTemp\2026-11\ec33ee5908eccc97519acb78db3ba875\加图.docx"
B = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx"
out = r"E:\deepseek_harsee\deepseek_agent\work\media"
os.makedirs(out, exist_ok=True)
def media(p):
    with zipfile.ZipFile(p) as z:
        return {n: z.read(n) for n in z.namelist() if n.startswith("word/media/")}
ma, mb = media(A), media(B)
print("A media:", len(ma), "| B media:", len(mb))
extra = [n for n in ma if n not in mb]
print("extra:", extra)
for n in extra:
    dest = os.path.join(out, os.path.basename(n))
    with open(dest, "wb") as f:
        f.write(ma[n])
    print("saved", dest, len(ma[n]))
# also list sizes
for n in sorted(ma):
    print(n, len(ma[n]))
