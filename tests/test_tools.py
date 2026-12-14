"""工具单元测试（不调模型，纯本地）。

用法：python tests/test_tools.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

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


def call(ctx, tool, args):
    ok, out = execute_tool(ctx, tool, args)
    return ok, out


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_test_"))
    cfg = Config(workspace=tmp, api_key="test")
    ctx = ToolContext(cfg)
    print(f"临时工作目录: {tmp}")

    print("\n== 1. write_file / read_file ==")
    ok, out = call(ctx, "write_file", {"path": "src/a.txt", "content": "第一行\n第二行\n第三行\n"})
    check("新建文件（自动建目录）", ok, out)
    check("文件确实存在", (tmp / "src" / "a.txt").is_file())
    ok, out = call(ctx, "read_file", {"path": "src/a.txt"})
    check("读取带行号", ok and "1| 第一行" in out, "")
    ok, out = call(ctx, "read_file", {"path": "src/a.txt", "offset": 2, "limit": 1})
    check("offset/limit 生效", ok and "2| 第二行" in out and "第三行" not in out, "")

    print("\n== 2. edit_file ==")
    ok, out = call(ctx, "edit_file", {"path": "src/a.txt", "old_string": "第二行", "new_string": "改过的第二行"})
    check("唯一替换成功", ok, out)
    text = (tmp / "src" / "a.txt").read_text(encoding="utf-8")
    check("内容已更新", "改过的第二行" in text and text.count("第二行") == 1)
    ok, out = call(ctx, "edit_file", {"path": "src/a.txt", "old_string": "不存在的文字", "new_string": "x"})
    check("找不到时返回错误", (not ok) and "没有找到" in out, "")

    # 构造重复内容测试唯一性保护
    call(ctx, "write_file", {"path": "dup.txt", "content": "abc\nabc\n"})
    ok, out = call(ctx, "edit_file", {"path": "dup.txt", "old_string": "abc", "new_string": "x"})
    check("重复片段被拒绝", (not ok) and "2 次" in out, "")
    ok, out = call(ctx, "edit_file", {"path": "dup.txt", "old_string": "abc", "new_string": "x", "replace_all": True})
    check("replace_all 生效", ok and (tmp / "dup.txt").read_text(encoding="utf-8").count("x") == 2, "")

    print("\n== 3. list_files / grep ==")
    call(ctx, "write_file", {"path": "src/b.py", "content": "def hello():\n    return 'world'\n"})
    ok, out = call(ctx, "list_files", {"path": ".", "pattern": "**/*.py"})
    check("glob 只列 py", ok and "b.py" in out and "a.txt" not in out, out.replace("\n", " | ")[:80])
    ok, out = call(ctx, "grep", {"pattern": r"def \w+", "include": "*.py"})
    check("grep 命中函数定义", ok and "b.py:1" in out.replace("\\", "/"), out.replace("\n", " ")[:80])
    ok, out = call(ctx, "grep", {"pattern": "完全没有的词xyz"})
    check("grep 无命中", ok and "没有匹配" in out, "")

    print("\n== 4. run_shell ==")
    ok, out = call(ctx, "run_shell", {"command": "echo dsagent-shell-ok"})
    check("shell 执行成功", ok and "dsagent-shell-ok" in out and "exit code: 0" in out, out.replace("\n", " ")[:90])
    ok, out = call(ctx, "run_shell", {"command": "exit 7"})
    check("退出码被捕获", ok and "exit code: 7" in out, "")
    ok, out = call(ctx, "run_shell", {"command": "Write-Output '中文输出测试ABC'"})
    check("中文输出不乱码", ok and "中文输出测试ABC" in out, out.replace("\n", " ")[:80])

    print("\n== 5. 路径沙箱 ==")
    ok, out = call(ctx, "write_file", {"path": "../escape.txt", "content": "x"})
    check("越界写入被拒绝", (not ok) and "越界" in out, "")
    ok, out = call(ctx, "read_file", {"path": "C:/Windows/win.ini"})
    check("越界读取被拒绝", (not ok) and "越界" in out, "")

    print("\n== 5.5 二进制识别 / 中文编码 ==")
    pdf = tmp / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n" + b"\x00" * 20)
    ok, out = call(ctx, "read_file", {"path": "fake.pdf"})
    check("PDF 被识别为二进制并拒绝", (not ok) and "二进制" in out, out[:70])
    gbk = tmp / "gbk.txt"
    gbk.write_bytes("中文测试：基金经理观点".encode("gbk"))
    ok, out = call(ctx, "read_file", {"path": "gbk.txt"})
    check("GBK 中文能正确解码", ok and "基金经理观点" in out, out[:70])

    print("\n== 6. 错误处理 ==")
    ok, out = call(ctx, "no_such_tool", {})
    check("未知工具返回错误", (not ok) and "不存在" in out, "")
    ok, out = call(ctx, "read_file", {})
    check("缺参数返回错误", (not ok) and ("参数不匹配" in out or "参数不合法" in out or "缺少必填参数" in out), "")

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
