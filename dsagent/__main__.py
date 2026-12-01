"""dsagent 入口：`python -m dsagent [任务] [-y] [-m 模型] [-i 图片] [--resume ID]`"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from . import sessions as sess
from .config import is_intranet_url, load_config
from .context import env_hint, memory_path
from .images import ImageError, build_user_content, encode_image, extract_at_images
from .llm import friendly_llm_error
from .loop import Agent
from .mcp_client import MCPManager
from .modelconfig import mask_key, normalize_base_url
from .ui import UI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VISION_MODELS = {"deepseek-flash"}

_HELP = """[bold]可用命令[/bold]
  /help              显示帮助
  /exit /quit        退出
  /clear             清空对话上下文（保留系统提示；会话 ID 不变）
  /model [名字]       查看当前模型/接口，或切换模型名
  /endpoint <url> [key]  切换模型服务地址（和 token key）
  /image <路径>       把本地图片加入下一条消息（可多张）
  /images            查看待发送的图片
  /clear-images      清空待发送图片
  /mcp               查看 MCP 服务器与外部工具状态
  /sessions          列出最近的会话
  /resume <会话ID>    切换到另一个会话（/resume latest 恢复最近一次）
  /save              立即保存当前会话
  /id                显示当前会话 ID
  /memory            查看 AGENTS.md 长期记忆
  /skills            列出可用技能（Skill）
  /compact           手动压缩上下文（把较早的对话摘要掉，省 token）
  /stats             查看运行指标（轮数/步数/工具调用/耗时/token）
  /allow [工具名]     本会话允许写操作/执行命令（不带参数=全部允许）
  直接输入文字        交给 agent 执行（也可以在文字里写 @图片路径）

[bold]启动参数[/bold]
  -m deepseek-flash | deepseek-v4-pro   选择模型（默认 flash，支持图片）
  -y                    自动允许写文件 / 执行命令 / 调用 MCP 工具
  -i 图片路径           一次性任务附带图片（可重复，也支持文字里 @图片）
  -c, --continue        接着最近一次会话继续
  --resume <会话ID>      恢复指定会话
  --list-sessions       列出历史会话后退出
  --show-thinking       显示模型思考过程
  -C 路径               指定工作目录
  --allow-outside       允许访问工作目录之外的文件
  --max-steps N         单轮最多工具调用轮数（默认 25）
  --mcp-config 路径     MCP 配置文件（默认项目根目录 mcp.json）
  --no-mcp              本次不加载 MCP
  --compact-at N        上下文达到 N token 时自动压缩（默认 150000）
  --no-compact          关闭自动压缩
  --no-parallel         关闭只读工具并行执行
  --skill NAME          启动时预加载技能（可重复）
