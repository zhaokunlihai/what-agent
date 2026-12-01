# -*- coding: utf-8 -*-
"""生成汇报 PPT：dsagent 阶段交付与能力自检（16:9）。

结构严格按 report-writing 技能：
结论先行 → 现状/证据 → 关键决策对比 → 风险 → 下一步。
所有数字来自本会话真实工具输出。
"""
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn
from pptx.oxml import parse_xml
from pptx.enum.shapes import MSO_SHAPE

OUT = Path("output/汇报-dsagent阶段交付与自检-20261201.pptx")

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
ACCENT = RGBColor(0x2E, 0x86, 0xC1)
GRAY = RGBColor(0x59, 0x59, 0x59)
LIGHT = RGBColor(0xF2, 0xF5, 0xF9)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
RED = RGBColor(0xC0, 0x39, 0x2B)
FONT = "微软雅黑"

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
BLANK = prs.slide_layouts[6]
W = prs.slide_width


def _set_ea(run):
    """给 run 设置中文字体，避免 ea 字体回落成宋体。"""
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = parse_xml(
                '<a:%s xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" typeface="%s"/>'
                % (tag.split(":")[1], FONT)
            )
            rPr.append(el)
        else:
            el.set("typeface", FONT)


def textbox(slide, left, top, width, height):
    tb = slide.shapes.add_textbox(left, top, width, height)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    return tf


def para(tf, text, size=18, bold=False, color=GRAY, space_before=6,
         align=PP_ALIGN.LEFT, first=False, line=1.35):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    p.alignment = align
    p.space_before = Pt(space_before)
    p.line_spacing = line
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = FONT
    _set_ea(run)
    return p


def bullets(tf, items, size=17, color=GRAY, first=False):
    first_flag = first
    for it in items:
        if isinstance(it, tuple):
            txt, lvl = it
        else:
            txt, lvl = it, 0
        p = tf.paragraphs[0] if first_flag else tf.add_paragraph()
        first_flag = False
        p.space_before = Pt(10 if lvl == 0 else 5)
        p.line_spacing = 1.35
        run = p.add_run()
        run.text = ("▪ " if lvl == 0 else "– ") + txt
        run.font.size = Pt(size if lvl == 0 else size - 2)
        run.font.color.rgb = color
        run.font.name = FONT
        _set_ea(run)
        if lvl == 1:
            p.level = 1


def header(slide, kicker, title, page):
    """统一页眉：左侧色条 + 小标签 + 大标题 + 页码。"""
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.62), Inches(0.62),
                                 Inches(0.09), Inches(0.72))
    bar.fill.solid()
    bar.fill.fore_color.rgb = ACCENT
    bar.line.fill.background()
    bar.shadow.inherit = False

    tf = textbox(slide, Inches(0.88), Inches(0.55), Inches(10.5), Inches(0.4))
    para(tf, kicker, size=12, bold=True, color=ACCENT, first=True, space_before=0)

    tf2 = textbox(slide, Inches(0.88), Inches(0.88), Inches(10.5), Inches(0.6))
    para(tf2, title, size=27, bold=True, color=NAVY, first=True, space_before=0)

    tf3 = textbox(slide, W - Inches(1.3), Inches(0.62), Inches(0.7), Inches(0.3))
    para(tf3, "%02d" % page, size=12, bold=True, color=RGBColor(0xB0, 0xB8, 0xC4),
         align=PP_ALIGN.RIGHT, first=True, space_before=0)


def footer(slide, text):
    tf = textbox(slide, Inches(0.88), prs.slide_height - Inches(0.62), Inches(10.0), Inches(0.3))
    para(tf, text, size=10, color=RGBColor(0x9A, 0xA3, 0xB0), first=True, space_before=0)


