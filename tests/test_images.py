"""图片输入模块测试（不调模型）。

用法：python tests/test_images.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.images import (  # noqa: E402
    ImageError,
    build_user_content,
    encode_image,
    extract_at_images,
    is_image_path,
)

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
    from PIL import Image

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_img_"))
    print(f"临时目录: {tmp}")

    # 小图
    small = tmp / "small.png"
    Image.new("RGB", (120, 80), (30, 120, 200)).save(small)

    print("\n== 1. 基本编码 ==")
    check("图片扩展名识别", is_image_path("a.PNG") and not is_image_path("a.txt"))
    enc = encode_image(small)
    check("返回 data url", enc["data_url"].startswith("data:image/png;base64,"), str(enc["path"]))
    check("记录字节数", enc["bytes"] > 0, f"{enc['bytes']} bytes")
    check("小图不压缩", enc["note"] == "", enc["note"])

    print("\n== 2. 大图自动压缩 ==")
    big = tmp / "big.png"
    Image.new("RGB", (4000, 3000), (200, 30, 30)).save(big)
    enc_big = encode_image(big)
    check("大图被压缩成 JPEG", enc_big["data_url"].startswith("data:image/jpeg;base64,"), enc_big["note"])
    check("压缩后有说明", "压缩" in enc_big["note"], enc_big["note"])
    check("压缩后体积可控", enc_big["bytes"] <= 1_500_000, f"{enc_big['bytes']} bytes")

    print("\n== 3. 多模态消息构造 ==")
    content = build_user_content("这是啥", [enc])
    check("无图片时返回字符串", isinstance(build_user_content("hi", []), str))
    check("有图片时是数组", isinstance(content, list), str(type(content)))
    check("第一段是 text", content[0]["type"] == "text" and content[0]["text"] == "这是啥")
    check("第二段是 image_url", content[1]["type"] == "image_url")

    print("\n== 4. 文本里的 @图片 提取 ==")
    text, found, missing = extract_at_images(f"看下 @{small.name} 和 @nope.png 这两张", tmp)
    check("找到存在的图片", len(found) == 1, str(found))
    check("记录不存在的图片", len(missing) == 1 and missing[0] == "nope.png", str(missing))
    check("文本被替换标记", "图片已附加" in text, text)
    text2, found2, missing2 = extract_at_images("没有图片的普通文字 @abc", tmp)
    check("普通文字不受影响", text2 == "没有图片的普通文字 @abc" and not found2 and not missing2)

    print("\n== 5. 错误处理 ==")
    try:
        encode_image(tmp / "不存在.png")
        check("不存在的图片应报错", False)
    except ImageError as e:
        check("不存在的图片应报错", "不存在" in str(e), str(e))
    bad = tmp / "x.gif"
    bad.write_bytes(b"not a real gif")
    try:
        encode_image(bad)
        check("坏图应报错", False)
    except ImageError as e:
        check("坏图应报错", "无法解析" in str(e), str(e))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
