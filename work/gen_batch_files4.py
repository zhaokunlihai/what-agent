# -*- coding: utf-8 -*-
"""阶段四：pptx 三页速览 + md 产出索引。"""
import csv, pathlib, datetime as dt
from pptx import Presentation
from pptx.util import Inches, Pt as PPt, Emu
from pptx.dml.color import RGBColor as PRGB
from pptx.enum.text import PP_ALIGN

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
TAG = dt.date.today().strftime("%Y%m%d")
made = []
def log(p):
    made.append(p); print("OK", p.relative_to(ROOT), f"{p.stat().st_size/1024:.1f}KB")

mods = list(csv.DictReader((OUT / f"dsagent-模块职责一览-{TAG}.csv").open(encoding="utf-8-sig")))
n_tools = sum(1 for _ in (OUT / f"dsagent-内置工具速查-{TAG}.csv").open(encoding="utf-8-sig")) - 1
total_lines = sum(int(r["行数"]) for r in mods)
n_tests = len(list((ROOT / "tests").rglob("*.py")))
n_skills = len(list((ROOT / "skills").rglob("SKILL.md")))
n_out = len(list(OUT.glob("*.*")))

NAVY = PRGB(0x1F, 0x3A, 0x5F)
GREY = PRGB(0x5B, 0x6B, 0x7B)
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
blank = prs.slide_layouts[6]

def txt(slide, l, t, w, h, text, size=18, bold=False, color=NAVY, align=PP_ALIGN.LEFT):
    tb = slide.shapes.add_textbox(Inches(l), Inches(t), Inches(w), Inches(h))
    tf = tb.text_frame; tf.word_wrap = True
    p = tf.paragraphs[0]; p.alignment = align
    r = p.add_run(); r.text = text
    r.font.size = PPt(size); r.font.bold = bold; r.font.color.rgb = color
    r.font.name = "微软雅黑"
    return tb

# 1 封面
s = prs.slides.add_slide(blank)
bg = s.shapes.add_shape(1, 0, 0, prs.slide_width, prs.slide_height)
bg.fill.solid(); bg.fill.fore_color.rgb = NAVY; bg.line.fill.background()
txt(s, 0.9, 2.5, 11.5, 1.2, "dsagent 工作区速览", 44, True, PRGB(0xFF, 0xFF, 0xFF))
txt(s, 0.9, 3.7, 11.5, 0.8, "本机命令行 Agent · 能力 / 规模 / 交付检查", 20, False, PRGB(0xC9, 0xD8, 0xEA))
txt(s, 0.9, 5.4, 11.5, 0.6, f"{dt.date.today().isoformat()} · 数据由脚本实时统计", 14, False, PRGB(0x9F, 0xB4, 0xCC))

# 2 数字页
s = prs.slides.add_slide(blank)
txt(s, 0.7, 0.5, 12, 0.7, "一图看懂：规模与能力", 30, True)
cards = [
    ("模块", f"{len(mods)}", "dsagent/*.py"),
    ("代码行数", f"{total_lines:,}", "含工具/循环/UI"),
    ("内置工具", f"{n_tools}", "含读写/PDF/Office"),
    ("技能", f"{n_skills}", "SKILL.md"),
    ("测试脚本", f"{n_tests}", "tests/**/*.py"),
    ("output 文件", f"{n_out}", "统一产出目录"),
]
for i, (k, v, sub) in enumerate(cards):
    x = 0.7 + (i % 3) * 4.1
    y = 1.6 + (i // 3) * 2.6
    box = s.shapes.add_shape(1, Inches(x), Inches(y), Inches(3.8), Inches(2.2))
    box.fill.solid(); box.fill.fore_color.rgb = PRGB(0xF2, 0xF6, 0xFB); box.line.color.rgb = PRGB(0xD6, 0xE0, 0xEC)
    txt(s, x + 0.25, y + 0.2, 3.3, 0.5, k, 16, False, GREY)
    txt(s, x + 0.25, y + 0.7, 3.3, 0.9, v, 40, True)
    txt(s, x + 0.25, y + 1.65, 3.3, 0.4, sub, 12, False, GREY)

# 3 结论与下一步
s = prs.slides.add_slide(blank)
txt(s, 0.7, 0.5, 12, 0.7, "结论 · 风险 · 下一步", 30, True)
items = [
    ("已完成", "启动脚本、工具集（%d 个）、技能（%d 个）、统一 output 产出目录均已就位。" % (n_tools, n_skills)),
    ("待验证", "测试全绿（pytest tests）、compileall 全模块、内网离线部署三步，未在本轮跑完。"),
    ("风险", "start-cli.cmd 使用 --allow-outside -y（全盘读写 + 免确认），演示/生产建议改用默认权限模式。"),
    ("下一步", "跑一次 pytest + compileall 并把结果回填到交付检查清单 xlsx 的「状态」列。"),
]
for i, (k, v) in enumerate(items):
    y = 1.6 + i * 1.35
    tag = s.shapes.add_shape(1, Inches(0.8), Inches(y), Inches(1.5), Inches(0.6))
    tag.fill.solid(); tag.fill.fore_color.rgb = NAVY; tag.line.fill.background()
    tf = tag.text_frame; tf.paragraphs[0].alignment = PP_ALIGN.CENTER
    r = tf.paragraphs[0].add_run(); r.text = k
    r.font.size = PPt(16); r.font.bold = True; r.font.color.rgb = PRGB(0xFF, 0xFF, 0xFF); r.font.name = "微软雅黑"
    txt(s, 2.6, y + 0.05, 10, 0.9, v, 16, False, PRGB(0x33, 0x33, 0x33))

p = OUT / f"汇报-dsagent工作区速览-{TAG}.pptx"
prs.save(p)
log(p)

# ---------- md 索引 ----------
files = sorted([x for x in OUT.glob(f"*{TAG}*")], key=lambda x: x.name)
lines = [f"# 本批产出清单 · {TAG}", "",
         f"生成脚本：`work/gen_batch_files.py`、`work/gen_batch_files2.py`、`work/gen_batch_files3.py`、`work/gen_batch_files4.py`（均为一次跑完并校验）。",
         "所有内容基于项目真实文件解析（README 工具表、dsagent/*.py docstring、tests/skills 目录计数），无手工编造数字。", "",
         "| 文件 | 大小 | 用途 |", "|---|---|---|"]
USE = {
    "md": "速查/索引，直接看",
    "csv": "给 Excel / 脚本用",
    "docx": "给人读的上手文档",
    "xlsx": "交付检查 + 产出登记",
    "pptx": "3 页速览，可直接汇报",
    "pdf": "打印/发送版",
}
for f in files:
    lines.append(f"| `{f.name}` | {f.stat().st_size/1024:.1f}KB | {USE.get(f.suffix.lstrip('.'), '—')} |")
lines += ["", "## 怎么用", "1. 只想要一份说明：打开 `dsagent-上手指南-*.docx`。",
          "2. 只想查某个工具怎么调：`dsagent-内置工具速查-*.md`。",
          "3. 要交接/验收：`dsagent-交付检查清单-*.xlsx`，把待跑项状态补上即完成。",
          "4. 要汇报：`汇报-dsagent工作区速览-*.pptx`，3 页。"]
p = OUT / f"本批产出清单-{TAG}.md"
p.write_text("\n".join(lines) + "\n", encoding="utf-8")
log(p)
print("TOTAL_FILES", len(files))