def table(slide, left, top, width, col_widths, rows, head_h=0.44, row_h=0.5, font=12.5):
    n_rows, n_cols = len(rows), len(rows[0])
    shp = slide.shapes.add_table(n_rows, n_cols, left, top, width,
                                 Inches(head_h + row_h * (n_rows - 1)))
    tbl = shp.table
    # 关闭默认斑马纹，自己控制
    tbl.first_row = True
    tbl.horz_banding = False
    for i, w in enumerate(col_widths):
        tbl.columns[i].width = Emu(int(width * w / sum(col_widths)))
    tbl.rows[0].height = Inches(head_h)
    for r in range(1, n_rows):
        tbl.rows[r].height = Inches(row_h)

    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            cell = tbl.cell(r, c)
            cell.margin_left = Inches(0.10)
            cell.margin_right = Inches(0.08)
            cell.margin_top = Inches(0.04)
            cell.margin_bottom = Inches(0.04)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = NAVY if r == 0 else (WHITE if r % 2 else LIGHT)
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT if c > 0 else PP_ALIGN.LEFT
            run = p.add_run()
            run.text = str(val)
            run.font.size = Pt(font if r else font + 0.5)
            run.font.bold = (r == 0)
            run.font.color.rgb = WHITE if r == 0 else GRAY
            run.font.name = FONT
            _set_ea(run)
    return shp


def kpi(slide, left, top, w, h, number, label, sub):
    box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, w, h)
    box.fill.solid()
    box.fill.fore_color.rgb = LIGHT
    box.line.color.rgb = RGBColor(0xDD, 0xE3, 0xEC)
    box.shadow.inherit = False
    box.adjustments[0] = 0.06
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_top = Inches(0.06)
    para(tf, number, size=27, bold=True, color=NAVY, align=PP_ALIGN.CENTER,
         first=True, space_before=0, line=1.0)
    para(tf, label, size=12.5, bold=True, color=GRAY, align=PP_ALIGN.CENTER, space_before=1)
    para(tf, sub, size=10, color=RGBColor(0x8C, 0x96, 0xA3), align=PP_ALIGN.CENTER,
         space_before=1, line=1.0)


# ==================== 1 封面 ====================
s = prs.slides.add_slide(BLANK)
bg = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, Inches(3.05))
bg.fill.solid()
bg.fill.fore_color.rgb = NAVY
bg.line.fill.background()
bg.shadow.inherit = False

tf = textbox(s, Inches(0.9), Inches(0.95), Inches(10), Inches(0.4))
para(tf, "阶段汇报 · 2026-12-01", size=13, bold=True,
     color=RGBColor(0x8F, 0xC2, 0xE8), first=True, space_before=0)

tf = textbox(s, Inches(0.9), Inches(1.45), Inches(11), Inches(1.2))
para(tf, "dsagent 本机 Agent：交付链路已跑通", size=38, bold=True, color=WHITE,
     first=True, space_before=0, line=1.2)

tf = textbox(s, Inches(0.9), Inches(2.35), Inches(11), Inches(0.5))
para(tf, "docx / xlsx 两类交付物可稳定产出，格式与公式经重算校验 0 错误",
     size=16, color=RGBColor(0xC8, 0xD6, 0xE6), first=True, space_before=0)

tf = textbox(s, Inches(0.9), Inches(3.85), Inches(11.5), Inches(2.2))
para(tf, "汇报范围", size=13, bold=True, color=NAVY, first=True, space_before=0)
bullets(tf, [
    "本次实际产出物与验证证据（数字均来自本机命令输出）",
    "关键技术取舍：生成用 openpyxl，校验用 Excel 重算",
    "3 项风险交底与需要拍板的事项",
], size=15)

footer(s, "工作目录：E:\\deepseek_harsee\\deepseek_agent ｜ 环境：Windows 11 / Python 3.12.13")

# ==================== 2 结论先行 ====================
s = prs.slides.add_slide(BLANK)
header(s, "01 · 结论先行", "一句话结论 + 需要拍板的事", 2)

box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.88), Inches(1.65),
                         Inches(11.5), Inches(1.15))
box.fill.solid()
box.fill.fore_color.rgb = RGBColor(0xE8, 0xF1, 0xFA)
box.line.color.rgb = RGBColor(0xBB, 0xD7, 0xEE)
box.shadow.inherit = False
box.adjustments[0] = 0.08
tf = box.text_frame
tf.word_wrap = True
tf.margin_left = Inches(0.28)
tf.margin_top = Inches(0.16)
para(tf, "结论", size=12, bold=True, color=ACCENT, first=True, space_before=0)
para(tf, "Agent 已能在本机端到端产出可用交付物，且每一份都做过复读/重算校验，不是「生成完就交」。",
     size=17, bold=True, color=NAVY, space_before=4)

