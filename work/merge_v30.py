# -*- coding: utf-8 -*-
"""v30: merge RAG/Wiki analysis notes + architecture figure into the doc.

- add chapter 14 "RAG 与 Wiki：分工、风险与混合路由" at end of Part 4
- insert architecture figure (own page, width 15.5cm)
- 4 tables; renumber walkthrough chapters 14-18 -> 15-19
- fix cross references; renumber figures by appearance
"""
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

BASE = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx"
IMG = r"E:\deepseek_harsee\deepseek_agent\work\media\image12.png"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v30_20261123.docx"
FONT = "微软雅黑"

TBLPR_AFTER_LAYOUT = ("w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
TBLPR_AFTER_CELLMAR = ("w:tblLook", "w:tblCaption", "w:tblDescription", "w:tblPrChange")
TCPR_AFTER_SHD = ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign",
                  "w:hideMark", "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge", "w:tcPrChange")
TRPR_BEFORE_CANTSPLIT = ("w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc", "w:hidden",
                         "w:ins", "w:del", "w:trPrChange")
TRPR_BEFORE_TBLHEADER = ("w:tblCellSpacing", "w:jc", "w:hidden", "w:ins", "w:del", "w:trPrChange")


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


def style_table(tbl, widths):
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
        if ri == 0 and trPr.find(qn("w:tblHeader")) is None:
            insert_ordered(trPr, make_elm("w:tblHeader"), TRPR_BEFORE_TBLHEADER)
        if trPr.find(qn("w:cantSplit")) is None:
            insert_ordered(trPr, make_elm("w:cantSplit"), TRPR_BEFORE_CANTSPLIT)
        for cell in row.cells:
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if ri == 0:
                cell_shading(cell, "E8EDF5")
            for p in cell.paragraphs:
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.05
                for r in p.runs:
                    set_run_font(r, 8.5, True if ri == 0 else "keep", RGBColor(0x26, 0x26, 0x26))


class Builder:
    def __init__(self, doc):
        self.doc = doc
        self.styles = doc.styles
        self.items = []

    def body(self, text):
        p = self.doc.add_paragraph(style=self.styles["Normal"])
        r = p.add_run(text)
        set_run_font(r, 10.5, "keep")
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

    def table(self, header, rows, widths):
        tbl = self.doc.add_table(rows=len(rows) + 1, cols=len(header), style="Table Grid")
        for ci, h in enumerate(header):
            cell = tbl.rows[0].cells[ci]
            p = cell.paragraphs[0]
            run = p.add_run(h)
            set_run_font(run, 8.5, True, RGBColor(0x26, 0x26, 0x26))
        for ri, values in enumerate(rows, 1):
            for ci, v in enumerate(values):
                cell = tbl.rows[ri].cells[ci]
                run = cell.paragraphs[0].add_run(v)
                set_run_font(run, 8.5, "keep", RGBColor(0x26, 0x26, 0x26))
        style_table(tbl, widths)
        self.items.append(tbl._tbl)
        return tbl

    def figure(self, image_path, width_cm):
        pic = self.doc.add_picture(image_path, width=Cm(width_cm))
        p = self.doc.paragraphs[-1]
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.page_break_before = True
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.keep_with_next = True
        self.items.append(p._p)
        return p

    def flush_before(self, target_el):
        for el in self.items:
            target_el.addprevious(el)
        self.items = []


