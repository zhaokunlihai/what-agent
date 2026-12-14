"""merge_files 合并工具测试（md/txt/docx）。"""
from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config
from what.tools import ToolContext, ToolError, tool_merge_files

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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_merge_"))
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)

    # ---------- Markdown 合并 ----------
    for i, name in enumerate(["风险", "合规", "客户"], 1):
        (tmp / f"{i}-{name}.md").write_text(f"## {name}\n- 要点 {i}\n", encoding="utf-8")
    msg = tool_merge_files(ctx, ["1-风险.md", "2-合规.md", "3-客户.md"], "合并.md")
    merged = (tmp / "合并.md").read_text(encoding="utf-8")
    positions = [merged.find(x) for x in ("风险", "合规", "客户")]
    check("md 合并成功", (tmp / "合并.md").is_file(), msg[:60])
    check("md 顺序正确", positions == sorted(positions) and -1 not in positions, str(positions))
    check("md 含文件标题", "## 1-风险" in merged or "## 风险" in merged, merged[:80])
    check("md 内容完整", merged.count("要点") >= 3)

    try:
        tool_merge_files(ctx, ["1-风险.md", "2-合规.md"], "合并.md")
        check("覆盖保护", False)
    except ToolError:
        check("覆盖保护", True)
    try:
        tool_merge_files(ctx, ["1-风险.md"], "x.md")
        check("至少两个文件", False)
    except ToolError:
        check("至少两个文件", True)

    # ---------- Word 合并 ----------
    import docx

    for idx, title in enumerate(["风险章节", "合规章节"], 1):
        doc = docx.Document()
        doc.add_heading(title, level=1)
        doc.add_paragraph(f"{title}正文内容")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = f"{title}-A"
        table.cell(0, 1).text = f"{title}-B"
        doc.save(str(tmp / f"{idx}-{title}.docx"))
    tool_merge_files(ctx, ["1-风险章节.docx", "2-合规章节.docx"], "合并.docx")
    result = docx.Document(str(tmp / "合并.docx"))
    text = "\n".join(p.text for p in result.paragraphs) + "\n" + "\n".join(
        c.text for t in result.tables for row in t.rows for c in row.cells
    )
    r1 = text.find("风险章节")
    r2 = text.find("合规章节")
    check("docx 合并成功", (tmp / "合并.docx").is_file())
    check("docx 顺序正确", r1 != -1 and r2 != -1 and r1 < r2, f"{r1},{r2}")
    check("docx 表格保留", len(result.tables) == 2, str(len(result.tables)))
    check("docx 内容完整", "风险章节正文内容" in text and "合规章节正文内容" in text)

    # ---------- 不支持的类型 ----------
    import openpyxl

    wb = openpyxl.Workbook()
    wb.save(str(tmp / "a.xlsx"))
    wb.save(str(tmp / "b.xlsx"))
    try:
        tool_merge_files(ctx, ["a.xlsx", "b.xlsx"], "合并.xlsx")
        check("xlsx 明确报错", False)
    except ToolError as exc:
        check("xlsx 明确报错", "支持" in str(exc), str(exc)[:60])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
