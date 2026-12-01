# -*- coding: utf-8 -*-
"""生成《dsagent 项目速览》docx，落到 output/。"""
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from pathlib import Path

OUT = Path("output/dsagent-项目速览-20261201.docx")

doc = Document()

# 默认字体
style = doc.styles["Normal"]
style.font.name = "微软雅黑"
style.font.size = Pt(10.5)
style.element.rPr.rFonts.set(
    __import__("docx").oxml.ns.qn("w:eastAsia"), "微软雅黑"
)


def h(text, level=1):
    p = doc.add_heading(text, level=level)
    for r in p.runs:
        r.font.name = "微软雅黑"
        r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
    return p


def p(text, bold=False):
    para = doc.add_paragraph()
    run = para.add_run(text)
    run.bold = bold
    return para


def bullet(text):
    return doc.add_paragraph(text, style="List Bullet")


def table(headers, rows):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Light Grid Accent 1"
    for i, v in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.text = v
        for r in cell.paragraphs[0].runs:
            r.bold = True
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = str(v)
    return t


# ---------- 封面 ----------
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = title.add_run("dsagent 项目速览")
r.bold = True
r.font.size = Pt(26)
r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)

sub = doc.add_paragraph()
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
rs = sub.add_run("本机命令行 Agent · 结构与使用手册")
rs.font.size = Pt(12)
rs.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

meta = doc.add_paragraph()
meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
meta.add_run("工作目录：E:\\deepseek_harsee\\deepseek_agent\n生成时间：2026-12-01 10:25").font.size = Pt(9)

doc.add_page_break()

# ---------- 1 概览 ----------
h("一、这是什么", 1)
p("dsagent 是跑在本机的命令行 Agent：能读写文件、执行命令、解析 PDF 与 Office 文档、"
  "联网查资料，并把长任务拆成步骤自己跑完。它的价值不是聊天，是把事情落地成文件。")
p("运行环境：Windows 11 / PowerShell / Python 3.12.13。", bold=False)

h("二、目录结构", 1)
table(
    ["目录 / 文件", "作用"],
    [
        ["dsagent/", "核心代码：工具集(tools.py)、主循环(loop.py)、Web 服务(webui.py / webapp.py)、上下文与压缩(context.py / compact.py)、审计(audit.py) 等 28 项"],
        ["skills/", "可加载技能：内网部署、本体设计、PDF 观点抽取、汇报撰写"],
        ["tests/", "41 个测试文件"],
        ["output/", "所有产出统一落地目录（项目约定）"],
        ["work/", "工作中间产物"],
        ["demo/ examples/", "示例与演示"],
        ["README.md", "完整使用说明（约 45KB）"],
        ["AGENTS.md", "长期记忆：每次会话自动读入的约定与偏好"],
        ["DEPLOY-内网.md", "内网离线部署指南"],
        ["requirements.txt", "Python 依赖"],
    ],
)

h("三、怎么启动", 1)
p("直接双击或命令行调用下面的脚本（均在项目根目录）：")
table(
    ["脚本", "用途"],
    [
        ["start-cli.cmd", "启动命令行交互模式"],
        ["start-cli-full.cmd", "命令行全量模式"],
        ["start-cli-outside.cmd", "脱离项目环境启动 CLI"],
        ["run-web.cmd", "启动 Web 控制台"],
        ["setup.cmd", "环境初始化"],
        ["bind-python.cmd / _pick-python.cmd", "绑定 / 选择 Python 解释器"],
        ["start.py", "Python 入口"],
    ],
)

h("四、可用技能", 1)
p("任务匹配某个技能时，Agent 会先读完说明书再动手；技能里的步骤与红线优先于默认习惯。")
table(
    ["技能", "适用场景"],
    [
        ["intranet-deploy", "内网 / 离线环境检查清单：装环境、跑离线包、排查“装不上、跑不起来”"],
        ["ontology-design", "设计或校验本体（实体/关系/属性/约束），产出 NebulaGraph schema 草案"],
        ["pdf-opinion-extract", "从基金观点类 PDF 抽取结构化观点，输出可入库 JSON"],
        ["report-writing", "把技术进展整理成给领导 / 评审的汇报材料（结论先行、对比、风险、下一步）"],
    ],
)

h("五、几条关键约定", 1)
bullet("所有输出文件统一放 output/ 目录，不散落在工作目录各处。")
bullet("处理文档要省 token：先脚本定位锚点再局部替换，只取结构计数与命中段落，不整篇搬运。")
bullet("改完必须验证：写代码要跑，改文件要复读确认；没验证就明确说没验证。")
bullet("长期有效的偏好写进 AGENTS.md，下次会话自动生效。")

h("六、边界与风险", 1)
bullet("能读到的才说，读不到就明说——不编造文件内容或命令输出。")
bullet("同一个做法失败两次就换路子，或者直接问人。")
bullet("涉及删除、覆盖、外发等不可逆操作，动手前会先确认。")

doc.save(OUT)
print("SAVED", OUT.resolve())
print("PARAGRAPHS", len(doc.paragraphs))
