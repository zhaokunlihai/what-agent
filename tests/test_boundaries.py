"""边界测试：路径/编码/文件类型/压缩包/会话恢复。

用法：python tests/test_boundaries.py
"""

from __future__ import annotations

import io
import json
import pathlib
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent import sessions as sess  # noqa: E402
from dsagent.config import Config  # noqa: E402
from dsagent.tools import ToolContext, execute_tool  # noqa: E402
from dsagent.ui import UI  # noqa: E402
from dsagent.loop import Agent  # noqa: E402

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


class ScriptLLM:
    def __init__(self, content: str = "完成") -> None:
        self.content = content
        self.last_usage = {}

    def stream(self, messages, tools, max_tokens=None):
        yield {"type": "final", "content": self.content, "tool_calls": [], "finish_reason": "stop"}

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return "摘要"


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_bound_"))
    sess.set_sessions_dir(tmp / ".sessions")
    cfg = Config(workspace=tmp, api_key="test", allow_outside=True,
                 compact_enabled=False, parallel_reads=False)
    ctx = ToolContext(cfg)

    print("\n== 1. 路径与文件名边界 ==")
    chinese = tmp / "中文 目录 带空格"
    chinese.mkdir()
    (chinese / "经理 观点 周报.txt").write_text("内容", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "中文 目录 带空格/经理 观点 周报.txt"})
    check("中文+空格路径可读", ok and "内容" in out, out[:60])

    long_name = "很长的文件名" * 20 + ".txt"
    (tmp / long_name).write_text("long", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": long_name})
    check("超长文件名可读", ok and "long" in out, out[:60])

    ok, out = execute_tool(ctx, "read_file", {"path": "../outside.txt"})
    outside_ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=False))
    ok2, out2 = execute_tool(outside_ctx, "read_file", {"path": "../outside.txt"})
    check("工作区外路径被拒绝", (not ok2) and ("工作目录" in out2 or "不允许" in out2 or "越界" in out2),
          out2[:80])

    ro = tmp / "readonly.txt"
    ro.write_text("ro", encoding="utf-8")
    try:
        import os
        os.chmod(ro, 0o444)
    except Exception:  # noqa: BLE001
        pass
    ok, out = execute_tool(ctx, "read_file", {"path": "readonly.txt"})
    check("只读文件可读", ok and "ro" in out, out[:40])

    ok, out = execute_tool(ctx, "write_file", {"path": "不存在目录/子目录/a.txt", "content": "x"})
    check("写文件自动建目录", ok and (tmp / "不存在目录" / "子目录" / "a.txt").is_file(), out[:60])

    print("\n== 2. 编码与换行边界 ==")
    (tmp / "utf16.txt").write_bytes("第一行\n第二行\n".encode("utf-16"))
    ok, out = execute_tool(ctx, "read_file", {"path": "utf16.txt"})
    check("UTF-16 文件可读", ok and "第一行" in out, out[:80])

    (tmp / "gbk.txt").write_bytes("中文GBK内容".encode("gbk"))
    ok, out = execute_tool(ctx, "read_file", {"path": "gbk.txt"})
    check("GBK 文件可读", ok and "中文GBK内容" in out, out[:60])

    (tmp / "bom.txt").write_bytes("\ufeffBOM测试".encode("utf-8"))
    ok, out = execute_tool(ctx, "read_file", {"path": "bom.txt"})
    check("UTF-8 BOM 可读且无残留", ok and "BOM测试" in out and "\ufeff" not in out, out[:60])

    (tmp / "crlf.txt").write_bytes(b"a\r\nb\r\n")
    ok, out = execute_tool(ctx, "read_file", {"path": "crlf.txt"})
    check("CRLF 正常分行", ok and "1| a" in out and "2| b" in out, out[:40])

    (tmp / "noeol.txt").write_text("最后一行没有换行", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "noeol.txt"})
    check("末尾无换行可读", ok and "最后一行" in out, out[:40])

    print("\n== 3. Office 边界（图/表/合并单元格/图表） ==")
    try:
        from PIL import Image
        from docx import Document
        from docx.shared import Inches

        img = Image.new("RGB", (60, 40), (255, 0, 0))
        img_path = tmp / "red.png"
        img.save(img_path)

        document = Document()
        document.add_heading("测试标题", level=1)
        document.add_paragraph("正文第一段")
        document.add_picture(str(img_path), width=Inches(0.5))
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "表头A"
        table.cell(0, 1).text = "表头B"
        table.cell(1, 0).text = "值1"
        (tmp / "with_img.docx").write_text("", encoding="utf-8")
        document.save(str(tmp / "with_img.docx"))
        ok1, out1 = execute_tool(ctx, "read_office", {"path": "with_img.docx"})
        ok2, out2 = execute_tool(ctx, "read_office", {"path": "with_img.docx", "mode": "full"})
        check("带图片/表格 docx 大纲", ok1 and "测试标题" in out1, out1[:80])
        check("带图片 docx 全文", ok2 and "值1" in out2, out2[:80])
    except Exception as exc:  # noqa: BLE001
        check("docx 边界测试可运行", False, f"{type(exc).__name__}: {exc}")

    try:
        import openpyxl
        from datetime import datetime

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "数据"
        ws["A1"] = "姓名"
        ws["B1"] = "日期"
        ws["C1"] = "金额"
        ws["A2"] = "张三"
        ws["B2"] = datetime(2026, 1, 1)
        ws["C2"] = 100.5
        ws.merge_cells("A3:B3")
        ws["A3"] = "合并单元格"
        ws["D1"] = "=SUM(C2:C2)"
        wb.save(str(tmp / "edge.xlsx"))
        ok, out = execute_tool(ctx, "read_office", {"path": "edge.xlsx"})
        check("xlsx 合并/日期/公式不崩", ok and "姓名" in out, out[:100])
        ok, out = execute_tool(ctx, "read_office",
                               {"path": "edge.xlsx", "mode": "full", "max_rows": 5})
        check("xlsx full 不崩", ok and "张三" in out, out[:80])
    except Exception as exc:  # noqa: BLE001
        check("xlsx 边界测试可运行", False, f"{type(exc).__name__}: {exc}")

    try:
        from pptx import Presentation
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
        from pptx.util import Inches

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = "图表页"
        data = CategoryChartData()
        data.categories = ["A", "B"]
        data.add_series("系列1", (1, 2))
        slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2),
                               Inches(3), Inches(2), data)
        prs.save(str(tmp / "chart.pptx"))
        ok, out = execute_tool(ctx, "read_office", {"path": "chart.pptx"})
        check("pptx 图表页不崩", ok and "图表页" in out, out[:80])
    except Exception as exc:  # noqa: BLE001
        check("pptx 图表测试可运行", False, f"{type(exc).__name__}: {exc}")

    print("\n== 4. PDF 边界 ==")
    try:
        import fitz

        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Hello text layer content")
        doc.save(str(tmp / "simple.pdf"))
        ok, out = execute_tool(ctx, "read_pdf", {"path": "simple.pdf"})
        check("简单 PDF 可读", ok and "Hello text layer content" in out, out[:120])

        # 图片页 PDF（无文字层）
        png = tmp / "page.png"
        Image.new("RGB", (200, 100), (0, 0, 255)).save(png)
        doc2 = fitz.open()
        page2 = doc2.new_page()
        page2.insert_image(fitz.Rect(0, 0, 200, 100), filename=str(png))
        doc2.save(str(tmp / "image_only.pdf"))
        ok, out = execute_tool(ctx, "read_pdf", {"path": "image_only.pdf"})
        check("图片页 PDF 提示图片或可渲染", ok, out[:80])

        # 加密 PDF
        doc3 = fitz.open()
        doc3.new_page().insert_text((72, 72), "secret")
        doc3.save(str(tmp / "locked.pdf"), encryption=fitz.PDF_ENCRYPT_AES_256,
                  owner_pw="owner", user_pw="user")
        ok, out = execute_tool(ctx, "read_pdf", {"path": "locked.pdf"})
        check("加密 PDF 友好报错", not ok and ("PDF" in out or "打开" in out or "加密" in out),
              out[:80])
    except Exception as exc:  # noqa: BLE001
        check("PDF 边界测试可运行", False, f"{type(exc).__name__}: {exc}")

    print("\n== 5. 压缩包边界 ==")
    inner = tmp / "inner.zip"
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("inner.txt", "内层内容")
    outer = tmp / "outer.zip"
    with zipfile.ZipFile(outer, "w") as zf:
        zf.writestr("readme.txt", "外层")
        zf.write(inner, "inner.zip")
    ok, out = execute_tool(ctx, "read_archive", {"path": "outer.zip", "action": "list"})
    check("嵌套压缩包可列", ok and "inner.zip" in out, out[:80])

    encrypted = tmp / "enc.zip"
    with zipfile.ZipFile(encrypted, "w") as zf:
        zf.writestr("secret.txt", "秘密")
    ok, out = execute_tool(ctx, "read_archive",
                           {"path": "enc.zip", "action": "read", "member": "secret.txt"})
    check("读取 zip 成员不崩溃", ok or "错误" in out, out[:60])

    print("\n== 6. 会话恢复边界 ==")
    state_dir = tmp / ".sessions"
    state_dir.mkdir(exist_ok=True)
    corrupt = state_dir / "session-broken.json"
    corrupt.write_text("{不是合法JSON", encoding="utf-8")
    loaded = sess.load("session-broken")
    check("损坏会话文件不崩溃", loaded is None or isinstance(loaded, dict), str(type(loaded)))

    cfg2 = Config(workspace=tmp, api_key="test", compact_enabled=False,
                  parallel_reads=False, max_steps=3, auto_advance=0)
    agent = Agent(cfg2, UI(color=False), llm=ScriptLLM())
    state = {
        "id": "resume-edge",
        "model": "other-model",
        "workspace": str(tmp),
        "turns": 2,
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": [{"type": "text", "text": "带图消息"},
                                          {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]},
            {"role": "assistant", "content": "收到"},
        ],
    }
    agent.load_state(state)
    has_data_url = "data:image" in json.dumps(agent.messages, ensure_ascii=False)
    check("恢复会话时图片被剥离", not has_data_url, "still has data url" if has_data_url else "")

    print("\n== 7. 压缩包/目录扫描性能相关（大量文件） ==")
    bulk = tmp / "bulk"
    bulk.mkdir()
    for index in range(120):
        (bulk / f"f{index:03d}.txt").write_text(f"line {index}\n", encoding="utf-8")
    ok, out = execute_tool(ctx, "list_files", {"path": "bulk"})
    check("大目录列文件", ok and "f000.txt" in out, out[:60])
    ok, out = execute_tool(ctx, "grep", {"pattern": "line 99", "path": "bulk"})
    check("grep 多文件", ok and "f099.txt" in out, out[:80])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
