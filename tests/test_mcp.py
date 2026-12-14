"""MCP 客户端集成测试：真的拉起一个 stdio MCP 服务器并调用工具。

用法：python tests/test_mcp.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.mcp_client import MCPManager  # noqa: E402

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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_mcp_"))
    cfg_path = tmp / "mcp.json"
    cfg_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "demo": {
                        "command": sys.executable,
                        "args": [str(ROOT / "examples" / "demo_mcp_server.py")],
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"临时配置: {cfg_path}")

    manager = MCPManager(cfg_path, project_root=ROOT, python_exe=sys.executable, workspace=tmp)
    print("正在启动 MCP 服务器…")
    manager.start()
    try:
        print("\n== 1. 连接与工具发现 ==")
        lines = manager.status_lines()
        print("  状态: " + " | ".join(lines))
        check("服务器已连接", manager.connected.get("demo") is True, str(manager.errors.get("demo", "")))
        names = [t["qualified"] for t in manager.tools]
        print(f"  发现工具: {names}")
        check("发现 4 个工具", len(names) == 4, str(names))
        check("工具名格式正确", "mcp__demo__add" in names, str(names))
        check("schema 转成 function 定义", any(
            s["function"]["name"] == "mcp__demo__add" for s in manager.schemas()
        ))

        print("\n== 2. 调用 add ==")
        ok, out = manager.call("mcp__demo__add", {"a": 12, "b": 30})
        check("add 调用成功", ok and "42" in out, out)

        print("\n== 3. 调用 get_time ==")
        ok, out = manager.call("mcp__demo__get_time", {})
        check("get_time 返回时间", ok and len(out) >= 19 and "T" in out, out)

        print("\n== 4. 调用 text_stats ==")
        ok, out = manager.call("mcp__demo__text_stats", {"text": "你好\n世界"})
        check("返回 JSON 统计", ok and '"chars"' in out and '"lines": 2' in out, out)

        print("\n== 5. 错误处理 ==")
        ok, out = manager.call("mcp__demo__不存在的工具", {})
        check("未知工具报错", (not ok) and "不存在" in out, out)

    finally:
        manager.stop()
        print("\n已关闭 MCP 连接")

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
