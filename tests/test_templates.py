"""模板填充 + 跨会话搜索测试。"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess
from what.config import Config
from what.tools import ToolContext, ToolError, tool_fill_template

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_tpl_"))
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)

    # ---------- Word 模板 ----------
    import docx

    doc = docx.Document()
    p = doc.add_paragraph()
    p.add_run("姓名：")
    p.add_run("{{name}}")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "{{name}}"
    table.cell(0, 1).text = "{{amount}}"
    header = doc.sections[0].header.paragraphs[0]
    header.text = "{{title}}"
    tpl = tmp / "模板.docx"
    doc.save(str(tpl))

    out = tmp / "result.docx"
    msg = tool_fill_template(ctx, "模板.docx", "result.docx",
                             {"name": "张三", "amount": "100", "title": "年度报告"})
    check("Word 生成成功", out.is_file(), msg[:60])
    result = docx.Document(str(out))
    all_text = "\n".join(p.text for p in result.paragraphs)
    table_text = "\n".join(c.text for t2 in result.tables for row in t2.rows for c in row.cells)
    header_text = "\n".join(p.text for p in result.sections[0].header.paragraphs)
    check("段落替换", "张三" in all_text, all_text[:40])
    check("表格替换", "张三" in table_text and "100" in table_text)
    check("页眉替换", "年度报告" in header_text)
    check("模板未被修改", "{{name}}" in docx.Document(str(tpl)).paragraphs[0].text)

    missing = tool_fill_template(ctx, "模板.docx", "result2.docx", {"name": "李四"})
    check("未匹配占位符提示", "未匹配" in missing and "amount" in missing, missing[:80])
    try:
        tool_fill_template(ctx, "模板.docx", "result2.docx", {"name": "x"})
        check("覆盖保护报错", False)
    except ToolError:
        check("覆盖保护报错", True)

    # ---------- Excel 模板 ----------
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "{{name}}"
    ws["B1"] = "{{amount}}"
    ws["C1"] = "固定文本"
    xls = tmp / "台账.xlsx"
    wb.save(str(xls))
    tool_fill_template(ctx, "台账.xlsx", "out.xlsx", {"name": "王五", "amount": 250})
    filled = openpyxl.load_workbook(str(tmp / "out.xlsx"))
    check("Excel 替换", filled.active["A1"].value == "王五" and filled.active["B1"].value == 250)
    check("Excel 保留其他单元格", filled.active["C1"].value == "固定文本")

    # ---------- 跨会话搜索 ----------
    sess.set_sessions_dir(tmp / ".sessions")
    sid1 = "20261201-000001-a"
    sid2 = "20261201-000002-b"
    sess.save({"id": sid1, "created_at": "2026-12-01T00:00:00", "title": "Apollo 项目",
               "messages": [{"role": "system", "content": "s"},
                            {"role": "user", "content": "Apollo 的预算是多少"},
                            {"role": "assistant", "content": "预算 42%，已确认"}]})
    path = sess.transcript_path(sid1)
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
        {"role": "user", "content": "Apollo 的预算是多少"},
        {"role": "assistant", "content": "预算 42%，已确认"},
    ]), encoding="utf-8")
    sess.save({"id": sid2, "created_at": "2026-12-01T00:00:01", "title": "天气",
               "messages": [{"role": "user", "content": "今天天气如何"},
                            {"role": "assistant", "content": "晴"}]})

    hits = sess.search_sessions("Apollo")
    check("搜到会话", any(h["id"] == sid1 for h in hits), str(len(hits)))
    hit = next(h for h in hits if h["id"] == sid1)
    check("返回标题", hit["title"] == "Apollo 项目")
    check("标题命中标记", hit["title_hit"] is True)
    hits2 = sess.search_sessions("42%")
    check("正文命中", any(h["id"] == sid1 and h["count"] >= 1 for h in hits2))
    hits3 = sess.search_sessions("天气")
    check("老会话回退 state json", any(h["id"] == sid2 for h in hits3))
    check("空关键词返回空", sess.search_sessions("") == [])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
