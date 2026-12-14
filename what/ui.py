"""终端 UI：流式输出、工具调用可视化、操作确认。"""

from __future__ import annotations

import sys

from rich.console import Console

from .config import Config


class UI:
    def __init__(self, color: bool = True, show_thinking: bool = False) -> None:
        self.console = Console(no_color=not color, highlight=False, soft_wrap=True)
        self.show_thinking = show_thinking
        self._streaming = False

    # ---------- 基础渲染 ----------
    def _end_stream(self) -> None:
        if self._streaming:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._streaming = False

    def text_stream(self, piece: str) -> None:
        """流式输出正文，不走 rich（避免 markdown/emoji 在 Windows 控制台炸掉）。"""
        if not piece:
            return
        sys.stdout.write(piece)
        sys.stdout.flush()
        self._streaming = True

    def thinking_stream(self, piece: str) -> None:
        if not piece or not self.show_thinking:
            return
        if not self._streaming_thinking:
            sys.stdout.write("\n[思考] ")
        self._streaming_thinking = True
        sys.stdout.write(piece)
        sys.stdout.flush()

    _streaming_thinking = False

    def _stop_thinking(self) -> None:
        if self._streaming_thinking:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._streaming_thinking = False

    # ---------- 结构性输出 ----------
    def banner(self, cfg: Config) -> None:
        c = self.console
        c.print()
        c.print("[bold cyan]dsagent[/bold cyan] [dim]· 命令行编码 Agent[/dim]")
        c.print(f"[dim]模型 {cfg.model}  ·  接口 {cfg.base_url}[/dim]")
        c.print(f"[dim]工作目录 {cfg.workspace}[/dim]")
        c.print("[dim]直接输入任务；/help 看命令；/exit 退出；Ctrl+C 中断当前回合[/dim]")
        c.print()

    def tool_start(self, name: str, args_preview: str) -> None:
        self._end_stream()
        self._stop_thinking()
        self.console.print(f"[magenta]⚙ {name}[/magenta] [dim]{args_preview}[/dim]")

    def tool_result(self, ok: bool, preview: str) -> None:
        style = "green" if ok else "red"
        mark = "✓" if ok else "✗"
        self.console.print(f"  [{style}]{mark}[/{style}] [dim]{preview}[/dim]")

    def info(self, msg: str) -> None:
        self.finish()
        self.console.print(f"[cyan]{msg}[/cyan]")

    def warn(self, msg: str) -> None:
        self.finish()
        self.console.print(f"[yellow]⚠ {msg}[/yellow]")

    def error(self, msg: str) -> None:
        self.finish()
        self.console.print(f"[bold red]✗ {msg}[/bold red]")

    def ask(self, question: str, options: list[str] | None = None,
            allow_custom: bool = True) -> None:
        """v68 决策卡：把结构化提问展示给用户（Web 控制台渲染成可点卡片）。"""
        self.finish()
        self.console.print(f"[cyan]🤔 {question}[/cyan]")
        for index, item in enumerate(options or [], 1):
            self.console.print(f"  {index}) {item}")
        if allow_custom:
            self.console.print("  （也可以直接输入自己的答案）")

    def finish(self) -> None:
        """结束流式输出：补一个换行。"""
        self._end_stream()
        self._stop_thinking()

    def usage_line(self, prompt_tokens: int, completion_tokens: int) -> None:
        self._end_stream()
        if prompt_tokens or completion_tokens:
            self.console.print(
                f"[dim]tokens: {prompt_tokens} in / {completion_tokens} out[/dim]"
            )

    def stats_line(self, text: str) -> None:
        """运行指标行（--stats 或 DSAGENT_SHOW_STATS=1 时显示）。"""
        self._end_stream()
        if text:
            self.console.print(f"[dim]{text}[/dim]")

    # ---------- 图片 / MCP / 子 agent ----------
    def images_attached(self, images: list[dict]) -> None:
        for im in images:
            note = f"（{im['note']}）" if im.get("note") else ""
            self.console.print(
                f"[cyan]图片[/cyan] [dim]{im['path']}  {im['bytes'] // 1024} KB{note}[/dim]"
            )

    def mcp_ready(self, lines: list[str], tool_count: int) -> None:
        if tool_count:
            self.console.print(f"[magenta]MCP[/magenta] [dim]已加载 {tool_count} 个外部工具[/dim]")
        for line in lines:
            self.console.print(f"[dim]  · {line}[/dim]")

    def parallel_start(self, count: int) -> None:
        self.finish()
        self.console.print(f"[dim]⚡ 并行执行 {count} 个只读操作[/dim]")

    def subagent_start(self, depth: int, description: str) -> None:
        self.finish()
        pad = "  " * max(0, depth - 1)
        self.console.print(f"[blue]{pad}┌─ 子 agent d{depth}：{description}[/blue]")

    def subagent_end(self, description: str, prompt_tokens: int, completion_tokens: int) -> None:
        self.finish()
        self.console.print(
            f"[blue]└─ 子 agent 完成：{description}"
            f"（{prompt_tokens} in / {completion_tokens} out）[/blue]"
        )

    # ---------- 交互 ----------
    def prompt(self, hint: str = "你") -> str:
        self._end_stream()
        self._stop_thinking()
        self.console.print()
        try:
            return input(f"{hint} > ")
        except EOFError:
            raise

    def approve(self, action: str, detail: str) -> str:
        """返回 yes / no / always。"""
        self._end_stream()
        self._stop_thinking()
        c = self.console
        # 非交互环境（管道/脚本）下不要傻等：直接拒绝并提示可用 -y
        if not sys.stdin.isatty():
            c.print(f"[yellow]⚠ 非交互环境，自动拒绝 {action}（需要自动允许请加 -y）[/yellow]")
            return "no"
        c.print()
        c.print(f"[bold yellow]⚠ 需要确认[/bold yellow] [bold]{action}[/bold]")
        if detail:
            for line in detail.splitlines()[:12]:
                c.print(f"[dim]  {line}[/dim]")
        while True:
            try:
                ans = input("  [y]允许  [n]拒绝  [a]本会话全部允许 > ").strip().lower()
            except EOFError:
                return "no"
            if ans in ("", "y", "yes"):
                return "yes"
            if ans in ("n", "no"):
                return "no"
            if ans in ("a", "all"):
                return "always"
            c.print("[dim]请输入 y / n / a[/dim]")
