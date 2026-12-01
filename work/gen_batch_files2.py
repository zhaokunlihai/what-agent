# -*- coding: utf-8 -*-
"""阶段二：生成 docx 上手指南 / xlsx 检查清单 / pptx 一页纸 / md 索引。"""
import csv, pathlib, datetime as dt
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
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

# 统计真实数据
mods = list(csv.DictReader((OUT / f"dsagent-模块职责一览-{TAG}.csv").open(encoding="utf-8-sig")))
mods.sort(key=lambda r: -int(r["行数"]))
total_lines = sum(int(r["行数"]) for r in mods)
n_tests = len(list((ROOT / "tests").rglob("*.py")))
n_skills = len(list((ROOT / "skills").rglob("SKILL.md")))
n_out = len(list(OUT.glob("*.*")))
n_tools = sum(1 for _ in (OUT / f"dsagent-内置工具速查-{TAG}.csv").open(encoding="utf-8-sig")) - 1
top5 = "、".join(f"{r['模块']}({r['行数']}行)" for r in mods[:5])

# ---------- A. docx 上手指南 ----------
doc = Document()
st = doc.styles["Normal"]
st.font.name = "微软雅黑"
st.font.size = Pt(10.5)
st.element.rPr.rFonts.set(__import__("docx").oxml.ns.qn("w:eastAsia"), "微软雅黑")

def h(txt, lvl=1):
    p = doc.add_heading(txt, level=lvl)
    for r in p.runs:
        r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
    return p

t = doc.add_heading(f"dsagent 上手指南（{TAG}）", 0)
t.alignment = WD_ALIGN_PARAGRAPH.CENTER

h("一、这是什么", 1)
doc.add_paragraph("dsagent 是跑在本机的命令行编码 Agent：会读环境、会记长期约定（AGENTS.md）、失败会换招、上下文会自动压缩。"
                  "主要入口是命令行（start-cli.cmd）和网页控制台（run-web.cmd），所有产出统一落在 output/。")
doc.add_paragraph(f"当前代码规模：dsagent 包 {len(mods)} 个模块 / {total_lines:,} 行；内置工具 {n_tools} 个；"
                  f"技能 {n_skills} 个；tests 下 {n_tests} 个测试脚本；output 现有 {n_out} 个文件。"
                  "（数据由 work/gen_batch_files.py 实时统计，非手工填写）")

h("二、三种启动方式", 1)
doc.add_paragraph("1) 命令行（完全放开权限、自动确认）：双击 start-cli.cmd，等价于 start.py --allow-outside -y", style="List Bullet")
doc.add_paragraph("2) 网页控制台：双击 run-web.cmd，浏览器打开 http://127.0.0.1:8765", style="List Bullet")
doc.add_paragraph("3) 直接 python：python start.py [--allow-outside] [-y] / python -m dsagent.webapp", style="List Bullet")
doc.add_paragraph("说明：start-cli.cmd / run-web.cmd 会先调 _pick-python.cmd 找解释器，找不到时自动调 bind-python.cmd 绑定本机 Python；"
                  "两个脚本都设了 PYTHONUTF8=1 与 PYTHONIOENCODING=utf-8，避免 Windows 中文乱码。")

h("三、目录速查", 1)
tb = doc.add_table(rows=1, cols=2)
tb.style = "Light Grid Accent 1"
tb.rows[0].cells[0].text = "目录"
tb.rows[0].cells[1].text = "用途"
for a, b in [
    ("dsagent/", "Agent 内核：工具、循环、上下文压缩、PDF/Office/图片读取、自检、Web UI"),
    ("skills/", f"{n_skills} 个技能说明书（内网部署、本体设计、PDF 观点抽取、汇报写作）"),
    ("tests/", f"{n_tests} 个测试脚本，覆盖工具、循环、PDF、Web、压测"),
    ("work/", "过程脚本（生成报告、图表、批量文件的临时脚本）"),
    ("output/", "唯一产出目录：报告 / PPT / Excel / 清单，按 名称-日期 命名"),
    ("docs/", "设计与部署文档"),
]:
    c = tb.add_row().cells
    c[0].text = a
    c[1].text = b

h("四、先熟这几个工具", 1)
doc.add_paragraph("只读并行、写入确认、大文件分段读，是这个 Agent 的三条基本节奏：", style="List Bullet")
doc.add_paragraph("read_pdf 先 mode=outline 看每页字数/图片数，再定向读页；扫描页会自动渲染成图片。", style="List Bullet")
doc.add_paragraph("read_office 默认 outline（页标题/表头/行数），确认要看内容再用 mode=full。", style="List Bullet")
doc.add_paragraph("run_shell 在 Windows 上是 PowerShell：不要用 &&，不要全盘 -Recurse，找文件用 find_files。", style="List Bullet")

h("五、常见坑", 1)
doc.add_paragraph("PowerShell heredoc 不可靠：脚本一律先 write_file 落到文件再 python 执行（本项目已按此约定）。")
doc.add_paragraph("中文乱码：读写文件显式指定 encoding='utf-8'；CSV 给 Excel 看用 utf-8-sig。")
doc.add_paragraph("内网离线：先读 skills/intranet-deploy 与 DEPLOY-内网.md，模型窗口要按实际填 .env 的上下文长度。")

h("六、模块规模 Top5", 1)
doc.add_paragraph(top5 + "。完整清单见 output/ 下同名 CSV（模块 / 行数 / 说明）。")

p = OUT / f"dsagent-上手指南-{TAG}.docx"
doc.save(p)
log(p)
