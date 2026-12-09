"""Web 控制台页面回归测试：内联 JS 必须能被浏览器解析。

历史 bug：INDEX_HTML 是普通三引号字符串，JS 里写单反斜杠 \n 会被 Python
转成真实换行，导致整个 <script> 语法错误——页面能显示但按钮全没反应。
这里用 node --check 校验实际下发页面的 JS（等价于浏览器解析）。

用法：python tests/test_webapp.py
"""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dsagent.webapp import INDEX_HTML  # noqa: E402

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
    print("\n== 1. 页面基础内容 ==")
    for keyword in ("what", "输入任务", "发送", "自动允许", "新会话", "模型"):
        check(f"页面包含「{keyword}」", keyword in INDEX_HTML)

    print("\n== 2. 内联 JS 语法（浏览器视角） ==")
    match = re.search(r"<script>(.*?)</script>", INDEX_HTML, re.S)
    js = match.group(1) if match else ""
    check("找到 script 块", bool(js), f"{len(js)} 字符")

    node = shutil.which("node")
    if node:
        script = pathlib.Path(tempfile.gettempdir()) / "dsagent_webapp_check.js"
        script.write_text(js, encoding="utf-8")
        proc = subprocess.run([node, "--check", str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        check("node --check 通过（无语法错误）", proc.returncode == 0,
              (proc.stderr or "")[:200].replace("\n", " "))
        if proc.returncode != 0:
            for line in (proc.stderr or "").splitlines()[:6]:
                print("      ", line)
        script.unlink(missing_ok=True)
    else:
        # 没有 node 时退而求其次：检查单引号字符串里没有裸换行
        bad = [line for line in js.splitlines() if re.match(r"^\s*'[^']*$", line)]
        check("环境无 node，退化为裸换行检查", not bad, str(bad[:3]))

    print("\n== 3. API 路由函数存在 ==")
    from dsagent import webapp

    for name in ("index", "api_chat", "api_info", "api_reset", "api_model_apply"):
        check(f"路由函数 {name}", hasattr(webapp, name))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
