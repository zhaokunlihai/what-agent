"""造一个真实的测试 PDF：第1页文本、第2页图片、第3页纯扫描件。"""
import fitz
from PIL import Image, ImageDraw, ImageFont

FONT_PATH = "C:/Windows/Fonts/msyh.ttc"


def font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except OSError:
        return ImageFont.load_default()


def make_image(width: int, height: int, lines: list[tuple[str, tuple[int, int, int], int]]) -> "Image.Image":
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    y = 40
    for text, color, size in lines:
        draw.text((45, y), text, fill=color, font=font(size))
        y += size + 40
    return img


# 第 2 页：带观点的图片
make_image(1000, 460, [
    ("内部观点 · 图片版", (0, 0, 0), 40),
    ("重点标的：某锂矿公司（002XXX）", (0, 0, 180), 34),
    ("图片内编号：6789", (180, 0, 0), 34),
]).save("demo/_p2.png")

# 第 3 页：纯扫描件（整页图片，没有文本层）
make_image(1000, 1450, [
    ("扫描件 · 风险提示", (0, 0, 0), 46),
    ("该股票已于 10 月 22 日暴雷", (200, 0, 0), 38),
    ("扫描件编号：8877", (0, 0, 0), 38),
]).save("demo/_p3.png")

doc = fitz.open()
page1 = doc.new_page()
try:
    page1.insert_text(
        (72, 110),
        "第一页 文本层：基金经理张三本周看好新能源上游。",
        fontsize=16,
        fontname="china-s",
    )
except Exception:
    page1.insert_text((72, 110), "Page1 text: bullish on new-energy upstream.", fontsize=16)

page2 = doc.new_page()
page2.insert_image(fitz.Rect(50, 60, 550, 290), filename="demo/_p2.png")

page3 = doc.new_page()
page3.insert_image(fitz.Rect(60, 60, 560, 790), filename="demo/_p3.png")

doc.save("demo/研报.pdf")
doc.close()
print("已生成 demo/研报.pdf")
