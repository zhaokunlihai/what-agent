# -*- coding: utf-8 -*-
"""用 Excel COM 打开台账，强制重算并读回关键单元格，验证公式无错。"""
import os
from pathlib import Path

import win32com.client as win32

p = Path("output/工作任务台账模板-20261201.xlsx").resolve()
app = win32.gencache.EnsureDispatch("Excel.Application")
app.Visible = False
app.DisplayAlerts = False
try:
    wb = app.Workbooks.Open(str(p))
    app.CalculateFullRebuild()
    ws = wb.Worksheets("任务清单")

    print("--- 任务行：状态 / 剩余天数 ---")
    for r in range(2, 8):
        print(r, ws.Cells(r, 7).Value, "|", ws.Cells(r, 9).Value)

    print("--- 统计区 ---")
    for r in range(10, 17):
        print(ws.Cells(r, 2).Value, "=", ws.Cells(r, 3).Value)

    ws2 = wb.Worksheets("周报汇总")
    print("--- 周报完成率 ---")
    for r in range(2, 5):
        print(r, ws2.Cells(r, 3).Value, ws2.Cells(r, 4).Value, "->", ws2.Cells(r, 5).Value)

    # 找出所有错误值
    errs = 0
    for sh in wb.Worksheets:
        used = sh.UsedRange
        for row in used.Value:
            if not isinstance(row, tuple):
                row = (row,)
            for v in row:
                if isinstance(v, int) and v < 0 and str(v).startswith("-2146826"):
                    errs += 1
                elif isinstance(v, str) and v.startswith("#"):
                    errs += 1
                    print("ERR CELL:", sh.Name, v)
    print("ERROR_CELLS", errs)

    wb.Save()
    wb.Close(SaveChanges=False)
finally:
    app.Quit()
print("OK")
