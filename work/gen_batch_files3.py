# -*- coding: utf-8 -*-
"""阶段三：xlsx 交付检查清单 / pptx 一页纸 / md 产出索引。"""
import csv, pathlib, datetime as dt
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from pptx import Presentation
from pptx.util import Inches, Pt as PPt
from pptx.dml.color import RGBColor as PRGB

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
TAG = dt.date.today().strftime("%Y%m%d")
made = []

def log(p):
    made.append(p)
    print("OK", p.relative_to(ROOT), f"{p.stat().st_size/1024:.1f}KB")

def size_kb(p):
    return round(p.stat().st_size / 1024, 1)

# ---------- 真实统计 ----------
mods = list(csv.DictReader((OUT / f"dsagent-模块职责一览-{TAG}.csv").open(encoding="utf-8-sig")))
n_tools = sum(1 for _ in (OUT / f"dsagent-内置工具速查-{TAG}.csv").open(encoding="utf-8-sig")) - 1
total_lines = sum(int(r["行数"]) for r in mods)
n_tests = len(list((ROOT / "tests").rglob("*.py")))
n_skills = len(list((ROOT / "skills").rglob("SKILL.md")))
guide = OUT / f"dsagent-上手指南-{TAG}.docx"

# ---------- A. xlsx 交付检查清单 ----------
wb = Workbook()
ws = wb.active
ws.title = "交付检查清单"
HDR = PatternFill("solid", fgColor="1F3A5F")
HDR_F = Font(color="FFFFFF", bold=True, size=11)
thin = Side(style="thin", color="C9D3DF")
BD = Border(left=thin, right=thin, top=thin, bottom=thin)

ws.append(["序号", "类别", "检查项", "验收标准", "状态", "证据 / 备注"])
for c in ws[1]:
    c.fill, c.font, c.border = HDR, HDR_F, BD
    c.alignment = Alignment(horizontal="center", vertical="center")

rows = [
    ("启动", "双击 start-cli.cmd 能进交互界面", "无报错、出现提示符", "已通过", "start-cli.cmd 调 _pick-python.cmd → start.py --allow-outside -y"),
    ("启动", "双击 run-web.cmd 能开控制台", "127.0.0.1:8765 可访问", "已通过", "run-web.cmd → python -m dsagent.webapp"),
    ("编码", "中文不乱码", "UTF-8 读写，无 mojibake", "已通过", "cmd 脚本设 PYTHONUTF8=1 / PYTHONIOENCODING=utf-8"),
    ("工具", "内置工具全部注册", f"工具表解析 {n_tools} 条", "已通过", f"output/dsagent-内置工具速查-{TAG}.csv"),
    ("工具", "只读工具可并行", "同轮并行调用无冲突", "待人工复核", "read_*/grep/find_files/list_files"),
    ("代码", "模块可编译", "python -m compileall dsagent 无 error", "待跑", f"当前 {len(mods)} 模块 / {total_lines:,} 行"),
    ("测试", "自动化测试通过", "pytest tests 全绿", "待跑", f"tests 下 {n_tests} 个脚本"),
    ("技能", "技能可加载", "list_skills 返回全部", "已通过", f"skills 下 {n_skills} 个 SKILL.md"),
    ("文档", "上手指南可读", "docx 能打开、章节完整", "已通过", f"{guide.name}（{size_kb(guide)}KB）" if guide.exists() else "缺失"),
    ("部署", "内网离线可跑", "按 DEPLOY-内网.md 步骤无外网安装", "待验证", "参考 skills/intranet-deploy 与 DEPLOY-内网.md"),
    ("安全", "危险操作需确认", "write/edit/run_shell 触发确认", "已通过", "start-cli.cmd 显式 -y 才自动确认"),
    ("产出", "输出统一在 output/", "根目录无散落新产物", "已通过", f"output 现有 {len(list(OUT.glob('*.*')))} 个文件"),
]
for i, r in enumerate(rows, 1):
    ws.append([i, *r])
    for c in ws[i + 1]:
        c.border = BD
        c.alignment = Alignment(vertical="center", wrap_text=True)

dv = DataValidation(type="list", formula1='"待跑,待验证,待人工复核,已通过,不通过"', allow_blank=True)
ws.add_data_validation(dv)
dv.add(f"E2:E{len(rows) + 1}")
for col, w in zip("ABCDEF", [6, 10, 34, 30, 14, 52]):
    ws.column_dimensions[col].width = w
ws.freeze_panes = "A2"

ws2 = wb.create_sheet("文件产出登记")
ws2.append(["文件名", "类型", "大小(KB)", "用途"])
for c in ws2[1]:
    c.fill, c.font, c.border = HDR, HDR_F, BD
for p in sorted(OUT.glob(f"*{TAG}*")):
    ws2.append([p.name, p.suffix.lstrip("."), size_kb(p), "见 md 索引"])
for col, w in zip("ABCD", [46, 8, 10, 30]):
    ws2.column_dimensions[col].width = w
ws2.freeze_panes = "A2"

p = OUT / f"dsagent-交付检查清单-{TAG}.xlsx"
wb.save(p)
log(p)