def main():
    doc = Document(BASE)
    styles = doc.styles

    # ---------- 1. renumber walkthrough chapters 14-18 -> 15-19
    h1_map = {14: 15, 15: 16, 16: 17, 17: 18, 18: 19}
    for p in doc.paragraphs:
        if p.style.name != "Heading 1":
            continue
        m = re.match(r"^(\d{1,2})\.\s*", p.text.strip())
        if not m:
            continue
        old = int(m.group(1))
        if old in h1_map:
            rest = p.text.strip()[m.end():]
            p.text = f"{h1_map[old]}. {rest}"
            for r in p.runs:
                set_run_font(r, 16, True, RGBColor(0x1F, 0x38, 0x64))

    h2_map = {14: 15, 15: 16, 16: 17, 17: 18, 18: 19}
    for p in doc.paragraphs:
        if p.style.name != "Heading 2":
            continue
        m = re.match(r"^(\d{1,2})\.(\d{1,2})[\s\u3000]*", p.text.strip())
        if not m:
            continue
        old = int(m.group(1))
        if old in h2_map:
            rest = p.text.strip()[m.end():]
            p.text = f"{h2_map[old]}.{m.group(2)}　{rest}"
            for r in p.runs:
                set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))

    # ---------- 2. fix cross references
    for p in doc.paragraphs:
        t = p.text
        if "第 18 节" in t:
            t = t.replace("第 18 节", "第 19 节")
        if "见 14.4、14.5" in t:
            t = t.replace("见 14.4、14.5", "见 15.4、15.5")
        if t != p.text:
            p.text = t
            for r in p.runs:
                set_run_font(r, 10.5, "keep")

    # ---------- 3. build new chapter 14
    b = Builder(doc)
    b.h1("14. RAG 与 Wiki：分工、风险与混合路由")
    b.body("RAG 和 Wiki 不是二选一，而是两种知识形态：RAG 回答“原文里说了什么”，"
           "Wiki 回答“这些资料整体意味着什么”。本文主线走的是 RAG + 结构化查表 + 语义层；"
           "Wiki 只在“概念、关系、口径”类子问上作为补充，不替代原文检索。")
    b.body("五层里，解析层、抽取层、存储层是知识底座：解析层负责版面分析、OCR、表格重建与 DocIR "
           "统一表示；抽取层负责指标归一、期间与口径（契约与语义层，见第 4 章、15.4）；"
           "存储层负责对象存储、向量库与结构化表（见第 13 章）。问答服务层是本文主线："
           "听懂与拆分（第 3 章）、契约校验（第 4 章）、分诊与执行（第 5~7 章）、核对与日志（第 8 章）。"
           "系统全貌见图 8（本章末）。")

    b.h2("14.1　两种知识形态的分工")
    b.body("选 RAG 还是 Wiki，取决于三个问题：要不要给原文、文档稳不稳定、问题在不在长尾。")
    b.table(
        ["场景", "更适合", "原因", "备注"],
        [
            ["需要给出原文、页码、bbox", "RAG", "检索到 chunk 即可回源引用", "引用保真度要求高"],
            ["文档多、杂、类型不固定、长尾细节多", "RAG", "不可能提前把边角信息编成页", "长尾题仍靠原文检索"],
            ["文档高频更新、持续增长", "RAG", "重索引比重编译便宜、快", "更新耦合低"],
            ["文档类型固定、内容稳定（制度、手册）", "Wiki", "一次编译、长期复用，口径一致", "不关心细节时体验更好"],
            ["已用 RAG，想沉淀高频问答", "Wiki（增强）", "把高频 TopK 与不稳定问题编译成 Topic 页", "用 Wiki 稳定回答"],
            ["强相关文档需要合并口径", "Wiki（增强）", "同一 Topic 页综合多文档、挂来源、标注冲突", "必须人审"],
        ],
        [4.2, 2.4, 5.8, 4.6],
    )
    b.body("四个通道的判据见 13.2；Wiki 通道只在子问类型为“概念 / 关系 / 口径”时启用，"
           "其余子问仍走查表或查文档。")

    b.h2("14.2　为什么 RAG 需要 Wiki 增强")
    b.body("RAG 的不足，是引入 Wiki 的动机；但其中只有一部分能靠 Wiki 解决，其余要靠语义层与契约校验。")
    b.table(
        ["问题", "表现", "影响与对策"],
        [
            ["召回不稳定", "同一个问题多次问，TopK 拼出的上下文不同，答案不一致", "高频问题用 Wiki Topic 页固化口径"],
            ["跨文档综合弱", "多文档碎片直接拼接，综合结论质量波动", "强相关文档编译到同一 Topic 页"],
            ["别名 / 同义 / 口头语命中低", "未配置别名时，仅靠向量相似召回关联性差", "Wiki 也解决不了，需要语义层（见 15.4）"],
            ["TopK 被截断、重点稀释", "上下文窗口有限，内容一多重点就散", "用摘要页压缩 + 关键结论回源兜底"],
            ["数字 / 口径错配", "“数是原文里的，但不是你要的口径 / 期间”", "契约 + 语义层校验（见 4.3、15.4）"],
            ["纠错成本", "改错要改切块、重嵌入、重索引", "Wiki 页可直接改，但会引入固化风险（见 14.3）"],
        ],
        [3.6, 7.2, 6.2],
    )

    b.h2("14.3　Wiki 的代价与风险")
    b.body("Wiki 不是免费增强，代价和风险要提前说清；其中“错误固化”是首要风险。")
    b.table(
        ["风险", "具体表现", "应对"],
        [
            ["丢细节", "编译必然压缩，没写进页的边角信息问不回来", "Wiki 只作增强，长尾题回源 RAG"],
            ["错误固化（首要风险）", "写错的一页看起来权威，比 RAG 偶发答错更危险", "关键页必须人审；保留回归样例集"],
            ["摄入成本高", "每份材料要 LLM 编译、维护内链、处理冲突", "只对稳定、高频主题建页"],
            ["更新耦合重", "源文档一变，可能牵动多个主题页重编译", "选更新少的主题；建立重建策略"],
            ["长尾覆盖不了", "不可能把所有文档都编成页", "用四个通道分诊，长尾走 RAG"],
            ["密级 / 混权", "多源编进同一页，权限难按 chunk 过滤", "按主题分库、分密级，权限前置"],
            ["引用保真弱", "默认读二次文献，要原话、页码、bbox 还得回源", "关键结论强制 [n] 回源（见第 8 章）"],
            ["覆盖依赖建设质量", "没编到的主题=答不了；叫法对不上又无别名", "建页清单 + 别名表（见 15.4）"],
            ["规模大仍需检索", "页一多不能靠模型逛文件夹", "页检索走关键词 / 向量，不是零检索"],
        ],
        [3.2, 7.0, 6.8],
    )
    b.body("风险提示：九条里最需要警惕的是“错误固化”——RAG 答错是偶发的，Wiki 写错会被当成权威长期复用。"
           "因此引入 Wiki 前先明确三条底线：① 关键页面必须人审；② 保留回归样例集，改版后跑一遍；"
           "③ Wiki 只作为 RAG 的增强，不作为唯一知识来源。")

    b.h2("14.4　混合路由怎么做（参考实现：WeKnora）")
    b.body("混合不是让模型二选一，而是在提示词里做“软路由”，同时配合检索侧的结构化入口。"
           "以下为参考实现（WeKnora v0.8 时期），用于说明思路，不是本项目的强制方案。")
    b.table(
        ["策略", "做法", "目的"],
        [
            ["偏 Wiki", "wiki_search → wiki_read_page：概念总览、关系、实体主题导航", "回答“整体意味着什么”"],
            ["偏 RAG", "search_knowledge → read_document：原话、数字、代码、细节、精确事实", "回答“原文说了什么”"],
            ["用户圈定优先", "用户显式指定文档 / 来源时，优先听用户", "避免模型自作主张"],
            ["一路不够换另一路", "不要求每个结论两路都查；一路不足再换", "控制成本与延迟"],
            ["冲突不默认 Wiki 对", "Wiki 与原文冲突时对比来源", "防止二次文献压过原文"],
            ["结构化入口", "wiki 查询先查库表，用字符串匹配算子定位页面", "减少纯向量召回的漏召"],
        ],
        [3.2, 8.0, 5.8],
    )
    b.body("快答路径（参考）：")
    for step in [
        "① 查询理解：改写 + 意图（greeting 等可不检索）；",
        "② 混合检索：向量 + BM25 → RRF（可选查询扩展）；",
        "③ 重排 Rerank（用 rewrite_query 打分）；",
        "④ 结果里出现 chunk_type=wiki_page 时，分数 ×1.3（WikiBoost）后再重排；",
        "⑤ 截断 / 拼上下文 → 生成答案。",
    ]:
        b.body(step)
    b.body("WikiBoost 是经验系数，需按自己的语料回归测试后再定。本文主线的子问分诊不依赖这条快答路径："
           "复杂问题先拆子问，再按通道分诊；混合检索只在“查文档”和“读知识页”两个通道内部使用。")
    b.figure(IMG, 15.5)
    b.caption("图 8　系统全貌：接入 → 解析 → 抽取 → 存储 → 问答服务（问答服务层即本文主线）")

    # insert before Part 5 heading
    part5 = None
    for p in doc.paragraphs:
        if p.style.name == "Part Heading" and "第五部分" in p.text:
            part5 = p
            break
    if part5 is None:
        raise RuntimeError("Part 5 heading not found")
    b.flush_before(part5._p)

    # ---------- 4. renumber figures by appearance
    caps = [p for p in doc.paragraphs if p.style.name == "Caption"]
    for i, p in enumerate(caps, 1):
        t = p.text.strip()
        new = re.sub(r"^图\s*\d+[\s\u3000:：]*", f"图 {i}\u3000", t)
        if new != t:
            p.text = new
            for r in p.runs:
                set_run_font(r, 9, False, RGBColor(0x59, 0x59, 0x59))

    doc.save(DST)
    print("saved:", DST)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
