# -*- coding: utf-8 -*-
"""v32: rebuild chapter 14 as four-channel comparison (优势/劣势/场景/融合)."""
import re
import sys
import traceback

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, Cm, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx"
IMG = r"E:\deepseek_harsee\deepseek_agent\work\media\image12.png"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v32_20261123.docx"
FONT = "微软雅黑"

TBLPR_AFTER_LAYOUT = ("w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
TBLPR_AFTER_CELLMAR = ("w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
TCPR_AFTER_SHD = ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign",
                  "w:hideMark", "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge", "w:tcPrChange")
TRPR_BEFORE_CANTSPLIT = ("w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc", "w:hidden",
                         "w:ins", "w:del", "w:trPrChange")
TRPR_BEFORE_TBLHEADER = ("w:tblCellSpacing", "w:jc", "w:hidden", "w:ins", "w:del", "w:trPrChange")
STYLE_AFTER = ("w:rPr", "w:tblPr", "w:trPr", "w:tcPr", "w:tblStylePr")


def make_elm(tag, **attrs):
    elm = OxmlElement(tag)
    for k, v in attrs.items():
        elm.set(qn(k), v)
    return elm


def insert_ordered(parent, elm, successors):
    tags = {qn(t) for t in successors}
    idx = len(parent)
    for i, child in enumerate(parent):
        if child.tag in tags:
            idx = i
            break
    parent.insert(idx, elm)


def set_run_font(run, size, bold="keep", color=None, name=FONT):
    run.font.name = name
    run.font.size = Pt(size)
    if bold != "keep":
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia"):
        rFonts.set(qn(attr), name)


def cell_shading(cell, fill):
    tcPr = cell._tc.find(qn("w:tcPr"))
    if tcPr is None:
        tcPr = make_elm("w:tcPr")
        cell._tc.insert(0, tcPr)
    shd = make_elm("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    insert_ordered(tcPr, shd, TCPR_AFTER_SHD)


def style_table(tbl, widths, header=True):
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tblPr = tbl._tbl.tblPr
    layout = tblPr.find(qn("w:tblLayout"))
    if layout is None:
        layout = make_elm("w:tblLayout")
        insert_ordered(tblPr, layout, TBLPR_AFTER_LAYOUT)
    layout.set(qn("w:type"), "fixed")
    for ci, w in enumerate(widths):
        tbl.columns[ci].width = Cm(w)
    mar = tblPr.find(qn("w:tblCellMar"))
    if mar is None:
        mar = make_elm("w:tblCellMar")
        insert_ordered(tblPr, mar, TBLPR_AFTER_CELLMAR)
        for side in ("top", "left", "bottom", "right"):
            mar.append(make_elm(f"w:{side}", **{"w:w": "90", "w:type": "dxa"}))
    for ri, row in enumerate(tbl.rows):
        tr = row._tr
        trPr = tr.find(qn("w:trPr"))
        if trPr is None:
            trPr = make_elm("w:trPr")
            tr.insert(0, trPr)
        if ri == 0 and header and trPr.find(qn("w:tblHeader")) is None:
            insert_ordered(trPr, make_elm("w:tblHeader"), TRPR_BEFORE_TBLHEADER)
        if trPr.find(qn("w:cantSplit")) is None:
            insert_ordered(trPr, make_elm("w:cantSplit"), TRPR_BEFORE_CANTSPLIT)
        for cell in row.cells:
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if ri == 0 and header:
                cell_shading(cell, "E8EDF5")
            for p in cell.paragraphs:
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.05
                for r in p.runs:
                    set_run_font(r, 8.5, True if (ri == 0 and header) else "keep",
                                 RGBColor(0x26, 0x26, 0x26))


def set_outline_level(style, level):
    el = style.element
    pPr = el.find(qn("w:pPr"))
    if pPr is None:
        pPr = make_elm("w:pPr")
        insert_ordered(el, pPr, STYLE_AFTER)
    lvl = pPr.find(qn("w:outlineLvl"))
    if lvl is None:
        lvl = make_elm("w:outlineLvl")
        insert_ordered(pPr, lvl, ("w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange"))
    lvl.set(qn("w:val"), str(level))


class Builder:
    def __init__(self, doc):
        self.doc = doc
        self.styles = doc.styles
        self.items = []

    def body(self, text, space_before=None):
        p = self.doc.add_paragraph(style=self.styles["Normal"])
        r = p.add_run(text)
        set_run_font(r, 10.5, "keep")
        if space_before is not None:
            p.paragraph_format.space_before = Pt(space_before)
        self.items.append(p._p)
        return p

    def h1(self, text):
        p = self.doc.add_paragraph(style=self.styles["Heading 1"])
        r = p.add_run(text)
        set_run_font(r, 16, True, RGBColor(0x1F, 0x38, 0x64))
        self.items.append(p._p)
        return p

    def h2(self, text):
        p = self.doc.add_paragraph(style=self.styles["Heading 2"])
        r = p.add_run(text)
        set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))
        self.items.append(p._p)
        return p

    def caption(self, text):
        p = self.doc.add_paragraph(style=self.styles["Caption"])
        r = p.add_run(text)
        set_run_font(r, 9, False, RGBColor(0x59, 0x59, 0x59))
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        self.items.append(p._p)
        return p

    def figure(self, path, width_cm):
        self.doc.add_picture(path, width=Cm(width_cm))
        p = self.doc.paragraphs[-1]
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.page_break_before = True
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.keep_with_next = True
        self.items.append(p._p)
        return p

    def table(self, header, rows, widths):
        tbl = self.doc.add_table(rows=len(rows) + 1, cols=len(header), style="Table Grid")
        for ci, h in enumerate(header):
            p = tbl.rows[0].cells[ci].paragraphs[0]
            run = p.add_run(h)
            set_run_font(run, 8.5, True, RGBColor(0x26, 0x26, 0x26))
        for ri, values in enumerate(rows, 1):
            for ci, v in enumerate(values):
                p = tbl.rows[ri].cells[ci].paragraphs[0]
                run = p.add_run(v)
                set_run_font(run, 8.5, "keep", RGBColor(0x26, 0x26, 0x26))
        style_table(tbl, widths)
        self.items.append(tbl._tbl)
        return tbl

    def channel_table(self, rows):
        """2-column table: row label + bullet list in cell."""
        tbl = self.doc.add_table(rows=len(rows), cols=2, style="Table Grid")
        for ri, (label, bullets) in enumerate(rows):
            c0 = tbl.rows[ri].cells[0]
            p0 = c0.paragraphs[0]
            r0 = p0.add_run(label)
            set_run_font(r0, 8.5, True, RGBColor(0x1F, 0x38, 0x64))
            c1 = tbl.rows[ri].cells[1]
            p1 = c1.paragraphs[0]
            r1 = p1.add_run(bullets[0])
            set_run_font(r1, 8.5, "keep", RGBColor(0x26, 0x26, 0x26))
            for b in bullets[1:]:
                pn = c1.add_paragraph()
                rn = pn.add_run(b)
                set_run_font(rn, 8.5, "keep", RGBColor(0x26, 0x26, 0x26))
        style_table(tbl, [3.0, 14.0], header=False)
        # label column shading
        for ri in range(len(rows)):
            cell_shading(tbl.rows[ri].cells[0], "F2F5FA")
        self.items.append(tbl._tbl)
        return tbl

    def flush_before(self, target_el):
        for el in self.items:
            target_el.addprevious(el)
        self.items = []


