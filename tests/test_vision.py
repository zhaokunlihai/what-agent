"""多模态看图：read_pdf 扫描页 + read_image 图片工具测试。"""
from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config
from what.tools import ToolContext, ToolError, tool_read_image, tool_read_pdf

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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_vision_"))
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)

    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 300), "white")
    draw = ImageDraw.Draw(image)
    font = None
    for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc"):
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts" + "\\" + name, 40)
            break
        except Exception:
            continue
    draw.text((40, 60), "扫描件测试：客户适当性 12 项", fill="black", font=font)
    png = tmp / "scan.png"
    image.save(png)
    pdf = tmp / "scan.pdf"
    image.save(pdf, "PDF", resolution=150)

    # 扫描 PDF：自动渲染页图片给模型
    result = tool_read_pdf(ctx, "scan.pdf")
    check("扫描PDF已附图片", "已附上" in result, result[:80].replace("\n", " | "))
    check("扫描PDF注入1张", len(ctx.images_out) == 1, str(len(ctx.images_out)))
    check("data_url 合法", ctx.images_out and ctx.images_out[0].get("data_url", "").startswith("data:image/"))
    ctx.images_out = []

    # 独立图片
    result2 = tool_read_image(ctx, "scan.png")
    check("图片工具附图片", "已附上 1 张图片" in result2, result2[:60].replace("\n", " | "))
    check("图片注入1张", len(ctx.images_out) == 1)
    ctx.images_out = []

    # 多张 + 上限
    result3 = tool_read_image(ctx, "scan.png, scan.png, scan.png")
    check("多张图片", len(ctx.images_out) == 3, str(len(ctx.images_out)))
    ctx.images_out = []
    tool_read_image(ctx, "scan.png, scan.png", max_images=1)
    check("max_images 生效", len(ctx.images_out) == 1, str(len(ctx.images_out)))
    ctx.images_out = []

    try:
        tool_read_image(ctx, "不存在.png")
        check("不存在报错", False)
    except ToolError:
        check("不存在报错", True)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
