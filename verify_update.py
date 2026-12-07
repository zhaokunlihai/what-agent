"""验证 dsagent 更新包是否生效（覆盖后运行一次）。

用法：python verify_update.py
"""

from __future__ import annotations

import inspect
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# 版本号写死在这里：更新包覆盖后，本脚本打印的版本号就是当前实际版本。
# （历史遗留：v64~v66 的标题一直写着 v64，导致用户误以为没更新成功；v67 起改为显式版本号 + 特征探针）
VERSION = "v67"
VERSION_LABEL = "v67：参数防错 / WebSocket 通道 / 预设修复 / 桌面壳 / 提速项"

# Windows 控制台默认 GBK，末尾的 ✅ 会抛 UnicodeEncodeError（v67 修复：强制 UTF-8 输出）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass


def main() -> int:
    failed = 0
    print("=" * 56)
    print(f"dsagent 更新验证（{VERSION_LABEL}）")
    print("=" * 56)

    try:
        from dsagent import sessions as sess
        from dsagent.audit import AuditLog
        from dsagent.config import Config
        from dsagent.context import compact_memory, memory_path
        from dsagent.history import repair_tool_pairs
        from dsagent.llm import LLM, LLMStreamError, STREAM_INTERRUPTS
        from dsagent.loop import Agent
        from dsagent.tools import (
            TOOL_SCHEMAS,
            VALID_TOOL_NAMES,
            ToolContext,
            _chart_xml_to_markdown,
            execute_tool,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[x] 导入失败：{type(exc).__name__}: {exc}")
        print("    dsagent/ 覆盖不完整，请重新解压更新包。")
        return 1

    # ---- v67 特征探针：确认覆盖的确实是 v67 代码（不是 v64/v66） ----
    v67_missing: list[str] = []
    try:
        from dsagent import speed as _speed

        if not hasattr(_speed, "trim_old_tool_outputs"):
            v67_missing.append("dsagent.speed.trim_old_tool_outputs")
    except Exception:  # noqa: BLE001
        v67_missing.append("dsagent/speed.py（新增模块）")
    try:
        from dsagent import desktop as _desktop  # noqa: F401

        if not hasattr(_desktop, "main"):
            v67_missing.append("dsagent.desktop.main")
    except Exception:  # noqa: BLE001
        v67_missing.append("dsagent/desktop.py（桌面壳）")
    try:
        from dsagent import prompt as _prompt
        from dsagent import context as _context
        from dsagent import loop as _loop

        if not hasattr(_prompt, "build_prompt_parts"):
            v67_missing.append("prompt.build_prompt_parts（前缀稳定化）")
        if not hasattr(_context, "invalidate_workspace_snapshot"):
            v67_missing.append("context.快照缓存")
        if not hasattr(_loop, "_SNAPSHOT_INVALIDATING_TOOLS"):
            v67_missing.append("loop 提速接线")
    except Exception:  # noqa: BLE001
        v67_missing.append("prompt/context/loop 提速接线")
    try:
        from dsagent import webapp as _webapp

        if not hasattr(_webapp, "transport_mode"):
            v67_missing.append("webapp.transport_mode（传输开关）")
        paths = {getattr(route, "path", "") for route in _webapp.app.routes}
        if "/ws/tab" not in paths:
            v67_missing.append("webapp /ws/tab 路由（WebSocket）")
    except Exception:  # noqa: BLE001
        v67_missing.append("webapp 传输/WS 端点")
    for rel in ("tests/test_param_repair.py", "tests/test_ws_transport.py",
                "tests/data/param-replay-v67.jsonl", "desktop.cmd"):
        if not (ROOT / rel).is_file():
            v67_missing.append(rel)
    requirements = ""
    req_path = ROOT / "requirements.txt"
    if req_path.is_file():
        requirements = req_path.read_text(encoding="utf-8", errors="replace")
    if "pywebview" not in requirements:
        v67_missing.append("requirements.txt 缺 pywebview")
    print(f"[{'ok' if not v67_missing else 'x'}] v67 特征探针："
          f"{'全部存在（确认是 v67 代码）' if not v67_missing else '缺少 → ' + '、'.join(v67_missing)}")
    failed += 0 if not v67_missing else 1
    print(f"[ok] 当前代码版本：{VERSION}（如果上面任何一项报 [x]，说明文件没覆盖全，请重新解压更新包）")

    expect_tools = {"read_archive", "append_file", "todo_write"}
    missing = expect_tools - VALID_TOOL_NAMES
    print(f"[{'ok' if not missing else 'x'}] 工具数量：{len(VALID_TOOL_NAMES)}，缺失 {sorted(missing) or '无'}")
    failed += 0 if not missing else 1

    ck_gone = "ck_query" not in VALID_TOOL_NAMES
    print(f"[{'ok' if ck_gone else 'x'}] ck_query 已移除：{ck_gone}")
    failed += 0 if ck_gone else 1

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_verify_"))
    sess.set_sessions_dir(tmp / ".sessions")

    # 1) 审计日志：记录 + 脱敏 + 关闭
    audit = AuditLog(tmp)
    audit.record("test", key="sk-verify-1234567890SECRET", url="http://u:p@host/v1")
    audit.flush()
    audit_text = (tmp / "audit.jsonl").read_text(encoding="utf-8")
    audit_ok = "sk-verify-1234567890SECRET" not in audit_text and "u:p@host" not in audit_text
    print(f"[{'ok' if audit_ok else 'x'}] 审计日志记录 + 脱敏：{audit_ok}")
    failed += 0 if audit_ok else 1

    audit_hook = "turn_start" in inspect.getsource(Agent.run_turn)
    print(f"[{'ok' if audit_hook else 'x'}] 回合自动记账钩子：{audit_hook}")
    failed += 0 if audit_hook else 1

    # 2) 会话搜索
    sid = "20261127-000000-verify"
    path = sess.transcript_path(sid)
    path.write_text('{"role": "user", "content": "验证关键词：数据底座"}\n', encoding="utf-8")
    results = sess.search_sessions("数据底座")
    search_ok = len(results) >= 1 and results[0]["id"] == sid
    print(f"[{'ok' if search_ok else 'x'}] 会话搜索：{search_ok}")
    failed += 0 if search_ok else 1

    # 3) 记忆管理
    cfg = Config(workspace=tmp, api_key="x")
    memory_file = memory_path(cfg)
    memory_file.write_text(
        "# 测试记忆\n\n"
        + "\n".join(f"- [2026-11-27] 约定 {index}：" + "说明" * 30 for index in range(40))
        + "\n",
        encoding="utf-8",
    )
    result = compact_memory(cfg)
    memory_ok = memory_path(cfg).stat().st_size and len(
        memory_path(cfg).read_text(encoding="utf-8")) <= 3200 and result["removed_old"] > 0
    print(f"[{'ok' if memory_ok else 'x'}] 记忆超长自动归档：{memory_ok}（{result}）")
    failed += 0 if memory_ok else 1

    # 4) PDF 表格 / Office 图表
    pdf_module = __import__("dsagent.pdf", fromlist=["extract_pdf"])
    pdf_ok = hasattr(pdf_module, "_tables_markdown")
    print(f"[{'ok' if pdf_ok else 'x'}] PDF 表格识别：{pdf_ok}")
    failed += 0 if pdf_ok else 1

    chart_md = _chart_xml_to_markdown(
        '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        "<c:chart><c:plotArea><c:barChart><c:ser>"
        "<c:tx><c:strRef><c:strCache><c:pt idx='0'><c:v>Sales</c:v></c:pt></c:strCache></c:strRef></c:tx>"
        "<c:val><c:numRef><c:numCache><c:pt idx='0'><c:v>10</c:v></c:pt></c:numCache></c:numRef></c:val>"
        "</c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>"
    )
    chart_ok = "Sales" in chart_md and "10" in chart_md
    print(f"[{'ok' if chart_ok else 'x'}] Office 图表解析：{chart_ok}")
    failed += 0 if chart_ok else 1

    # 5) 上下文窗口 / 思考模式
    cfg_win = Config(workspace=tmp, api_key="x", context_window=32768)
    win_ok = cfg_win.compact_at == int(32768 * 0.55)
    print(f"[{'ok' if win_ok else 'x'}] 上下文窗口自适应：{win_ok}（{cfg_win.compact_at}）")
    failed += 0 if win_ok else 1

    cfg_off = Config(api_key="x", base_url="http://example/v1", model="qwen",
                     enable_thinking=False)
    think_ok = LLM(cfg_off)._request_extra().get("chat_template_kwargs", {}).get(
        "enable_thinking") is False
    print(f"[{'ok' if think_ok else 'x'}] 思考模式开关：{think_ok}")
    failed += 0 if think_ok else 1

    # 6) 任务清单
    ctx = ToolContext(cfg)
    ok, out = execute_tool(ctx, "todo_write", {"todos": [
        {"task": "第一步", "status": "completed"},
        {"task": "第二步", "status": "pending"},
    ]})
    todo_ok = ok and "1/2 完成" in out
    print(f"[{'ok' if todo_ok else 'x'}] todo_write 工具可用：{todo_ok}")
    failed += 0 if todo_ok else 1

    # 7) 大文件 / 配对 / 断流
    big = tmp / "big.py"
    lines = ['"""big"""']
    for index in range(20):
        lines.append(f"class V{index}:")
        lines.append("    def run(self):")
        lines.append(f"        return {index}")
    lines.extend(f"# filler {index}" for index in range(600))
    big.write_text("\n".join(lines), encoding="utf-8")
    ok, out = execute_tool(ctx, "read_file", {"path": "big.py"})
    chunk_ok = ok and "大文件" in out and "结构索引" in out and "下一段" in out
    print(f"[{'ok' if chunk_ok else 'x'}] 大文件自动分段：{chunk_ok}")
    failed += 0 if chunk_ok else 1

    broken = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
            {"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    fixed2, changed = repair_tool_pairs(broken)
    pair_ok = changed and len([m for m in fixed2 if m.get("role") == "tool"]) == 2
    print(f"[{'ok' if pair_ok else 'x'}] 缺失工具结果自动补齐：{pair_ok}")
    failed += 0 if pair_ok else 1

    stream_ok = LLMStreamError is not None and len(STREAM_INTERRUPTS) >= 5
    print(f"[{'ok' if stream_ok else 'x'}] 流式中断处理：{stream_ok}（{len(STREAM_INTERRUPTS)} 类）")
    failed += 0 if stream_ok else 1


    # 10) Web 控制台 v2：页面 + 内联 JS + API 路由
    import re as _re
    import shutil as _shutil
    import subprocess as _subprocess
    import tempfile as _tempfile

    from dsagent.webui import INDEX_HTML as _WEB_HTML
    web_ok = "功能面板" in _WEB_HTML and "批量" in _WEB_HTML and "会话" in _WEB_HTML
    try:
        _js = _re.search(r"<script>(.*?)</script>", _WEB_HTML, _re.S).group(1)
        _node = _shutil.which("node")
        if _node:
            _p = pathlib.Path(_tempfile.gettempdir()) / "verify_webapp.js"
            _p.write_text(_js, encoding="utf-8")
            web_ok = web_ok and _subprocess.run([_node, "--check", str(_p)]).returncode == 0
            _p.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        web_ok = False
    print(f"[{'ok' if web_ok else 'x'}] Web 页面 v2 + 内联 JS 语法：{web_ok}")
    failed += 0 if web_ok else 1

    from dsagent.webapp import app as _webapp
    _paths = {getattr(route, "path", "") for route in _webapp.routes}
    _need = {" /api/sessions", "/api/search", "/api/stats", "/api/compact", "/api/memory",
             "/api/memory/clean", "/api/skills", "/api/audit", "/api/batch",
             "/api/session/select"}
    _need = {item.strip() for item in _need}
    routes_ok = _need.issubset(_paths)
    print(f"[{'ok' if routes_ok else 'x'}] Web API 覆盖 CLI 功能：{routes_ok}（{len(_paths)} 条路由）")
    failed += 0 if routes_ok else 1

    _cli = (ROOT / "start-cli.cmd").read_text(encoding="ascii", errors="replace")
    cli_flags_ok = "--allow-outside" in _cli and "-y" in _cli
    print(f"[{'ok' if cli_flags_ok else 'x'}] start-cli.cmd 默认全盘访问+免确认：{cli_flags_ok}")
    failed += 0 if cli_flags_ok else 1

    print("-" * 56)
    if failed:
        print(f"结论：有 {failed} 项未通过，请重新解压覆盖后重试。")
        return 1
    print(f"结论：{VERSION} 更新生效 ✅ 可以重启 agent 使用（重启 run-web.cmd 后 Ctrl+F5）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
