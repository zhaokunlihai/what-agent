"""环境感知 / 长期记忆 / 智能路径解析测试。

用法：python tests/test_smart.py
"""

from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402
from what.context import (  # noqa: E402
    append_memory,
    env_hint,
    load_memory,
    memory_path,
    workspace_snapshot,
)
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


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_smart_"))
    (tmp / "src").mkdir()
    (tmp / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp / "README.md").write_text("# 测试项目\n", encoding="utf-8")
    (tmp / "demo").mkdir()
    (tmp / "demo" / "研报.pdf").write_bytes(b"%PDF-1.4\n%fake\n")
    for i in range(3):
        (tmp / ("data_%d.txt" % i)).write_text("x" * (i + 1), encoding="utf-8")

    cfg = Config(workspace=tmp, api_key="test")
    ctx = ToolContext(cfg)
    print(f"临时工作区: {tmp}")

    print("\n== 1. 环境快照 ==")
    snapshot = workspace_snapshot(cfg)
    print("  快照内容:")
    for line in snapshot.splitlines():
        print("    " + line)
    check("包含顶层目录", "src/" in snapshot)
    check("包含关键文件", "README.md" in snapshot)
    check("包含工具链", "Python" in snapshot and "PowerShell" in snapshot)
    check("包含最近修改文件", "最近修改" in snapshot)
    check("不包含被忽略目录", ".sessions" not in snapshot)

    print("\n== 2. 长期记忆 ==")
    check("初始没有记忆", load_memory(cfg) == "")
    msg = append_memory(cfg, "这个项目的输出文件统一放 output/ 目录")
    check("写入成功", "已写入" in msg, msg)
    check("文件已创建", memory_path(cfg).is_file())
    memory = load_memory(cfg)
    check("能读回", "output/" in memory, memory)
    append_memory(cfg, "所有脚本必须兼容 PowerShell 5.1")
    check("追加不覆盖", "PowerShell 5.1" in load_memory(cfg) and "output/" in load_memory(cfg))
    # 去重 + 日期规范化
    append_memory(cfg, "[2026-10-30] 这个项目的输出文件统一放 output/ 目录")
    memory_now = load_memory(cfg)
    check("不会重复记录同一条约定", memory_now.count("统一放 output/") == 1, memory_now[-120:])
    check("不会出现双日期前缀", "[2026-10-30] [2026-10-30]" not in memory_now)
    check("环境摘要提到记忆", "有" in env_hint(cfg))

    print("\n== 3. remember 工具 ==")
    ok, out = execute_tool(ctx, "remember", {"note": "基金经理观点 PDF 统一走 read_pdf，不要用 read_file"})
    check("工具调用成功", ok, out[:60])
    check("内容进入 AGENTS.md", "read_pdf" in load_memory(cfg))

    print("\n== 4. 智能路径解析（模糊路径） ==")
    ok, out = execute_tool(ctx, "read_file", {"path": "main.py"})
    check("只给文件名也能找到", ok and "print" in out, out[:60])
    ok, out = execute_tool(ctx, "read_file", {"path": "不存在.txt"})
    check("找不到时返回候选/同类文件", (not ok) and ("是不是要找" in out or "最近的" in out), out[:100])
    ok, out = execute_tool(ctx, "read_file", {"path": "main.py"})
    check("正常路径不受影响", ok, out[:40])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    if FAIL:
        print("\n（失败明细见上）")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
