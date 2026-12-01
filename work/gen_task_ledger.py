# -*- coding: utf-8 -*-
"""生成《工作任务台账》xlsx 模板，落到 output/。

特点：3 个 sheet + 下拉验证 + 条件格式 + 公式，直接可用不用改。
"""
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.utils import get_column_letter

OUT = Path("output/工作任务台账模板-20261201.xlsx")

HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
HEAD_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="微软雅黑", size=10)
THIN = Side(style="thin", color="D0D7E2")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center")
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)

wb = Workbook()
today = date(2026, 12, 1)

# ==================== Sheet1 任务清单 ====================
ws = wb.active
ws.title = "任务清单"

headers = ["编号", "任务名称", "负责人", "优先级", "开始日期", "截止日期",
           "状态", "进度%", "剩余天数", "备注"]
widths = [8, 38, 10, 9, 12, 12, 11, 9, 10, 28]
for i, (h, w) in enumerate(zip(headers, widths), start=1):
    c = ws.cell(row=1, column=i, value=h)
    c.fill, c.font, c.alignment, c.border = HEAD_FILL, HEAD_FONT, CENTER, BORDER
    ws.column_dimensions[get_column_letter(i)].width = w
ws.row_dimensions[1].height = 24
ws.freeze_panes = "A2"

rows = [
    ["T-001", "dsagent 项目速览文档交付（docx）", "本人", "高",
     today - timedelta(days=2), today + timedelta(days=1), "进行中", 80, "", "已生成并校验"],
    ["T-002", "工作任务台账模板（xlsx）", "本人", "高",
     today, today + timedelta(days=2), "进行中", 40, "", "本文件"],
    ["T-003", "Web 控制台布局回归检查", "本人", "中",
     today - timedelta(days=5), today - timedelta(days=3), "已完成", 100, "", "layout-fixed 已复检"],
    ["T-004", "压测数据准备（pdf/xlsx 样本）", "本人", "中",
     today - timedelta(days=6), today - timedelta(days=4), "已完成", 100, "", "stress 样本已就绪"],
    ["T-005", "内网离线部署清单复核", "待指派", "高",
     today + timedelta(days=1), today + timedelta(days=6), "未开始", 0, "", "需确认内网包版本"],
    ["T-006", "审计日志 audit.jsonl 归档策略", "待指派", "低",
     today + timedelta(days=3), today + timedelta(days=12), "未开始", 0, "", "考虑按周切分"],
]

for r, row in enumerate(rows, start=2):
    for i, v in enumerate(row, start=1):
        c = ws.cell(row=r, column=i, value=v)
        c.font, c.border = BODY_FONT, BORDER
        c.alignment = CENTER if i in (1, 3, 4, 5, 6, 7, 8, 9) else LEFT
        if i in (5, 6):
            c.number_format = "yyyy-mm-dd"
    # 剩余天数 = 截止日期 - 今天
    ws.cell(row=r, column=9,
            value=f'=IF($G{r}="已完成","—",F{r}-TODAY())')
    ws.cell(row=r, column=9).alignment = CENTER
    ws.cell(row=r, column=8).number_format = '0"%"'
ws.row_dimensions[2].height = 30

last = len(rows) + 1

# 下拉：优先级 / 状态
dv_p = DataValidation(type="list", formula1='"高,中,低"', allow_blank=True)
dv_s = DataValidation(type="list",
                     formula1='"未开始,进行中,已完成,已挂起"', allow_blank=True)
ws.add_data_validation(dv_p)
ws.add_data_validation(dv_s)
dv_p.add(f"D2:D{last + 50}")
dv_s.add(f"G2:G{last + 50}")

# 条件格式：完成绿、超期红、进行中黄
ws.conditional_formatting.add(
    f"G2:G{last}", CellIsRule(operator="equal", formula=['"已完成"'],
                              fill=PatternFill("solid", fgColor="D6EFDA")))
ws.conditional_formatting.add(
    f"G2:G{last}", CellIsRule(operator="equal", formula=['"进行中"'],
                              fill=PatternFill("solid", fgColor="FFF2CC")))
ws.conditional_formatting.add(
    f"A2:J{last}",
    FormulaRule(formula=[f'AND($G2<>"已完成",$F2<TODAY())'],
                fill=PatternFill("solid", fgColor="FFD9D9"), stopIfTrue=False))

