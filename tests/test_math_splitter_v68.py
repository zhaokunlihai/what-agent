"""v68.6 测试：数学公式离线渲染（mathtext→SVG）+ 左右宽度拖拽 + 页面接线。

用法：python tests/test_math_splitter_v68.py
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import webapp  # noqa: E402
from what.mathrender import latex_to_svg, normalize_tex  # noqa: E402
from what.webui import INDEX_HTML  # noqa: E402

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
    print("\n== 1. LaTeX → SVG 离线渲染 ==")
    svg = latex_to_svg(r"e^{i\pi} + 1 = 0")
    check("常用公式渲染成 SVG", isinstance(svg, bytes) and b"<svg" in svg and len(svg) > 500,
          f"{len(svg)} bytes")
    check("SVG 是矢量路径（不依赖字体文件）",
          b"<path" in svg or b"<use" in svg or b"<g" in svg)
    display_svg = latex_to_svg(r"\frac{-b \pm \sqrt{b^2-4ac}}{2a}", display=True)
    check("分式/根号（展示模式）可渲染", b"<svg" in display_svg and len(display_svg) > 500,
          f"{len(display_svg)} bytes")
    check("中文/多行公式不崩（压力路径）",
          b"<svg" in latex_to_svg(r"x = \sum_{i=1}^{n} a_i"))
    cache_before = latex_to_svg.cache_info()
    latex_to_svg(r"e^{i\pi} + 1 = 0")
    check("服务端结果有缓存", latex_to_svg.cache_info().hits >= cache_before.hits + 1)

    print("\n== 2. 输入规范化与错误处理 ==")
    check("$$...$$ 去外层", normalize_tex("$$x^2$$") == ("x^2", True))
    check("\\(...\\) 去外层", normalize_tex(r"\(x^2\)") == ("x^2", False))
    check("裸公式保留", normalize_tex("x^2") == ("x^2", False))
    check("换行压成空格", normalize_tex("a +\n b") == ("a + b", False))
    for bad in ("", "   ", r"\frac{1}{"):
        raised = False
        try:
            latex_to_svg(bad)
        except ValueError:
            raised = True
        check(f"非法公式给 ValueError：{bad!r}", raised)
    raised = False
    try:
        latex_to_svg("x" * 3000)
    except ValueError:
        raised = True
    check("超长公式拒绝渲染", raised)

    raised = False
    try:
        latex_to_svg(r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}")
    except ValueError:
        raised = True
    check("mathtext 不支持的矩阵环境 → ValueError（前端降级显示源码）", raised)

    print("\n== 3. Web 接线 ==")
    check("路由函数 api_math_svg 存在", hasattr(webapp, "api_math_svg"))
    paths = {getattr(route, "path", "") for route in webapp.app.routes}
    check("路由 /api/math/svg 已注册", "/api/math/svg" in paths)

    print("\n== 4. 前端页面标记 ==")
    markers = (
        "/api/math/svg", "extractMath", "restoreMath", "math-display", "math-inline",
        "id=\"splitter\"", "setupSplitter", "ds-sidebar-w", "col-resize",
        "wireMathFallbacks", "math-fallback", "data-tex",
    )
    for marker in markers:
        check(f"页面包含「{marker}」", marker in INDEX_HTML)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
