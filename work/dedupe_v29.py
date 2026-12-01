# -*- coding: utf-8 -*-
"""v29: dedupe 4.7/4.8 per plan A.

- delete 4.8 section (metaphor table), move 图4 image+caption into 4.9 end
- compress 4.7 slot table to 2 sentences, keep answer-check mechanism
- fix _contract_check snippet (drop unused var, comment helpers)
- renumber 4.9/4.10/4.11 -> 4.8/4.9/4.10
"""
import re
import sys
import traceback

from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SRC = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v28_20261120.docx"
DST = r"E:\deepseek_harsee\deepseek_agent\output\复杂问题走查_契约版_v29_20261120.docx"
FONT = "微软雅黑"

CODE = """def _contract_check(answer, slots, cites):
    dims = slots.get("asked_dimensions") or []   # 用户问了哪些维度
    problems = []
    # has_page / has_source: 按引用类型与页码/来源字段判断
    # ① 要页码 → 必须有 [n] 引用且带页码
    if "page" in dims and not has_page(cites):
        problems.append("未给出页码")
    # ② 要出处 → T/n/W 任一引用，且来源能对上
    if "source" in dims and not has_source(cites):
        problems.append("未给出出处")
    # ③ 要口径 → 答案必须说明单季/累计
    if "grain" in dims and not re.search(r"单季|累计|口径", answer):
        problems.append("未说明单季/累计口径")
    return {"name": "答案契约", "pass": not problems, "missing": problems}"""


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


def body_seq(doc):
    seq = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            seq.append(("p", Paragraph(child, doc)))
        elif child.tag == qn("w:tbl"):
            seq.append(("t", Table(child, doc)))
    return seq


def find_h2(doc, prefix):
    for p in doc.paragraphs:
        if p.style.name == "Heading 2" and p.text.strip().startswith(prefix):
            return p
    return None


def main():
    doc = Document(SRC)

    # ---------- 1. 4.7 rewrite the slot-table section
    h47 = find_h2(doc, "4.7")
    if h47 is None:
        raise RuntimeError("4.7 heading not found")

    # the paragraph right after the heading
    intro = None
    el = h47._p.getnext()
    while el is not None:
        if el.tag == qn("w:p"):
            pp = Paragraph(el, doc)
            if pp.text.strip().startswith("契约字段到这里"):
                intro = pp
                break
            if pp.style.name in ("Heading 2", "Heading 1"):
                break
        el = el.getnext()
    if intro is None:
        raise RuntimeError("4.7 intro paragraph not found")

    intro.text = ("契约就是一张空白表格：格子名（意图/公司/指标/期间）是给程序用的接口，"
                  "值由模型从问题里抄；程序拿到表后按格子取信息去查库、查页、查文档，"
                  "最后检查答案有没有把问过的维度答全。")
    for r in intro.runs:
        set_run_font(r, 10.5, "keep")

    pointer = doc.add_paragraph()
    r = pointer.add_run("字段怎么变成可执行参数（比如“招行”→C100088、“净息差”→M_NIM）见 4.8；"
                        "完整例子见 14.4、14.5。")
    set_run_font(r, 10.5, "keep")
    intro._p.addnext(pointer._p)

    # delete the 7x3 slot table right after pointer
    seq = body_seq(doc)
    for i, (k, o) in enumerate(seq):
        if k == "p" and o._p is pointer._p:
            nxt = seq[i + 1] if i + 1 < len(seq) else None
            if nxt and nxt[0] == "t":
                nxt[1]._tbl.getparent().remove(nxt[1]._tbl)
            break

    # ---------- 2. rewrite _contract_check code block
    code_p = None
    for p in doc.paragraphs:
        if p.style.name == "Code Block" and "_contract_check" in p.text:
            code_p = p
            break
    if code_p is None:
        raise RuntimeError("_contract_check code block not found")
    for run in list(code_p.runs):
        run._r.getparent().remove(run._r)
    lines = CODE.split("\n")
    for i, line in enumerate(lines):
        run = code_p.add_run(line)
        set_run_font(run, 9, False, RGBColor(0x33, 0x33, 0x33), name="Consolas")
        rPr = run._element.get_or_add_rPr()
        rF = rPr.find(qn("w:rFonts"))
        rF.set(qn("w:eastAsia"), FONT)
        if i != len(lines) - 1:
            run.add_break(WD_BREAK.LINE)

    # ---------- 3. add pointer to chapter 8 at end of 4.7
    last47 = None
    for p in doc.paragraphs:
        if p.style.name == "Normal" and p.text.strip().startswith("它不判断答案对不对"):
            last47 = p
            break
    if last47 is None:
        raise RuntimeError("4.7 tail paragraph not found")
    tail = doc.add_paragraph()
    r = tail.add_run("工程执行（核对顺序、失败重答/拒答/降级、日志）见第 8 章。")
    set_run_font(r, 10.5, "keep")
    last47._p.addnext(tail._p)

    # ---------- 4. delete 4.8 section (keep 图4 image + caption, move to 4.9 end)
    h48 = find_h2(doc, "4.8")
    if h48 is None:
        raise RuntimeError("4.8 heading not found")
    to_del = []
    keep = []
    el = h48._p.getnext()
    while el is not None:
        if el.tag == qn("w:p"):
            pp = Paragraph(el, doc)
            if pp.style.name == "Heading 2":
                break
            if pp._p.findall(".//" + qn("w:drawing")):
                keep.append(pp)
            else:
                to_del.append(pp)
        elif el.tag == qn("w:tbl"):
            to_del.append(Table(el, doc))
        el = el.getnext()
    # caption paragraph (after image) is among to_del; keep it too
    captions = []
    for item in to_del:
        if isinstance(item, Paragraph) and item.style.name == "Caption":
            captions.append(item)
    # target: heading 4.10
    h410 = find_h2(doc, "4.10")
    if h410 is None:
        raise RuntimeError("4.10 heading not found")
    # move image + caption before 4.10
    for item in keep + captions:
        h410._p.addprevious(item._p)
    # delete rest
    for item in to_del:
        if item in captions:
            continue
        if isinstance(item, Paragraph):
            item._p.getparent().remove(item._p)
        else:
            item._tbl.getparent().remove(item._tbl)
    h48._p.getparent().remove(h48._p)

    # ---------- 5. renumber remaining H2 in chapter 4
    renum = [("4.9", "4.8"), ("4.10", "4.9"), ("4.11", "4.10")]
    for p in doc.paragraphs:
        if p.style.name != "Heading 2":
            continue
        t = p.text.strip()
        for old, new in renum:
            if t.startswith(old + "　") or t.startswith(old + " "):
                rest = re.sub(r"^" + re.escape(old) + r"[\s\u3000]+", "", t)
                p.text = f"{new}　{rest}"
                for r in p.runs:
                    set_run_font(r, 13.5, True, RGBColor(0x2E, 0x54, 0x96))
                break

    doc.save(DST)
    print("saved:", DST)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
