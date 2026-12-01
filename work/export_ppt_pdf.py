# -*- coding: utf-8 -*-
"""用 PowerPoint COM 把 pptx 导成 PDF，供视觉检查排版是否溢出。"""
from pathlib import Path
import win32com.client as win32

src = Path("output/汇报-dsagent阶段交付与自检-20261201.pptx").resolve()
dst = Path("work/_preview_report.pdf").resolve()
if dst.exists():
    dst.unlink()

app = win32.Dispatch("PowerPoint.Application")
pres = None
try:
    pres = app.Presentations.Open(str(src), WithWindow=False)
    pres.SaveAs(str(dst), 32)  # ppSaveAsPDF
finally:
    if pres is not None:
        try:
            pres.Close()
        except Exception:
            pass
    try:
        app.Quit()
    except Exception:
        pass
print("PDF", dst, dst.stat().st_size, "bytes")
