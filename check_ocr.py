"""检查离线 OCR 是否可用（模型是否随 wheel 安装、能否断网识别）。

用法：
    python check_ocr.py            # 交互式（结束会暂停）
    python check_ocr.py --no-pause # 脚本/CI 用，不暂停
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

# 编码统一 UTF-8（Windows 控制台/管道默认 GBK 会让中文/✅ 崩）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

REQUIRED_MODELS = (
    "ch_PP-OCRv4_det_infer.onnx",
    "ch_PP-OCRv4_rec_infer.onnx",
    "ch_ppocr_mobile_v2.0_cls_infer.onnx",
)


def pause() -> None:
    if "--no-pause" in sys.argv:
        return
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            input("按回车退出…")
    except (EOFError, KeyboardInterrupt, OSError):
        pass


def main() -> int:
    print("=" * 56)
    print("离线 OCR 自检（rapidocr-onnxruntime）")
    print("=" * 56)
    try:
        import rapidocr_onnxruntime
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        print(f"[x] 没有安装 rapidocr-onnxruntime：{exc}")
        print("    请用离线轮子安装：python install_offline.py")
        pause()
        return 1

    models_dir = pathlib.Path(rapidocr_onnxruntime.__file__).resolve().parent / "models"
    missing = [name for name in REQUIRED_MODELS if not (models_dir / name).is_file()]
    if missing:
        print(f"[x] 模型缺失：{'、'.join(missing)}")
        print(f"    模型目录：{models_dir}")
        print("    不要联网下载：用离线 wheel 重装 rapidocr-onnxruntime==1.4.4，")
        print("    或把 OCR 模型备份 zip 里的 *.onnx 复制回该目录。")
        pause()
        return 1
    print(f"[ok] 模型文件齐全：{models_dir}")
    for name in REQUIRED_MODELS:
        print(f"     {name}  {(models_dir / name).stat().st_size / 1024 / 1024:.1f} MB")

    from PIL import Image, ImageDraw, ImageFont

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="ocr_check_"))
    image = Image.new("RGB", (700, 180), "white")
    draw = ImageDraw.Draw(image)
    font = None
    for name in ("msyh.ttc", "simhei.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(r"C:\\Windows\\Fonts" + "\\" + name, 40)
            break
        except Exception:
            continue
    draw.text((30, 50), "OCR CHECK 12345", fill="black", font=font)
    sample = tmp / "sample.png"
    image.save(sample)

    try:
        engine = RapidOCR()
        result, _ = engine(str(sample))
        text = " ".join(item[1] for item in (result or []) if len(item) >= 2)
    except Exception as exc:  # noqa: BLE001
        print(f"[x] OCR 运行失败：{type(exc).__name__}: {exc}")
        pause()
        return 1
    print(f"[ok] OCR 识别结果：{text.strip()[:80]}")
    ok = "OCR" in text and "12345" in text
    print("=" * 56)
    print("结论：" + ("离线 OCR 可用 ✅" if ok else "OCR 能运行但结果异常，请检查"))
    pause()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