# 统计区
stat_row = last + 2
ws.cell(row=stat_row, column=2, value="统计").font = Font(name="微软雅黑", size=11, bold=True)
stats = [
    ("任务总数", f"=COUNTA(A2:A{last + 50})"),
    ("已完成", f'=COUNTIF(G2:G{last + 50},"已完成")'),
    ("进行中", f'=COUNTIF(G2:G{last + 50},"进行中")'),
    ("未开始", f'=COUNTIF(G2:G{last + 50},"未开始")'),
    ("整体完成率", f'=IFERROR(COUNTIF(G2:G{last + 50},"已完成")/COUNTA(A2:A{last + 50}),0)'),
    ("平均进度", f"=IFERROR(AVERAGE(H2:H{last + 50}),0)"),
    ("已超期未完成", f'=SUMPRODUCT((G2:G{last + 50}<>"已完成")*(F2:F{last + 50}<TODAY())*(A2:A{last + 50}<>""))'),
]
for i, (k, v) in enumerate(stats):
    r = stat_row + 1 + i
    ws.cell(row=r, column=2, value=k).font = BODY_FONT
    c = ws.cell(row=r, column=3, value=v)
    c.font = Font(name="微软雅黑", size=10, bold=True)
    c.alignment = CENTER
    if "完成率" in k or "平均进度" in k:
        c.number_format = "0.0%"

# ==================== Sheet2 周报汇总 ====================
ws2 = wb.create_sheet("周报汇总")
h2 = ["周次", "时间范围", "计划任务数", "完成数", "完成率", "本周要点"]
for i, (h, w) in enumerate(zip(h2, [10, 24, 12, 10, 10, 46]), start=1):
    c = ws2.cell(row=1, column=i, value=h)
    c.fill, c.font, c.alignment, c.border = HEAD_FILL, HEAD_FONT, CENTER, BORDER
    ws2.column_dimensions[get_column_letter(i)].width = w
ws2.row_dimensions[1].height = 24
ws2.freeze_panes = "A2"

weeks = [
    ["W47", "11-16 ~ 11-22", 5, 5, "文档链路与压测样本打通"],
    ["W48", "11-23 ~ 11-29", 4, 3, "Web 布局问题定位并修复"],
    ["W49", "11-30 ~ 12-06", 6, 0, "文档交付 + 台账模板 + 部署复核（进行中）"],
]
for r, row in enumerate(weeks, start=2):
    for i, v in enumerate(row[:5] + [""], start=1):
        c = ws2.cell(row=r, column=i, value=v if v != "" else None)
        c.font, c.border = BODY_FONT, BORDER
        c.alignment = LEFT if i in (2, 6) else CENTER
    ws2.cell(row=r, column=5, value=f"=IFERROR(D{r}/C{r},0)").number_format = "0%"
    ws2.cell(row=r, column=5).alignment = CENTER
    ws2.cell(row=r, column=6, value=row[4]).font = BODY_FONT
    ws2.cell(row=r, column=6).alignment = LEFT
ws2.row_dimensions[2].height = 22

# ==================== Sheet3 使用说明 ====================
ws3 = wb.create_sheet("使用说明")
ws3.column_dimensions["A"].width = 4
ws3.column_dimensions["B"].width = 100

ws3["B1"] = "工作任务台账 · 使用说明"
ws3["B1"].font = Font(name="微软雅黑", size=14, bold=True, color="1F3A5F")

tips = [
    ("1. 怎么加任务", "在「任务清单」第 " + str(last + 1) + " 行往下直接填写；编号、备注可省，其余建议填全，"
                    "下拉与条件格式已预置到第 " + str(last + 50) + " 行。"),
    ("2. 颜色含义", "状态=已完成 显示浅绿；状态=进行中 显示浅黄；"
                 "截止日期已过但未完成 整行标红（超期预警）。"),
    ("3. 剩余天数", "自动计算，公式为 截止日期 - 今天；状态为「已完成」时显示 —，不再提示。"),
    ("4. 进度填写", "只填数字（0-100），单元格已是百分比格式，不要自己加 % 号。"),
    ("5. 统计区", "在表格下方，自动汇总任务总数、各状态数量、整体完成率、平均进度、超期数。"),
    ("6. 周报汇总", "每周补一行：计划数、完成数由你填，完成率自动算；「本周要点」写一句话结论。"),
    ("7. 日期", "开始日期 / 截止日期必须是真正的日期值（2026-12-01 这种），写成文本会算不出剩余天数。"),
    ("8. 打印", "选中数据区 → 页面布局 → 打印区域；建议横向、缩放到 1 页宽。"),
]
r = 3
for k, v in tips:
    ws3.cell(row=r, column=2, value=k).font = Font(name="微软雅黑", size=10, bold=True)
    ws3.cell(row=r, column=2).alignment = Alignment(vertical="center")
    ws3.cell(row=r + 1, column=2, value=v).font = BODY_FONT
    ws3.cell(row=r + 1, column=2).alignment = Alignment(wrap_text=True, vertical="top")
    ws3.row_dimensions[r + 1].height = 32 if len(v) < 60 else 46
    r += 3

wb.save(OUT)
print("SAVED", OUT.resolve())
print("SHEETS", wb.sheetnames)
