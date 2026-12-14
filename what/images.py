"""图片输入：把本地图片编码成 OpenAI 多模态消息内容。

deepseek-flash 支持图片输入（deepseek-v4-pro 目前仅文本）。
大于 1.5MB 的图片会用 Pillow 自动缩放/压缩，避免请求体过大。
"""

from __future__ import annotations

import base64
import io
import re
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MAX_BYTES = 1_500_000
MAX_SIDE = 2048

_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

_AT_IMAGE = re.compile(
    r'@("[^"]+"|[^\s@]+\.(?:png|jpe?g|webp|gif|bmp))', re.IGNORECASE
)


class ImageError(Exception):
    pass


def is_image_path(raw: str | Path) -> bool:
    return Path(raw).suffix.lower() in IMAGE_EXTS


def _abs(raw: str | Path, workspace: Path | None) -> Path:
    p = Path(str(raw)).expanduser()
    if not p.is_absolute() and workspace is not None:
        p = workspace / p
    return p.resolve()


def _compress(data: bytes) -> tuple[bytes, str, str]:
    """返回 (压缩后字节, mime, 说明)。"""
    try:
        from PIL import Image
    except ImportError as e:  # pragma: no cover
        raise ImageError("图片过大需要压缩，但当前环境没有安装 Pillow") from e
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:
        raise ImageError(f"无法解析图片：{e}") from e
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    if img.mode == "RGBA":
        img = img.convert("RGB")
    w, h = img.size
    scale = min(1.0, MAX_SIDE / max(w, h, 1))
    if scale < 1.0:
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    quality = 85
    buf = io.BytesIO()
    while True:
        buf.seek(0)
        buf.truncate()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        if buf.tell() <= MAX_BYTES or quality <= 35:
            break
        quality -= 10
    return buf.getvalue(), "image/jpeg", f"已压缩 JPEG q={quality} {img.size[0]}x{img.size[1]}"


def encode_image(raw: str | Path, workspace: Path | None = None) -> dict:
    """读取并编码一张图片，返回可直接塞进 messages 的字典。

    无论大小都会先做一次有效性校验（坏图直接报错，避免把垃圾发给模型）；
    超过 1.5MB 或长边超过 2048 时会压缩。
    """
    p = _abs(raw, workspace)
    if not p.is_file():
        raise ImageError(f"图片不存在：{p}")
    mime = _MIME.get(p.suffix.lower())
    if not mime:
        raise ImageError(f"不支持的图片格式 {p.suffix}（支持：{', '.join(sorted(IMAGE_EXTS))}）")
    data = p.read_bytes()
    note = ""

    dims: tuple[int, int] | None = None
    try:
        from PIL import Image
    except ImportError:
        Image = None  # type: ignore[assignment]
        note = "未安装 Pillow，跳过图片校验"
    if Image is not None:
        try:
            with Image.open(io.BytesIO(data)) as im:
                dims = im.size
                im.load()  # 真正解码一次，坏图在这里暴露
        except Exception as e:
            raise ImageError(f"无法解析图片：{e}") from e

    if dims is not None and (len(data) > MAX_BYTES or max(dims) > MAX_SIDE):
        data, mime, note = _compress(data)

    b64 = base64.b64encode(data).decode("ascii")
    return {
        "path": p,
        "data_url": f"data:{mime};base64,{b64}",
        "bytes": len(data),
        "note": note,
        "dims": dims,
    }


def extract_at_images(text: str, workspace: Path | None = None) -> tuple[str, list[str], list[str]]:
    """把文本里的 @图片路径 抽出来。

    返回 (替换后的文本, 找到的绝对路径列表, 找不到的原始 token 列表)。
    """
    found: list[str] = []
    missing: list[str] = []

    def repl(match: re.Match) -> str:
        raw = match.group(1).strip('"')
        p = _abs(raw, workspace)
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            found.append(str(p))
            return f"[图片已附加：{p.name}]"
        missing.append(raw)
        return match.group(0)

    return _AT_IMAGE.sub(repl, text), found, missing


def compress_data_url(data_url: str) -> tuple[str, str]:
    """把聊天消息里的 data URL 图片按 MAX_BYTES/MAX_SIDE 压缩。

    返回 (可能压缩后的 data_url, 说明)；不是图片或压缩失败时原样返回。
    """
    if not isinstance(data_url, str) or not data_url.startswith("data:") or "," not in data_url:
        return data_url, ""
    try:
        _head, b64 = data_url.split(",", 1)
        raw = base64.b64decode(b64, validate=False)
    except Exception:  # noqa: BLE001
        return data_url, ""
    try:
        data, mime, note = _compress(raw)
    except ImageError:
        return data_url, ""
    except Exception:  # noqa: BLE001
        return data_url, ""
    if len(data) >= len(raw):
        return data_url, ""
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}", note


def build_user_content(text: str, images: list[dict]) -> str | list:
    """没有图片时返回纯文本；有图片时返回 OpenAI 多模态 content 数组。"""
    if not images:
        return text
    parts: list[dict] = [{"type": "text", "text": text or "请看这几张图片。"}]
    for im in images:
        parts.append({"type": "image_url", "image_url": {"url": im["data_url"]}})
    return parts


def sanitize_for_log(content: str | list) -> str | list:
    """日志里不要把 base64 图片、API key、口令明文写进去。"""
    if isinstance(content, str):
        return _mask_secrets(content)
    out = []
    for part in content:
        if part.get("type") == "image_url":
            out.append({"type": "image_url", "image_url": {"url": "[base64 图片已省略]"}})
        else:
            out.append(part)
    return out


_SECRET_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "[已隐藏密钥]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1[已隐藏]"),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|token|password|passwd|secret)\s*[=:]\s*)([^\s,;\"']{4,})"
        ),
        r"\1[已隐藏]",
    ),
    (re.compile(r"//([^/\s:@]+):([^/\s@]+)@"), r"//[已隐藏]:[已隐藏]@"),
)


def _mask_secrets(text: str) -> str:
    """把常见密钥/口令形态替换掉（日志、会话记录用）。"""
    masked = text
    for pattern, replacement in _SECRET_PATTERNS:
        masked = pattern.sub(replacement, masked)
    return masked


def strip_images_for_state(messages: list[dict]) -> list[dict]:
    """持久化会话状态时，把图片 base64 换成文字占位，避免状态文件爆掉。"""
    out: list[dict] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    parts.append({"type": "text", "text": "[历史消息中的图片已省略]"})
                else:
                    parts.append(part)
            copy = dict(message)
            copy["content"] = parts
            out.append(copy)
        else:
            out.append(message)
    return out
