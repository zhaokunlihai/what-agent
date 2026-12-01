"""示例 MCP 服务器（stdio 传输），用来验证 MCP 接入是否正常。

它本身就是一个标准的 MCP 服务，别的 MCP 客户端（Claude Desktop、Cline 等）也能连。
"""

from __future__ import annotations

from datetime import datetime

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("demo-tools", log_level="WARNING")


@mcp.tool()
def add(a: int, b: int) -> int:
    """计算两个整数之和。"""
    return a + b


@mcp.tool()
def get_time() -> str:
    """返回当前本机时间（ISO 8601 格式）。"""
    return datetime.now().isoformat(timespec="seconds")


@mcp.tool()
def echo(text: str) -> str:
    """原样返回传入的文本，用于测试链路。"""
    return f"echo: {text}"


@mcp.tool()
def text_stats(text: str) -> str:
    """统计文本的字符数、行数、词数，返回 JSON 字符串。"""
    import json

    return json.dumps(
        {
            "chars": len(text),
            "lines": text.count("\n") + 1,
            "words": len(text.split()),
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    # FastMCP 默认就是 stdio 传输
    mcp.run()