"""


def _fix_console_encoding() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dsagent",
        description="dsagent —— 命令行编码 Agent（DeepSeek / OpenAI 兼容，支持 MCP、子 agent、图片、会话恢复）",
    )
    p.add_argument("task", nargs="*", help="一次性执行的任务；不填则进入交互模式")
    p.add_argument("-m", "--model", default=None, help="模型名，默认 deepseek-flash")
    p.add_argument("--base-url", default=None, help="OpenAI 兼容接口地址")
    p.add_argument("--api-key", default=None, help="API Key（默认读 .env / 环境变量）")
    p.add_argument("--max-steps", type=int, default=None, help="单轮最大工具轮数（默认 60）")
    p.add_argument("--stats", action="store_true", help="每轮结束显示运行指标（步数/工具/耗时）")
    p.add_argument("--max-tokens", type=int, default=None, help="单次回复最大 token")
    p.add_argument("-y", "--yes", action="store_true", help="自动允许所有写文件/执行命令/MCP 调用")
    p.add_argument("-i", "--image", action="append", default=[], metavar="PATH",
                   help="附带图片（可重复）")
    p.add_argument("-c", "--continue", dest="continue_last", action="store_true",
                   help="接着最近一次会话继续")
    p.add_argument("--resume", default=None, metavar="会话ID", help="恢复指定会话")
    p.add_argument("--list-sessions", action="store_true", help="列出历史会话后退出")
    p.add_argument("--show-thinking", action="store_true", help="显示思考过程")
    p.add_argument("--no-thinking", action="store_true",
                   help="关闭模型思考模式（内网 Qwen3 推荐；由服务端 chat_template 支持）")
    p.add_argument("--thinking", action="store_true",
                   help="强制开启思考模式（覆盖 .env 设置）")
    p.add_argument("--allow-outside", action="store_true", help="允许访问工作目录之外")
    p.add_argument("--compact-at", type=int, default=None,
                   help="上下文达到多少 token 时自动压缩（默认 150000 或窗口的 55%%）")
    p.add_argument("--context-window", type=int, default=None,
                   help="模型上下文窗口 tokens（如 32768 / 131072）；设置后压缩阈值自动按 55%% 算")
    p.add_argument("--no-compact", action="store_true", help="关闭上下文自动压缩")
    p.add_argument("--no-parallel", action="store_true", help="关闭只读工具并行执行")
    p.add_argument("--skill", action="append", default=[], metavar="NAME",
                   help="启动时预加载技能（可重复）")
    p.add_argument("--offline", action="store_true",
                   help="离线模式：强制模型地址必须是本机/内网地址（内网部署用）")
    p.add_argument("-C", "--cwd", default=None, help="工作目录")
    p.add_argument("--mcp-config", default=None, help="MCP 配置文件路径（默认 mcp.json）")
    p.add_argument("--no-mcp", action="store_true", help="不加载 MCP 服务器")
    p.add_argument("--batch", default=None, metavar="PATH",
                   help="批量模式：任务文件(.jsonl/.csv/.txt/目录)，或上次的批量结果目录（断点续跑）")
    p.add_argument("--batch-out", default=None, help="批量结果目录（默认 output/batch-<时间>）")
    p.add_argument("--batch-no-resume", action="store_true", help="批量模式不跳过已完成任务")
    p.add_argument("--batch-max", type=int, default=0, help="批量模式最多跑多少条（0=全部）")
    p.add_argument("--stress", action="store_true",
                   help="真实模型压测：跑一组固定任务（真实调用模型），生成报告")
    p.add_argument("--stress-out", default=None, help="压测报告目录（默认 output/stress-<时间>）")
    p.add_argument("--stress-limit", type=int, default=0, help="压测只跑前 N 个任务（0=全部）")
    p.add_argument("--no-color", action="store_true", help="关闭彩色输出")
    p.add_argument("--version", action="version", version=f"dsagent {__version__}")
    return p


def _prepare_content(text: str, extra_paths: list[str], cfg, ui: UI):
    """把文字 + 图片变成发给模型的内容（纯文本或多模态数组）。"""
    cleaned, found, missing = extract_at_images(text, cfg.workspace)
    for m in missing:
        ui.warn(f"图片不存在，已忽略：{m}")

    images: list[dict] = []
    for raw in list(extra_paths) + found:
        try:
            images.append(encode_image(raw, cfg.workspace))
        except ImageError as e:
            ui.warn(str(e))
    if not images:
        return cleaned

    ui.images_attached(images)
    if cfg.model not in VISION_MODELS:
        ui.warn(f"当前模型 {cfg.model} 可能不支持图片输入（推荐 deepseek-flash）")
    return build_user_content(cleaned, images)


def main(argv: list[str] | None = None) -> int:
    _fix_console_encoding()
    args = build_parser().parse_args(argv)

    # 只列会话：不需要 API Key
    if args.list_sessions:
        print(sess.format_metas(sess.list_metas(15)))
        return 0

    cfg = load_config(
        api_key=args.api_key,
        base_url=args.base_url,
        model=args.model,
        max_steps=args.max_steps,
        max_tokens=args.max_tokens,
        workspace=args.cwd,
        auto_approve=args.yes,
        allow_outside=args.allow_outside,
        show_thinking=args.show_thinking,
        thinking=False if args.no_thinking else (True if args.thinking else None),
        show_stats=args.stats,
        compact_at=args.compact_at,
        context_window=args.context_window,
        compact_enabled=not args.no_compact,
        parallel_reads=not args.no_parallel,
        offline=args.offline,
    )
    use_color = (not args.no_color) and sys.stdout.isatty()
    ui = UI(color=use_color, show_thinking=cfg.show_thinking)

    # ---------------- 批量模式 ----------------
    if args.batch:
        import json as _json
        from datetime import datetime as _dt

        from .batch import format_summary, load_tasks, run_batch

        batch_path = Path(args.batch)
        if batch_path.is_dir():
            out_dir = batch_path
            summary_path = out_dir / "summary.json"
            source = ""
            if summary_path.is_file():
                try:
                    source = _json.loads(summary_path.read_text(encoding="utf-8")).get("source") or ""
                except Exception:  # noqa: BLE001
                    source = ""
            if not source or not Path(source).exists():
                ui.error(
                    "--batch 传的是结果目录，但里面没有可用的任务源记录。\n"
                    "  请传任务文件：--batch tasks.jsonl --batch-out <结果目录>\n"
                    "  然后重跑同一个 --batch-out 目录即可断点续跑。"
                )
                return 1
            tasks = load_tasks(source)
        else:
            tasks = load_tasks(batch_path)
            out_dir = (
                Path(args.batch_out)
                if args.batch_out
                else cfg.workspace / "output" / f"batch-{_dt.now():%Y%m%d-%H%M%S}"
            )
            source = str(batch_path)
        ui.info(
            f"批量任务：{len(tasks)} 条 → {out_dir}"
            f"（断点续跑：{'开' if not args.batch_no_resume else '关'}）"
        )
        summary = run_batch(
            cfg,
            tasks,
            out_dir,
            resume=not args.batch_no_resume,
            max_tasks=args.batch_max,
            source=source,
        )
        print(format_summary(summary))
        return 0

    # ---------------- 真实模型压测 ----------------
    if args.stress:
        from datetime import datetime as _dt

        from .stress import run_stress

        out_dir = (
            Path(args.stress_out)
            if args.stress_out
            else cfg.workspace / "output" / f"stress-{_dt.now():%Y%m%d-%H%M%S}"
        )
        ui.info(f"真实模型压测：模型 {cfg.model}，报告目录 {out_dir}")
        summary = run_stress(cfg, out_dir, limit=args.stress_limit)
        print(
            f"\n压测完成：成功 {summary['ok']}/{summary['total']}，"
            f"结束原因 {summary['end_reasons']}"
        )
        print(f"报告：{out_dir / 'report.md'}")
        print(f"明细：{out_dir / 'results.jsonl'}")
        return 0

    # ---------------- 恢复会话 ----------------
    resume_state: dict | None = None
    resume_target = args.resume
    if args.continue_last and not resume_target:
        resume_target = "latest"
    if resume_target:
        resume_state = sess.load(resume_target)
        if resume_state is None:
            ui.error(f"找不到要恢复的会话：{resume_target}（用 --list-sessions 查看）")
            return 1
        if args.model is None and resume_state.get("model"):
            cfg.model = resume_state["model"]
        if args.cwd is None and resume_state.get("workspace"):
            saved_ws = Path(str(resume_state["workspace"]))
            if saved_ws.is_dir() and saved_ws != cfg.workspace:
                cfg.workspace = saved_ws
                ui.info(f"工作目录已切换到会话保存时的目录：{saved_ws}")
        ui.info(
            f"恢复会话 {resume_state.get('id')}"
            f"（{resume_state.get('turns', 0)} 轮，模型 {cfg.model}）"
        )

    # ---------------- MCP ----------------
    manager: MCPManager | None = None
    if not args.no_mcp:
        mcp_path = Path(args.mcp_config) if args.mcp_config else PROJECT_ROOT / "mcp.json"
        if mcp_path.is_file():
            ui.info(f"正在连接 MCP 服务器（{mcp_path.name}）…")
            manager = MCPManager(
                mcp_path,
                project_root=PROJECT_ROOT,
                python_exe=sys.executable,
                workspace=cfg.workspace,
            )
            manager.start()
            if manager.servers or manager.errors:
                ui.mcp_ready(manager.status_lines(), manager.tool_count)
        elif args.mcp_config:
            ui.warn(f"找不到 MCP 配置文件：{mcp_path}")

    agent = Agent(cfg, ui, mcp=manager, session_state=resume_state,
                  preload_skills=list(args.skill))
    pending_images: list[str] = []
    task = " ".join(args.task).strip()

    try:
        if task:
            content = _prepare_content(task, list(args.image), cfg, ui)
            ui.info(f"任务：{task}")
            agent.run_turn(content)
        else:
            pending_images.extend(args.image)
            ui.banner(cfg)
            ui.info(f"环境：{env_hint(cfg)}（自动感知，无需你介绍项目）")
            ui.info(f"会话 ID：{agent.session_id}（--resume 可恢复）")
            while True:
                try:
                    line = ui.prompt()
                except (EOFError, KeyboardInterrupt):
                    ui.console.print()
                    break

                text = line.strip()
                if not text:
                    continue
                low = text.lower()

                if low in ("/exit", "/quit", "exit", "quit", "q"):
                    break
                if low in ("/help", "/?", "help"):
                    ui.console.print(_HELP)
                    continue
                if low == "/clear":
                    agent.reset()
                    from .sessions import new_session_id as _new_sid
                    from . import sessions as _sess

                    agent.session_id = _new_sid()
                    agent.session_path = _sess.transcript_path(agent.session_id)
                    pending_images.clear()
                    ui.info(f"已新建会话 {agent.session_id}（旧会话仍保留）")
                    continue
                if low == "/id":
                    ui.info(f"当前会话：{agent.session_id}")
                    continue
                if low == "/save":
                    agent.save_state()
                    ui.info("会话已保存")
                    continue
                if low == "/stats":
                    stats = agent.session_stats()
                    ui.info(
                        f"会话：{stats['turns']} 轮 / {stats['steps']} 步 / "
                        f"{stats['tool_calls']} 次工具 / {stats['elapsed']}s\n"
                        f"tokens：{stats['prompt_tokens']} in / {stats['completion_tokens']} out\n"
                        f"模型：{stats['model']}"
                    )
                    if stats.get("context_window"):
                        ui.info(
                            f"上下文：约 {stats.get('context_pct', 0):.0f}%"
                            f"（窗口 {stats['context_window']:,} tokens，"
                            f"压缩阈值 {agent.cfg.compact_at:,}）"
                        )
                    last = stats.get("last_turn") or {}
                    if last:
                        ui.info(
                            f"上一轮：{last.get('steps')} 步 / {last.get('tool_calls')} 次工具 / "
                            f"{last.get('elapsed')}s / 自动接力 {last.get('auto_continue')} 次"
                        )
                        tools = last.get("tools") or []
                        if tools:
                            detail = "、".join(
                                f"{item['name']}({item['seconds']}s)" for item in tools[:12]
                            )
                            ui.info(f"工具明细：{detail}")
                    continue
                if low.startswith("/allow"):
                    target = text[len("/allow"):].strip()
                    if target:
                        agent.auto_approve_tools.add(target)
                        ui.info(f"本会话已允许：{target}")
                    else:
                        cfg.auto_approve = True
                        agent.cfg.auto_approve = True
                        ui.info("本会话已允许所有写操作/命令（重启后失效）")
                    continue
                if low == "/compact":
                    agent.compact_now()
                    continue
                if low == "/memory":
                    p = memory_path(cfg)
                    if not p.is_file():
                        ui.info("还没有长期记忆文件 AGENTS.md（可让 agent 用 remember 工具记录约定）")
                        continue
                    text = p.read_text(encoding="utf-8", errors="replace")
                    header, entries = __import__("dsagent.context", fromlist=["_memory_parts"])._memory_parts(text)
                    archive = p.parent / "AGENTS.archive.md"
                    ui.info(
                        f"长期记忆：{p}\n"
                        f"字符数：{len(text)} / {3000}，条目数：{len(entries)}"
                        + (f"\n归档文件：{archive}（{archive.stat().st_size} 字节）"
                           if archive.is_file() else "")
                        + "\n（用 remember 添加；/memory clean 可去重+归档超长条目）"
                    )
                    ui.console.print(text[:3000])
                    continue
                if low.startswith("/memory clean"):
                    from .context import compact_memory

                    result = compact_memory(cfg)
                    ui.info(
                        f"记忆整理完成：去重 {result['removed_dup']} 条，"
                        f"归档最早 {result['removed_old']} 条，保留 {result['kept']} 条"
                        f"（{result['chars']} 字符）"
                    )
                    continue
                if low.startswith("/search"):
                    parts = text.split(maxsplit=1)
                    if len(parts) < 2 or not parts[1].strip():
                        ui.warn("用法：/search 关键词")
                        continue
                    results = sess.search_sessions(parts[1].strip(), limit=8)
                    if not results:
                        ui.info("没有找到匹配的会话")
                        continue
                    lines = ["最近匹配的会话："]
                    for item in results:
                        lines.append(
                            f"- {item['id']}（{item['updated_at']}，{item['count']} 处）："
                            f"{item['snippet'][:100]}"
                        )
                    ui.info("\n".join(lines))
                    continue
                if low in ("/skills", "/skill"):
                    from .tools import tool_list_skills

                    ui.console.print(tool_list_skills(agent.ctx))
                    continue
                if low == "/sessions":
                    ui.console.print(sess.format_metas(sess.list_metas(10)))
                    continue
                if low.startswith("/resume"):
                    target = text[len("/resume"):].strip() or "latest"
                    state = sess.load(target)
                    if state is None:
                        ui.warn(f"找不到会话：{target}")
                        continue
                    if state.get("model") and args.model is None:
                        cfg.model = state["model"]
                    saved_ws = state.get("workspace")
                    if saved_ws and Path(str(saved_ws)).resolve() != cfg.workspace:
                        ui.warn(f"该会话保存时的工作目录是 {saved_ws}，当前仍是 {cfg.workspace}")
                    agent.load_state(state)
                    ui.info(f"已切换到会话 {agent.session_id}（{state.get('turns', 0)} 轮）")
                    continue
                if low == "/mcp":
                    if manager is None:
                        ui.info("未启用 MCP（--no-mcp，或项目根目录没有 mcp.json）")
                    else:
                        ui.console.print("\n".join(manager.status_lines()))
                        ui.info(f"外部工具数：{manager.tool_count}")
                    continue
                if low.startswith("/image"):
                    raw = text[len("/image"):].strip().strip('"').strip("'")
                    if not raw:
                        ui.warn("用法：/image 图片路径（可先用 /images 查看队列）")
                        continue
                    pending_images.append(raw)
                    ui.info(f"已加入待发送图片：{raw}（共 {len(pending_images)} 张）")
                    continue
                if low == "/images":
                    ui.info("待发送图片：" + ("、".join(pending_images) if pending_images else "无"))
                    continue
                if low == "/clear-images":
                    pending_images.clear()
                    ui.info("已清空待发送图片")
                    continue
                if low.startswith("/model"):
                    parts = text.split(maxsplit=1)
                    if len(parts) == 2 and parts[1].strip():
                        cfg.model = parts[1].strip()
                        agent.save_state()
                        try:
                            agent.audit.record(
                                "model_switch", session=agent.session_id, model=cfg.model
                            )
                        except Exception:  # noqa: BLE001
                            pass
                        ui.info(f"模型已切换为 {cfg.model}")
                    else:
                        thinking_text = {
                        True: "开启（客户端强制）",
                        False: "关闭（客户端强制）",
                        None: "服务端默认",
                    }.get(cfg.enable_thinking, "服务端默认")
                    ui.info(f"当前模型：{cfg.model}（思考模式：{thinking_text}）")
                    continue

                try:
                    content = _prepare_content(text, pending_images, cfg, ui)
                    pending_images.clear()
                    agent.run_turn(content)
                except KeyboardInterrupt:
                    ui.warn("已中断当前回合（进度已保存）")
                except Exception as e:  # 单轮失败不让 REPL 退出
                    ui.error(friendly_llm_error(e, cfg))
    except KeyboardInterrupt:
        ui.warn("已退出")
    finally:
        try:
            agent.save_state()
        except Exception:
            pass
        if manager is not None:
            try:
                manager.stop()
            except Exception:
                pass
        if agent.total_prompt or agent.total_completion:
            ui.info(f"会话 tokens：{agent.total_prompt} in / {agent.total_completion} out")
        ui.info(f"会话 ID：{agent.session_id}")
        ui.info(f"恢复方式：start-cli.cmd --resume {agent.session_id}")
        ui.info(f"流水日志：{agent.session_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
