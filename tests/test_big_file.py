"""统一大文件分块读取测试（文本/Python/Office/PDF/压缩包）。

用法：python tests/test_big_file.py
"""

from __future__ import annotations

import pathlib
import re
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
from what.tools import ToolContext, execute_tool  # noqa: E402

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


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_bigfile_"))
    ctx = ToolContext(Config(workspace=tmp, api_key="test", allow_outside=True))

    print("\n== 1. 大 Python 文件：结构索引 + 第一段 + 下一段 ==")
    py_lines = ['"""大模块测试文件。"""']
    for cls_index in range(8):
        py_lines.append(f"class Demo{cls_index}:")
        py_lines.append(f'    """类 Demo{cls_index}。"""')
        for method_index in range(6):
            py_lines.append(f"    def method_{cls_index}_{method_index}(self, x):")
            py_lines.append(f"        return x + {cls_index * 10 + method_index}")
        py_lines.append("")
    for func_index in range(10):
        py_lines.append(f"def func_{func_index}(a, b):")
        py_lines.append(f"    return a * b + {func_index}")
    for filler in range(440):
        py_lines.append(f"# 填充行 {filler:03d}")
    py_lines.append("# MARKER_TAIL")
    big_py = tmp / "big_module.py"
    big_py.write_text("\n".join(py_lines), encoding="utf-8")

    ok, out = execute_tool(ctx, "read_file", {"path": "big_module.py"})
    check("自动给概览", ok and "大文件" in out, out[:80])
    check("列出 class 结构", "class Demo0" in out and "class Demo7" in out)
    check("列出 def 结构", "def func_0" in out and "def method_0_0" in out)
    check("结构带行号", bool(re.search(r"L\d+:", out)), "")
    check("给出下一段提示", "下一段" in out and "offset=" in out, out[-130:])
    check("只给第一段（不含尾部标记）", "# MARKER_TAIL" not in out)
    match = re.search(r"offset=(\d+)", out)
    check("能解析下一段 offset", bool(match), out[-100:])
    if match:
        offset = int(match.group(1))
        ok, out2 = execute_tool(
            ctx, "read_file", {"path": "big_module.py", "offset": offset, "limit": 50}
        )
        check("按 offset 续读", ok and "共" in out2 and out2.count("|") >= 10, out2[:60])
        check("续读到后面内容", "# 填充行" in out2 or "MARKER" in out2, out2[:60])

    print("\n== 2. 小文件仍一次读完（不误伤） ==")
    small = tmp / "small.py"
    small.write_text("def hello():\n    return 'hi'\n", encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "small.py"})
    check("小文件完整返回", ok and "1| def hello" in out and "下一段" not in out, out[:80])

    print("\n== 3. 大 Markdown：标题索引 ==")
    md_lines = ["# 总标题"]
    for index in range(1, 300):
        md_lines.append(f"## 第 {index} 节")
        md_lines.append(f"内容{index}")
    (tmp / "big.md").write_text("\n".join(md_lines), encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "big.md"})
    check("Markdown 标题索引", ok and "## 第 1 节" in out and "## 第 40 节" in out, out[:100])
    check("Markdown 给下一段", "下一段" in out)

    print("\n== 4. 大 CSV：表头 + 行数 ==")
    csv_lines = ["经理,股票,观点"] + [f"经理{i},股票{i},看好" for i in range(600)]
    (tmp / "big.csv").write_text("\n".join(csv_lines), encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "big.csv"})
    check("CSV 表头识别", ok and "表头" in out and "经理,股票,观点" in out, out[:100])
    check("CSV 行数提示", "数据行数" in out or "约 600" in out)

    print("\n== 5. 大 PDF：自动大纲 ==")
    import fitz

    pdf = fitz.open()
    for index in range(12):
        page = pdf.new_page()
        page.insert_text((72, 72), f"Page {index + 1} content for big pdf test.")
    pdf.save(str(tmp / "big.pdf"))
    ok, out = execute_tool(ctx, "read_pdf", {"path": "big.pdf"})
    check("大 PDF 自动大纲", ok and "大纲" in out and "共 12 页" in out, out[:100])
    check("提示分段读", "pages" in out or "mode" in out)

    print("\n== 6. PPT 分段读（start_slide） ==")
    from pptx import Presentation

    prs = Presentation()
    for index in range(6):
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = f"第{index + 1}页标题"
    prs.save(str(tmp / "big.pptx"))
    ok, out = execute_tool(
        ctx, "read_office",
        {"path": "big.pptx", "mode": "full", "start_slide": 3, "max_slides": 2},
    )
    check("从第 3 页开始读", ok and "第3页标题" in out and "第4页标题" in out, out[:80])
    check("不含第 1 页", "第1页标题" not in out)
    check("给出下一段页号", "start_slide=5" in out, out[-120:])

    print("\n== 7. 压缩包大成员：明确提示只读前 N 字节 ==")
    arc = tmp / "big.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("huge.txt", "A" * 300000)
    ok, out = execute_tool(
        ctx, "read_archive",
        {"path": "big.zip", "action": "read", "member": "huge.txt", "max_bytes": 50000},
    )
    check("大成员提示截断", ok and "只读前" in out and "字节" in out, out[:80])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