def main():
    doc = Document(BASE)

    # outline levels for TOC
    for name, level in (("Part Heading", 0), ("Heading 1", 1), ("Heading 2", 2), ("Heading 3", 3)):
        try:
            set_outline_level(doc.styles[name], level)
        except KeyError:
            pass

    # locate old chapter 14 block
    start_el = None
    for p in doc.paragraphs:
        if p.style.name == "Heading 1" and p.text.strip().startswith("14."):
            start_el = p._p
            break
    if start_el is None:
        raise RuntimeError("old ch14 heading not found")
    # end = Part 5 heading element
    end_el = None
    for p in doc.paragraphs:
        if p.style.name == "Part Heading" and "第五部分" in p.text:
            end_el = p._p
            break
    if end_el is None:
        raise RuntimeError("part 5 heading not found")
    # remove old block
    body = doc.element.body
    children = list(body.iterchildren())
    s = children.index(start_el)
    e = children.index(end_el)
    for el in children[s:e]:
        el.getparent().remove(el)

    # build new chapter
    b = Builder(doc)
    b.h1("14. 四通道对比与融合方案")
    b.body("本文主链路把复杂问题拆成子问后，按四个通道分诊执行：查表、查文档（RAG）、"
           "读知识页（Wiki）、对话兜底。这一章回答三个问题：每个通道擅长什么、不擅长什么，"
           "什么场景该用谁，以及四个通道如何组合成一套可落地的方案。")

    # 14.1 summary
    b.h2("14.1　一页纸总表")
    b.body("先给结论：四个通道不是替代关系，而是分层配合——能算的走查表，要原文的走 RAG，"
           "要口径与概念稳定的走知识页，其余走对话兜底。")
    b.table(
        ["通道", "优势", "劣势", "适用场景", "怎么融合"],
        [
            ["查表", "数值准、可回事实表行；快；口径与期间可约束", "只覆盖已登记指标；语义层维护成本；多公司对比要额外配置", "问数值、期间明确、指标在册", "分诊第一跳，命中即返回；查不到转 RAG；带 [T] 引用"],
            ["文档 RAG", "保真、可引原文与页码；覆盖长尾；新文档重索引即可用", "召回不稳导致同问不同答；跨文档综合弱；别名与同义依赖语义层", "要原文、出处、页码；文档多杂；高频更新", "主力通道；改写、双路召回、重排；长尾兜底；带 [n] 引用"],
            ["读知识页（Wiki）", "口径统一、可复用；高频问答稳定；可人改可回滚", "编译丢细节；错误会固化，必须人审；成本高、更新耦合", "制度与手册稳定；高频口径问题；概念与关系导航", "增强通道，不替代原文；[W] 引用并回源；冲突以原文为准"],
            ["对话 / Agent 兜底", "处理开放式、多轮、澄清；能编排工具", "慢、贵、不可控；结果难审计", "寒暄问候；意图不清要反问；四通道都没命中", "最后兜底；不参与事实回答；全程记日志"],
        ],
        [2.6, 4.0, 4.0, 3.2, 3.2],
    )

    # 14.2
    b.h2("14.2　结构化查表：给数字一个准确答案")
    b.body("查表回答“登记过的数字”，是四个通道里唯一能保证数值准确、可审计的通道。")
    b.channel_table([
        ("优势", ["① 数字直接来自事实表，可追溯到具体行；",
                  "② 毫秒级返回，不依赖生成，结果稳定；",
                  "③ 期间、口径、单位可强约束；",
                  "④ 可按公司、行业、权限控制可见范围。"]),
        ("劣势", ["① 只能答已登记指标，新指标要先建模；",
                  "② 语义层（别名、同义、口径、期间）是长期维护成本；",
                  "③ 排名、多公司对比等要额外配置，不能即席回答。"]),
        ("适用场景", ["财报数据、指标查询、期间明确、可审计要求高的问答；",
                     "数字类子问，回答里必须带 [T] 引用。"]),
        ("怎么融合", ["作为分诊第一跳，命中即返回；",
                     "查不到时降级到文档 RAG；",
                     "口径类子问转知识页；",
                     "答案里保留事实表行号，便于核对与审计。"]),
    ])

    # 14.3
    b.h2("14.3　文档 RAG：回答“原文里说了什么”")
    b.body("RAG 是覆盖长尾、提供出处的主力通道；它读原文，所以保真，但也受召回质量影响。")
    b.channel_table([
        ("优势", ["① 答案可回原文、页码、bbox，保真度高；",
                  "② 覆盖长尾与非结构化细节，新文档重索引即可用；",
                  "③ 向量 + BM25 + 重排的组合已较成熟，工程可落地；",
                  "④ 文档高频更新时，重索引比重新编译便宜。"]),
        ("劣势", ["① 召回不稳定，同一问题多次问答案可能不一致；",
                  "② 跨文档综合能力弱，碎片直接拼接质量波动；",
                  "③ 别名、同义、口头语命中依赖语义层；",
                  "④ TopK 内容过多会被截断，重点被稀释。"]),
        ("适用场景", ["要原文、出处、页码的问答；",
                     "文档多、杂、类型不固定、长尾细节多；",
                     "文档高频更新、持续增长的知识库。"]),
        ("怎么融合", ["主力通道；先改写，再双路召回、RRF、重排；",
                     "结果与查表交叉验证；",
                     "知识页缺失或需要原话时回源 RAG；",
                     "答案带 [n] 引用，关键结论必须能点回原文。"]),
    ])

    # 14.4
    b.h2("14.4　读知识页（Wiki）：回答“资料整体意味着什么”")
    b.body("Wiki 把稳定的制度、手册编译成可复用的知识页，用来统一口径、稳定高频问题的回答；"
           "它读的是二次文献，所以不能替代原文。")
    b.channel_table([
        ("优势", ["① 口径统一，高频问题答案稳定；",
                  "② 页面可人工编辑、可回滚，纠错比改切块便宜；",
                  "③ 能做概念与关系导航（Topic 页、双链、图谱）；",
                  "④ 编译一次、长期复用，省 token、省响应时间。"]),
        ("劣势", ["① 编译必然丢细节，没写进页的边角信息问不回来；",
                  "② 错误会固化：写错的一页看起来权威，比 RAG 偶发答错更危险，必须人审；",
                  "③ 摄入成本高、更新耦合重；",
                  "④ 长尾覆盖不了，密级混权风险也更高。"]),
        ("适用场景", ["制度、手册等内容稳定、更新少；",
                     "高频且需要口径一致的问答；",
                     "概念、关系、口径类子问。"]),
        ("怎么融合", ["增强通道，不替代原文；",
                     "命中页后用 [W] 引用，并回源原文核对；",
                     "与 RAG 结论冲突时，以原文为准并记录冲突；",
                     "只对稳定、高频主题建页，长尾仍走 RAG。"]),
    ])

    # 14.5
    b.h2("14.5　对话 / Agent 兜底：接住开放问题")
    b.body("对话通道承接寒暄、澄清和多步任务，不参与事实型回答；它是兜底，不是主力。")
    b.channel_table([
        ("优势", ["① 处理寒暄、开放式问题与多轮对话；",
                  "② 可以边问边澄清，把模糊问题收敛成可执行子问；",
                  "③ 能编排工具与多步任务。"]),
        ("劣势", ["① 慢、成本高；",
                  "② 结果不可控、难审计；",
                  "③ 事实准确性依赖前三个通道。"]),
        ("适用场景", ["寒暄问候、意图不清需要反问；",
                     "四个通道都未命中；",
                     "需要多步任务编排的场景。"]),
        ("怎么融合", ["最后兜底；",
                     "先走契约与分诊，全部未命中再进对话；",
                     "对话内不直接产事实，必须引用通道结果；",
                     "全程记日志，便于复盘。"]),
    ])

    # 14.6 scenario + checklist + figure
    b.h2("14.6　场景 → 组合推荐")
    b.body("不同文档结构和问题类型，推荐的主通道不同。判断顺序是：先看要不要原文，"
           "再看文档稳不稳定，最后看指标是否在册。")
    b.table(
        ["场景", "推荐组合", "不推荐", "理由"],
        [
            ["制度手册类", "Wiki 为主 + RAG 回源 + 对话兜底", "不用查表", "内容稳定、要口径一致"],
            ["数据报表类", "查表为主 + RAG 补原因 + Wiki 补口径", "不建大 Wiki", "数字要准、原因要原文"],
            ["混合复杂问题", "四通道全用（本文例子）", "单通道硬扛", "一句话多件事，需拆分与合并"],
            ["长尾文档库", "RAG 为主 + 查表补数值", "Wiki 成本高", "长尾编不完，回源更划算"],
        ],
        [3.4, 5.2, 3.4, 5.0],
    )
    b.body("落地判断 8 问（答“是/否”即可定位组合）：", space_before=6)
    b.table(
        ["判断问题", "建议"],
        [
            ["需要给原文、页码或 bbox 吗？", "是：RAG 必选"],
            ["文档稳定、更新少吗？", "是：可以考虑建 Wiki"],
            ["指标在事实表里登记了吗？", "是：查表优先"],
            ["长尾问题占比高吗？", "高：RAG 为主"],
            ["文档高频更新吗？", "是：RAG 为主，Wiki 慎用"],
            ["密级、权限复杂吗？", "是：按主题分库，权限前置"],
            ["有标注或评估集吗？", "有：可做优化与回归"],
            ["有人力做编译和人审吗？", "没有：暂不引入 Wiki"],
        ],
        [7.0, 10.0],
    )
    b.figure(IMG, 15.5)
    b.caption("图 8　系统全貌：接入 → 解析 → 抽取 → 存储 → 问答服务（问答服务层即本文主线）")
    b.body("四个通道在主链路上的位置：契约与分诊在上游，查表、文档、知识页并行执行，"
           "合并与核对在下游。Wiki 只写在建设期，运行期以读为主，避免运行期改写引入固化风险。")

    # 14.7 risk
    b.h2("14.7　风险与底线")
    b.body("四个通道里，风险最高的是 Wiki 的“错误固化”：写错的一页看起来权威，"
           "比 RAG 偶发答错更危险。引入 Wiki 前先明确三条底线：")
    b.body("① 关键页面必须人审；")
    b.body("② 保留回归样例集，改版后跑一遍；")
    b.body("③ Wiki 只作为 RAG 的增强，不作为唯一知识来源。")
    b.body("另外两条通用底线：查表数字必须能回溯到事实表行；RAG 与知识页结论冲突时，"
           "以原文为准，并把冲突记入日志。")

    b.flush_before(end_el)

    doc.save(DST)
    print("saved:", DST)
    print("tables:", len(doc.tables), "images:", len(doc.inline_shapes))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
