"""v68.6 数学公式离线渲染：LaTeX（子集）→ SVG，基于 matplotlib mathtext。

为什么不用 KaTeX/MathJax：
- 内网/离线环境不能依赖 CDN；KaTeX 还需要 woff2 字体文件（二进制）一起分发；
- matplotlib 已随项目安装，mathtext 支持常用公式（分式、根号、上下标、希腊字母、求和/积分、矩阵等），
  且 ``svg.fonttype=path`` 把字形转成矢量路径，不依赖任何字体文件；
- Web 端只在消息渲染后把公式替换成 ``<img src="/api/math/svg?...">``，服务端带缓存。

限制：不是完整 LaTeX（复杂宏包/环境不支持）；超长公式会拒绝，避免拖垮渲染。
"""

from __future__ import annotations

import functools
import io
import re

MAX_TEX_CHARS = 2000
_CACHE_SIZE = 512

# 必须在导入 pyplot 前设置 Agg，避免在无显示环境里初始化失败
import matplotlib

matplotlib.use("Agg")

from matplotlib import rcParams  # noqa: E402
from matplotlib.font_manager import FontProperties  # noqa: E402
from matplotlib.mathtext import math_to_image  # noqa: E402

# Computer Modern：接近 LaTeX 经典排版；path 输出 = 不依赖字体文件
rcParams["mathtext.fontset"] = "cm"
rcParams["svg.fonttype"] = "path"

_WRAPPERS = (
    (re.compile(r"^\$\$(.*)\$\$$", re.S), True),
    (re.compile(r"^\\\[(.*)\\\]$", re.S), True),
    (re.compile(r"^\$(.*)\$$", re.S), False),
    (re.compile(r"^\\\((.*)\\\)$", re.S), False),
)


def normalize_tex(tex: str) -> tuple[str, bool]:
    """去掉外层分隔符，返回 (公式主体, 是否展示模式)；换行压成空格。"""
    text = (tex or "").strip()
    display = False
    for pattern, is_display in _WRAPPERS:
        match = pattern.match(text)
        if match:
            text = match.group(1).strip()
            display = is_display
            break
    text = re.sub(r"\s+", " ", text).strip()
    return text, display


@functools.lru_cache(maxsize=_CACHE_SIZE)
def latex_to_svg(tex: str, display: bool = False) -> bytes:
    """把 LaTeX 公式渲染成 SVG 字节；非法/超长公式抛 ValueError。"""
    cleaned, wrapper_display = normalize_tex(tex)
    display = bool(display or wrapper_display)
    if not cleaned:
        raise ValueError("公式为空")
    if len(cleaned) > MAX_TEX_CHARS:
        raise ValueError(f"公式过长（>{MAX_TEX_CHARS} 字符）")
    font_size = 20 if display else 16
    buffer = io.BytesIO()
    try:
        math_to_image(
            f"${cleaned}$",
            buffer,
            prop=FontProperties(size=font_size),
            format="svg",
        )
    except Exception as exc:  # noqa: BLE001 - matplotlib 的解析异常类型不稳定
        raise ValueError(f"公式解析失败：{exc}") from exc
    svg = buffer.getvalue()
    if not svg.lstrip().startswith(b"<?xml") and b"<svg" not in svg:
        raise ValueError("公式渲染结果为空")
    return svg


def clear_cache() -> None:
    latex_to_svg.cache_clear()