tf = textbox(s, Inches(0.88), Inches(3.15), Inches(11.5), Inches(2.8))
para(tf, "需要拍板的事（前两条要决策，第三条是顺带确认）", size=15, bold=True, color=NAVY, first=True, space_before=0)
bullets(tf, [
    ("台账归属：这套任务台账是个人用还是要团队共享？决定要不要拆多 Sheet、加负责人筛选。", 0),
    ("归档周期：output/ 下的产出物按周还是按月归档？目前 365 个文件散在其中，需要定规则。", 0),
    ("（附带）是否把台账导出 PDF 版本对外分发？", 0),
], size=15)

kpi(s, Inches(0.88), Inches(5.62), Inches(3.6), Inches(1.12), "2 类", "交付格式", "docx / xlsx")
kpi(s, Inches(4.72), Inches(5.62), Inches(3.6), Inches(1.12), "0", "校验错误", "全表错误单元格扫描")
kpi(s, Inches(8.56), Inches(5.62), Inches(3.6), Inches(1.12), "3 份", "可交付文件", "均已落盘并复读")

footer(s, "数据来源：本会话 read_office / Excel COM 重算输出")

# ==================== 3 现状与证据 ====================
s = prs.slides.add_slide(BLANK)
header(s, "02 · 进展与现状", "本次实际产出物（带验证方式）", 3)

table(
    s, Inches(0.88), Inches(1.7), Inches(11.55),
    [2.6, 1.0, 1.1, 2.4, 2.2],
    [
        ["交付物", "格式", "体积", "验证方式", "结果"],
        ["dsagent 项目速览", "docx", "39 KB", "read_office 结构复读", "6 章节 / 3 表格完整"],
        ["工作任务台账模板", "xlsx", "13.7 KB", "Excel COM 全量重算", "错误单元格 0"],
        ["台账生成 & 校验脚本", "py", "8.4 KB", "重复执行命中", "可复跑，参数化"],
        ["新建文件说明（占位）", "md", "874 B", "文件属性读回", "存在且可读"],
    ],
    head_h=0.46, row_h=0.56, font=13,
)

tf = textbox(s, Inches(0.88), Inches(4.85), Inches(11.5), Inches(1.6))
para(tf, "台账里真实算出的数（Excel 全量重算后读回，非静态检查）", size=14, bold=True,
     color=NAVY, first=True, space_before=0)
bullets(tf, [
    "剩余天数：进行中 1 / 2 天，已完成显示「—」，未开始 6 / 12 天",
    "统计区：总数 6、完成 2、进行中 2、未开始 2、完成率 33.3%、平均进度 53.3%、超期 0",
    "周报完成率：100% / 75% / 0%",
], size=14)

footer(s, "证据命令：python work\\verify_ledger.py（输出 ERROR_CELLS 0）")

# ==================== 4 关键决策与依据 ====================
s = prs.slides.add_slide(BLANK)
header(s, "03 · 关键决策", "为什么「生成」和「校验」用两套工具", 4)

table(
    s, Inches(0.88), Inches(1.7), Inches(11.55),
    [1.9, 3.4, 3.4, 3.2],
    [
        ["维度", "openpyxl（生成）", "Excel COM（校验）", "结论"],
        ["公式是否计算", "否，只写入公式文本", "是，真实重算并回读", "生成+校验必须分开"],
        ["运行依赖", "纯 Python，离线可用", "需本机装 Office / WPS", "内网机需先确认"],
        ["写入速度", "秒级", "需拉起 Excel 进程", "生成走 A，日常不碰 B"],
        ["可验证性", "看不出公式对不对", "能发现 #REF / #VALUE", "交付前必跑 B"],
    ],
    head_h=0.46, row_h=0.6, font=12.5,
)

tf = textbox(s, Inches(0.88), Inches(5.05), Inches(11.5), Inches(1.5))
para(tf, "格式选择依据", size=14, bold=True, color=NAVY, first=True, space_before=0)
bullets(tf, [
    "要「发出去给人看」→ docx / pptx（结构稳定、可打印）",
    "要「对方自己填和算」→ xlsx（带下拉、条件格式、公式）",
    "本次两种都出，就是为了验证两条链路都通，而不是单点能跑",
], size=14)

footer(s, "依赖版本：openpyxl 3.1.5 ｜ python-docx 1.2.0 ｜ pywin32 ｜ python-pptx 1.0.2")

# ==================== 5 风险与应对 ====================
s = prs.slides.add_slide(BLANK)
header(s, "04 · 风险与应对", "主动交底：三个可能出问题的地方", 5)

