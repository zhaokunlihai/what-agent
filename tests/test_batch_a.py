"""第一批优化的测试：自动接力 / 文档大纲 / 运行指标 / 压缩包读取。

用法：python tests/test_batch_a.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.loop import Agent  # noqa: E402
from dsagent.tools import ToolContext, execute_tool  # noqa: E402
from dsagent.ui import UI  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


class FakeLLM:
    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}

    def stream(self, messages, tools, max_tokens=None):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本已用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = []
        for index, call in enumerate(step.get("tool_calls") or []):
            calls.append(
                {
                    "id": f"call_{self.calls}_{index}",
                    "name": call["name"],
                    "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                }
            )
        yield {
            "type": "final",
            "content": content,
            "tool_calls": calls,
            "finish_reason": "tool_calls" if calls else "stop",
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "- 目标：测试"


def build_docs(tmp: pathlib.Path):
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    import fitz

    pptx_path = tmp / "deck.pptx"
    prs = Presentation()
    for idx in range(3):
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = f"第{idx + 1}章 标题{idx + 1}"
        box = slide.shapes.add_textbox(10, 2000000, 5000000, 500000)
        box.text_frame.text = f"这是第{idx + 1}章的正文内容，用来测试大纲模式。"
    prs.save(str(pptx_path))

    docx_path = tmp / "doc.docx"
    doc = Document()
    doc.add_heading("一级标题", level=1)
    doc.add_paragraph("正文段落一")
    doc.add_heading("二级标题", level=2)
    doc.add_paragraph("正文段落二")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "字段"
    table.cell(0, 1).text = "说明"
    doc.save(str(docx_path))

    xlsx_path = tmp / "book.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "数据"
    ws.append(["经理", "股票"])
    ws.append(["张三", "锂矿"])
    wb.save(str(xlsx_path))

    pdf_path = tmp / "doc.pdf"
    pdf = fitz.open()
    for idx in range(12):
        page = pdf.new_page()
        page.insert_text((72, 72), f"Page {idx + 1} text content for outline test.")
    pdf.save(str(pdf_path))

    return pptx_path, docx_path, xlsx_path, pdf_path


def test_archive(tmp: pathlib.Path) -> None:
    print("\n== 1. read_archive 压缩包读取 ==")
    archive = tmp / "pack.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("readme.txt", "压缩包里的说明文字")
        zf.writestr("sub/data.csv", "a,b\n1,2\n")
    ctx = ToolContext(Config(workspace=tmp, api_key="t", allow_outside=True))

    ok, out = execute_tool(ctx, "read_archive", {"path": "pack.zip"})
    check("列目录成功", ok and "readme.txt" in out and "sub/data.csv" in out, out[:60])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "pack.zip", "action": "read", "member": "readme.txt"})
    check("读文本成员", ok and "压缩包里的说明文字" in out, out[:60])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "pack.zip", "action": "read", "member": "sub/data.csv"})
    check("读子目录成员", ok and "a,b" in out, out[:60])
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "pack.zip", "action": "read", "member": "不存在.txt"})
    check("成员不存在有中文提示", (not ok) and "没有" in out, out[:60])
    # 二进制检测
    with zipfile.ZipFile(archive, "a") as zf:
        zf.writestr("img.png", b"\x89PNG\r\n\x1a\n\x00\x00")
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "pack.zip", "action": "read", "member": "img.png"})
    check("二进制文件拒绝", (not ok) and "二进制" in out, out[:60])
    # 7z 不支持
    bad = tmp / "x.7z"
    bad.write_bytes(b"7z\xbc\xaf\x27\x1c")
    ok, out = execute_tool(ctx, "read_archive", {"path": "x.7z"})
    check("7z 有明确提示", (not ok) and "7z" in out, out[:60])


def test_outline(tmp: pathlib.Path, docs) -> None:
    print("\n== 2. 文档大纲模式（省 token） ==")
    pptx_path, docx_path, xlsx_path, pdf_path = docs
    ctx = ToolContext(Config(workspace=tmp, api_key="t", allow_outside=True))

    ok, out = execute_tool(ctx, "read_office", {"path": str(pptx_path)})
    check("PPT 默认大纲", ok and "大纲模式" in out and "第1章" in out, out[:80])
    check("PPT 大纲不含正文", "用来测试大纲模式" not in out)

    ok, full = execute_tool(ctx, "read_office", {"path": str(pptx_path), "mode": "full"})
    check("PPT full 含正文", ok and "用来测试大纲模式" in full)

    ok, out = execute_tool(ctx, "read_office", {"path": str(docx_path)})
    check("Word 大纲含标题结构", ok and "大纲模式" in out and "一级标题" in out, out[:80])
    check("Word 大纲不含正文", "正文段落一" not in out)

    ok, out = execute_tool(ctx, "read_office", {"path": str(xlsx_path)})
    check("Excel 大纲含表头", ok and "大纲模式" in out and "经理" in out, out[:80])
    check("Excel 大纲不含数据行", "张三" not in out)

    ok, out = execute_tool(ctx, "read_pdf", {"path": str(pdf_path), "mode": "outline"})
    check("PDF 大纲列出每页", ok and "共 12 页" in out and "第 1 页" in out, out[:80])
    check("PDF 大纲标注字数", "字" in out)


def test_auto_continue_and_stats(tmp: pathlib.Path) -> None:
    print("\n== 3. 长任务自动接力 + 运行指标 ==")
    sess.set_sessions_dir(tmp / ".sessions")
    script = [
        {"tool_calls": [{"name": "list_files", "arguments": {"path": "."}}]},
        {"tool_calls": [{"name": "list_files", "arguments": {"path": "."}}]},
        {"tool_calls": [{"name": "list_files", "arguments": {"path": "."}}]},
        {"tool_calls": [{"name": "list_files", "arguments": {"path": "."}}]},
        {"content": "最终完成"},
    ]
    cfg = Config(
        workspace=tmp, api_key="t", auto_approve=True, compact_enabled=False,
        parallel_reads=False, max_steps=2, auto_continue=2,
    )
    agent = Agent(cfg, UI(color=False), llm=FakeLLM(script))
    answer = agent.run_turn("做个长任务")
    check("自动接力后拿到最终答案", answer == "最终完成", answer)
    check("接力次数=2（脚本需要两轮接力）", agent.last_turn_stats.get("auto_continue") == 2,
          str(agent.last_turn_stats.get("auto_continue")))
    check("步数累计（含接力）", agent.last_turn_stats.get("steps", 0) >= 5,
          str(agent.last_turn_stats.get("steps")))
    check("工具调用统计", agent.last_turn_stats.get("tool_calls", 0) >= 4,
          str(agent.last_turn_stats.get("tool_calls")))
    reminders = [m for m in agent.messages
                 if m.get("role") == "user" and isinstance(m.get("content"), str)
                 and m["content"].startswith("[自动接力]")]
    check("已注入接力提醒", len(reminders) >= 1, str(len(reminders)))

    stats = agent.session_stats()
    check("会话统计含步数", stats["steps"] >= 2, str(stats["steps"]))
    check("会话统计含耗时", stats["elapsed"] >= 0)
    check("上一轮统计存在", bool(stats.get("last_turn")))

    log_text = (tmp / ".sessions").glob("session-*.jsonl")
    found = False
    for path in log_text:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("type") == "turn_stats":
                found = True
                break
    check("turn_stats 已落盘", found)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_batch_a_"))
    print(f"临时目录: {tmp}")
    docs = build_docs(tmp)
    test_archive(tmp)
    test_outline(tmp, docs)
    test_auto_continue_and_stats(tmp)
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
