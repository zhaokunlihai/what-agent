"""离线 OCR（rapidocr）工具测试。"""
from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent.config import Config
from dsagent.tools import ToolContext, ToolError, tool_ocr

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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_ocr_"))
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)

    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1100, 360), "white")
    draw = ImageDraw.Draw(image)
    font = None
    for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc"):
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts" + "\\" + name, 42)
            break
        except Exception:
            continue
    draw.text((40, 50), "客户适当性材料清单", fill="black", font=font)
    draw.text((40, 150), "姓名：张三  风险等级：R3", fill="black", font=font)
    draw.text((40, 250), "日期：2026-12-02  金额：1,234.56 元", fill="black", font=font)
    png = tmp / "scan.png"
    image.save(png)
    pdf = tmp / "scan.pdf"
    image.save(pdf, "PDF", resolution=150)

    result = tool_ocr(ctx, "scan.png")
    check("图片 OCR 含关键字", all(k in result for k in ("适当性", "张三", "R3")), result[:80].replace("\n", " | "))
    out = tmp / "output" / "ocr" / "scan.md"
    check("图片结果已保存", out.is_file())

    result2 = tool_ocr(ctx, "scan.pdf")
    check("PDF OCR 含页码", "第 1 页" in result2, result2[:40])
    check("PDF OCR 含关键字", "2026-12-02" in result2 and "1,234.56" in result2)

    folder = tmp / "扫描件"
    folder.mkdir()
    image.save(folder / "a.png")
    image.save(folder / "b.png")
    result3 = tool_ocr(ctx, "扫描件")
    check("文件夹批量统计", "2 个文件" in result3)
    check("批量输出文件", (tmp / "output" / "ocr" / "a.md").is_file() and (tmp / "output" / "ocr" / "b.md").is_file())

    try:
        tool_ocr(ctx, "不存在.png")
        check("不存在报错", False)
    except ToolError:
        check("不存在报错", True)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