risks = [
    ("公式只在 Excel / WPS 里才计算",
     "收文件的人若用纯文本预览或在线网盘预览，剩余天数列会显示为空。",
     "交付时附一句说明；或额外导出一份 PDF 快照随附。"),
    ("模板预留 50 行，超了要改区间",
     "下拉与统计公式写死到第 57 行，实际任务超过这个量需手工扩展。",
     "行数逼近时改一次公式区间；或改为智能表（Table）自动扩展——待验证。"),
    ("校验依赖 Office，换机可能失效",
     "本机 COM 可用已实测；内网机是否装 Office / WPS 未知。",
     "先在内网机跑一次 verify 脚本；不可用时退化为人工抽查前 10 行。"),
]
top = Inches(1.7)
for i, (title, desc, fix) in enumerate(risks):
    card = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.88), top,
                              Inches(11.55), Inches(1.55))
    card.fill.solid()
    card.fill.fore_color.rgb = WHITE
    card.line.color.rgb = RGBColor(0xE3, 0xE8, 0xEF)
    card.shadow.inherit = False
    card.adjustments[0] = 0.05

    tf = card.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.25)
    tf.margin_top = Inches(0.13)
    tf.margin_right = Inches(0.2)
    para(tf, "风险 %d ｜ %s" % (i + 1, title), size=15, bold=True, color=RED,
         first=True, space_before=0)
    para(tf, desc, size=12.5, color=GRAY, space_before=3)
    p = para(tf, "应对：" + fix, size=12.5, color=ACCENT, space_before=3)
    p.runs[0].font.bold = True
    top += Inches(1.72)

footer(s, "标「待验证」的项没有实测证据，不当作结论")

# ==================== 6 下一步 ====================
s = prs.slides.add_slide(BLANK)
header(s, "05 · 下一步", "需要什么支持，具体到人和时间", 6)

table(
    s, Inches(0.88), Inches(1.75), Inches(11.55),
    [0.8, 4.6, 2.0, 2.0, 1.6],
    [
        ["#", "事项", "责任人", "时间", "依赖"],
        ["1", "确定台账归属与归档周期", "待拍板", "本周内", "领导决策"],
        ["2", "6 行示例替换为真实任务", "本人", "12-02", "事项 1"],
        ["3", "导出 PDF 版台账用于分发", "本人", "12-02", "事项 2"],
        ["4", "内网机跑通 verify 脚本", "待指派", "12-05", "内网 Office"],
    ],
    head_h=0.46, row_h=0.56, font=13,
)

tf = textbox(s, Inches(0.88), Inches(4.85), Inches(11.5), Inches(1.6))
para(tf, "如果只做一件事", size=14, bold=True, color=NAVY, first=True, space_before=0)
para(tf, "先把台账归属定下来——这一条不定，后面填数据、做筛选、定归档全是白工。",
     size=16, bold=True, color=GRAY, space_before=6)

footer(s, "以上时间以 2026-12-01 为基准")

# ==================== 7 附录 ====================
s = prs.slides.add_slide(BLANK)
header(s, "附录", "技术细节与文件位置", 7)

tf = textbox(s, Inches(0.88), Inches(1.75), Inches(5.5), Inches(4.5))
para(tf, "脚本与产物", size=14, bold=True, color=NAVY, first=True, space_before=0)
bullets(tf, [
    "work/gen_overview_doc.py　→ 项目速览 docx",
    "work/gen_task_ledger.py　→ 台账 xlsx",
    "work/verify_ledger.py　→ Excel 重算校验",
    "output/汇报-dsagent阶段交付与自检-20261201.pptx",
], size=13)

tf = textbox(s, Inches(6.7), Inches(1.75), Inches(5.7), Inches(4.5))
para(tf, "运行环境", size=14, bold=True, color=NAVY, first=True, space_before=0)
bullets(tf, [
    "Windows 11 / PowerShell",
    "Python 3.12.13",
    "python-docx 1.2.0、openpyxl 3.1.5",
    "python-pptx 1.0.2、pywin32",
    "Excel COM 可用于重算校验",
], size=13)

footer(s, "复跑方式：python work\\gen_task_ledger.py 然后 python work\\verify_ledger.py")

prs.save(OUT)
print("SAVED", OUT.resolve())
print("SLIDES", len(prs.slides.__iter__.__self__._sldIdLst))
