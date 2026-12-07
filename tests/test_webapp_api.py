"""Web 控制台 API 功能测试（不发真实模型请求）。

用法：python tests/test_webapp_api.py
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 干净解压目录没有 .env 时也能测：用假配置，不联网
os.environ["DEEPSEEK_API_KEY"] = "test-key"
os.environ["DEEPSEEK_BASE_URL"] = "http://127.0.0.1:9/v1"
os.environ["DSAGENT_NO_AUDIT"] = "1"
# v67：预设/运行参数会持久化写 .env，测试必须隔离到临时文件，绝不改真实 .env
_ENV_DIR = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_webapi_env_"))
os.environ["DSAGENT_ENV_PATH"] = str(_ENV_DIR / ".env")

from dsagent import sessions as sess  # noqa: E402
from dsagent import webapp  # noqa: E402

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
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_webapi_"))
    sess.set_sessions_dir(tmp / ".sessions")
    # v67：预设 apply 会写 output/model-presets.json（记住 active）；测试结束后还原，别污染真实工作区
    _preset_file = pathlib.Path(webapp.get_state().cfg.workspace) / "output" / "model-presets.json"
    _preset_backup = _preset_file.read_text(encoding="utf-8") if _preset_file.is_file() else None

    from starlette.testclient import TestClient

    client = TestClient(webapp.app)

    print("\n== 1. 基础信息接口 ==")
    r = client.get("/api/info")
    info = r.json() if r.status_code == 200 else {}
    check("GET /api/info", r.status_code == 200 and "model" in info, str(r.status_code))
    check("info 含会话 ID", bool(info.get("session_id")), str(info.get("session_id")))
    check("info 含上下文信息", "context_window" in info and "context_pct" in info,
          str({k: info.get(k) for k in ("context_window", "context_pct")}))

    r = client.get("/api/model/info")
    model_info = r.json() if r.status_code == 200 else {}
    check("GET /api/model/info", r.status_code == 200 and model_info.get("ok"))
    check("模型信息含思考/窗口", "thinking" in model_info and "compact_at" in model_info,
          str(model_info.get("compact_at")))

    print("\n== 2. 会话列表/搜索 ==")
    r = client.get("/api/sessions")
    data = r.json() if r.status_code == 200 else {}
    check("GET /api/sessions", r.status_code == 200 and isinstance(data.get("sessions"), list),
          str(r.status_code))
    check("当前会话在列表里（或空列表）", "current" in data, str(data.get("current")))

    r = client.get("/api/search", params={"q": "绝对不存在的关键词zzz"})
    check("GET /api/search", r.status_code == 200 and r.json().get("results") == [],
          str(r.json())[:80])

    r = client.post("/api/session/select", json={"id": "no-such-session"})
    check("切换不存在的会话 → 404", r.status_code == 404, str(r.status_code))

    _sel_sid = "20261201-000000-select"
    sess.save({"id": _sel_sid, "created_at": "2026-12-01T00:00:00", "turns": 1,
               "totals": {}, "messages": [{"role": "system", "content": "s"},
                                          {"role": "user", "content": "hi"},
                                          {"role": "assistant", "content": "ok"}]})
    r = client.post("/api/tab/select", json={"id": _sel_sid}, headers={"X-Tab-Id": "select-test"})
    check("空闲标签切换会话", r.status_code == 200 and r.json().get("ok") is True, str(r.status_code))
    sess.delete_session(_sel_sid)

    print("\n== 3. 统计/记忆/技能/审计 ==")
    r = client.get("/api/stats")
    stats = r.json() if r.status_code == 200 else {}
    check("GET /api/stats", r.status_code == 200 and "turns" in stats, str(r.status_code))
    check("stats 含上下文百分比", "context_pct" in stats, str(stats.get("context_pct")))

    r = client.get("/api/memory")
    memory = r.json() if r.status_code == 200 else {}
    check("GET /api/memory", r.status_code == 200 and memory.get("ok") is True)
    check("memory 含上限", memory.get("limit") == 3000, str(memory.get("limit")))

    r = client.get("/api/skills")
    skills = r.json() if r.status_code == 200 else {}
    check("GET /api/skills", r.status_code == 200 and isinstance(skills.get("text"), str),
          str(skills.get("text", ""))[:60])

    r = client.get("/api/audit", params={"limit": 5})
    audit = r.json() if r.status_code == 200 else {}
    check("GET /api/audit", r.status_code == 200 and isinstance(audit.get("entries"), list),
          str(r.status_code))

    print("\n== 4. 空消息/压缩 ==")
    r = client.post("/api/chat", json={})
    check("空消息 → 400", r.status_code == 400, str(r.status_code))
    r = client.post("/api/chat", json={"message": "", "images": []})
    check("空消息无图 → 400", r.status_code == 400, str(r.status_code))

    r = client.post("/api/compact")
    check("POST /api/compact 不崩", r.status_code in (200, 429), str(r.status_code))

    r = client.post("/api/reset")
    check("POST /api/reset", r.status_code == 200 and r.json().get("ok") is True,
          str(r.json())[:80])

    print("\n== 9. 健康检查 / 缓存 ==")
    r = client.get("/healthz")
    hz = r.json() if r.status_code == 200 else {}
    check("/healthz", r.status_code == 200 and hz.get("ok") is True and hz.get("status") == "healthy")
    t0 = time.monotonic()
    a = client.get("/api/files").json().get("files")
    t1 = time.monotonic()
    b = client.get("/api/files").json().get("files")
    t2 = time.monotonic()
    check("文件列表缓存生效", a == b and (t2 - t1) <= (t1 - t0) + 0.2,
          f"第一次 {(t1-t0)*1000:.0f}ms 第二次 {(t2-t1)*1000:.0f}ms")

    print("\n== 8. 图片/上传上限可配 ==")
    info2 = client.get("/api/info").json()
    check("info 暴露图片上限", info2.get("max_images", 0) >= 1 and info2.get("max_upload_mb", 0) >= 1,
          str({k: info2.get(k) for k in ("max_images", "max_upload_mb")}))
    from dsagent.images import compress_data_url
    tiny = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    same, note = compress_data_url(tiny)
    check("小图原样保留", same.startswith("data:image/") and note == "")

    print("\n== 7. v24 新接口（文件/模板/结果/条目/资料/分享/队列/定时/归档） ==")
    r = client.get("/api/files", params={"q": "README"})
    files = r.json().get("files", [])
    check("文件补全列表", r.status_code == 200 and any("README" in f for f in files), str(files[:3]))
    r = client.get("/api/file/preview", params={"path": "README.md"})
    prev = r.json()
    check("文件预览-文本", r.status_code == 200 and prev.get("kind") == "text" and prev.get("text"))
    r = client.get("/api/file/preview", params={"path": "../.env"})
    check("文件预览-越界拒绝", r.status_code == 200 and r.json().get("ok") is False)

    r = client.post("/api/templates", json={"name": "测试模板", "prompt": "读文件并总结"})
    tmpl = r.json()
    check("保存模板", r.status_code == 200 and any(t["name"] == "测试模板" for t in tmpl.get("templates", [])))
    r = client.post("/api/templates", json={"action": "delete", "name": "测试模板"})
    check("删除模板", r.status_code == 200 and not any(t["name"] == "测试模板" for t in r.json().get("templates", [])))

    r = client.post("/api/results", json={"name": "接口测试结果", "content": "第一版\n数值 10"})
    res = r.json()
    check("归档结果", r.status_code == 200 and res.get("file"))
    r = client.post("/api/results", json={"name": "接口测试结果2", "content": "第二版\n数值 12"})
    files = [x["file"] for x in client.get("/api/results").json().get("results", [])]
    check("结果列表", len([f for f in files if "接口测试结果" in "".join(files)]) >= 1 and len(files) >= 2)
    got = [x for x in client.get("/api/results").json().get("results", []) if "接口测试结果" in x["file"]]
    if len(got) >= 2:
        d = client.get("/api/results/diff", params={"a": got[0]["file"], "b": got[1]["file"]}).json()
        check("结果 diff", d.get("ok") and ("差距" in d.get("diff", "") or "10" in d.get("diff", "") or "@@" in d.get("diff", "")))
    for x in client.get("/api/results").json().get("results", []):
        if "接口测试结果" in x["file"]:
            (pathlib.Path(webapp.get_state().cfg.workspace) / "output" / "results" / x["file"]).unlink(missing_ok=True)

    r = client.get("/api/docs/search", params={"q": "dsagent"})
    check("资料检索", r.status_code == 200 and isinstance(r.json().get("hits"), list))

    r = client.post("/api/share", json={})
    share = r.json()
    check("生成分享页", r.status_code == 200 and share.get("url", "").startswith("/share/"))
    if share.get("url"):
        rr = client.get(share["url"])
        check("分享页可访问", rr.status_code == 200 and "会话分享" in rr.text)

    r = client.get("/api/queue")
    check("队列列表", r.status_code == 200 and isinstance(r.json().get("items"), list))
    r = client.post("/api/queue", json={"task": ""})
    check("空任务拒绝", r.status_code == 400)
    r = client.post("/api/queue", json={"action": "clear"})
    check("清空队列", r.status_code == 200)

    r = client.get("/api/schedule")
    check("定时任务列表", r.status_code == 200 and isinstance(r.json().get("jobs"), list))
    r = client.post("/api/schedule", json={"prompt": "测试定时任务", "every_minutes": 1440})
    job = r.json().get("job") or {}
    check("新增定时任务", r.status_code == 200 and job.get("id"))
    if job.get("id"):
        r = client.post("/api/schedule", json={"action": "delete", "id": job["id"]})
        check("删除定时任务", r.status_code == 200 and r.json().get("ok") is True)

    sid3 = "20261201-000000-arc"
    sess.save({"id": sid3, "created_at": "2026-12-01T00:00:00", "turns": 0,
               "totals": {}, "messages": [{"role": "system", "content": "s"}]})
    r = client.post("/api/session/archive", json={"id": sid3, "archived": True})
    check("归档会话", r.status_code == 200 and r.json().get("ok") is True)
    archived = [m["id"] for m in sess.list_metas(200, include_archived=True) if m.get("archived")]
    check("归档默认不显示", sid3 not in [m["id"] for m in sess.list_metas(200)] and sid3 in archived)
    r = client.post("/api/sessions/cleanup", json={"archived_only": True})
    check("清理归档", r.status_code == 200 and r.json().get("ok") is True)

    r = client.post("/api/session/import", json={"session": {"title": "导入测试",
        "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "你好"}]}})
    imp = r.json()
    check("导入会话", r.status_code == 200 and imp.get("session_id"))
    if imp.get("session_id"):
        sess.delete_session(imp["session_id"])

    print("\n== 6. v23 新接口（停止/会话管理/导出/上传/参数/记忆） ==")
    r = client.get("/api/chat/status")
    check("chat/status", r.status_code == 200 and "active" in r.json(), str(r.status_code))
    r = client.post("/api/chat/stop")
    check("空闲时 chat/stop", r.status_code == 200 and r.json().get("ok") is False, str(r.status_code))

    r = client.get("/api/model/params")
    params = r.json() if r.status_code == 200 else {}
    check("GET 模型参数", r.status_code == 200 and "temperature" in params)
    r = client.post("/api/model/params/set", json={"temperature": 0.5, "max_tokens": 4096})
    check("POST 保存参数", r.status_code == 200 and r.json().get("temperature") == 0.5, str(r.json())[:80])

    r = client.get("/api/session/export")
    exported = r.json() if r.status_code == 200 else {}
    check("导出 Markdown", r.status_code == 200 and exported.get("markdown", "").startswith("# dsagent 会话"))

    sid2 = "20261201-000000-v23"
    sess.save({"id": sid2, "created_at": "2026-12-01T00:00:00", "turns": 0,
                "totals": {}, "messages": [{"role": "system", "content": "s"}]})
    r = client.post("/api/session/rename", json={"id": sid2, "title": "改名测试"})
    check("重命名会话", r.status_code == 200 and r.json().get("ok") is True)
    metas = {m["id"]: m for m in sess.list_metas(100)}
    check("标题已更新", metas.get(sid2, {}).get("title") == "改名测试", str(metas.get(sid2, {}).get("title")))
    r = client.post("/api/session/pin", json={"id": sid2, "pinned": True})
    check("置顶会话", r.status_code == 200 and r.json().get("ok") is True)
    metas_list = sess.list_metas(100)
    check("置顶排最前", metas_list and metas_list[0]["id"] == sid2, str([m["id"] for m in metas_list[:3]]))
    r = client.post("/api/session/delete", json={"id": sid2})
    check("删除会话", r.status_code == 200 and r.json().get("ok") is True)
    check("删除后读不到", sess.load(sid2) is None)

    r = client.post("/api/upload", json={"name": "测试.txt", "data": "aGVsbG8="})
    up = r.json() if r.status_code == 200 else {}
    check("上传文件", r.status_code == 200 and up.get("ok") is True, str(up)[:100])
    if up.get("ok"):
        path = pathlib.Path(webapp.get_state().cfg.workspace) / up["path"]
        check("文件已落盘", path.is_file() and path.read_text(encoding="utf-8") == "hello")
        path.unlink(missing_ok=True)

    r = client.post("/api/batch/stop")
    check("空闲时 batch/stop", r.status_code == 200 and r.json().get("ok") is False)

    state = webapp.get_state()
    old_ws = state.cfg.workspace
    state.cfg.workspace = tmp
    try:
        r = client.post("/api/memory/save", json={"content": "- [2026-12-01] 测试记忆条目"})
        saved = r.json() if r.status_code == 200 else {}
        mem_file = tmp / "AGENTS.md"
        check("在线保存记忆", r.status_code == 200 and saved.get("ok") is True and mem_file.is_file(),
              str(saved)[:80])
    finally:
        state.cfg.workspace = old_ws

    print("\n== 10. 提示词 / 模型预设 / 上下文锚点 ==")
    r = client.get("/api/prompt")
    pr = r.json() if r.status_code == 200 else {}
    check("提示词配置读取", r.status_code == 200 and pr.get("ok") is True)
    r = client.post("/api/prompt", json={"action": "save", "name": "压测规则", "content": "回答要简洁，先给结论。"})
    check("保存提示词配置", r.status_code == 200 and r.json().get("ok") is True)
    r = client.get("/api/prompt")
    _pnames = [x.get("name") for x in (r.json().get("profiles") or [])]
    check("读回提示词配置", "压测规则" in _pnames)
    r = client.post("/api/prompt", json={"action": "activate", "name": "压测规则"})
    check("激活提示词配置", r.status_code == 200 and r.json().get("ok") is True)
    r = client.get("/api/prompt")
    check("历史版本记录", len(r.json().get("history") or []) >= 1)

    r = client.get("/api/model/presets")
    presets = r.json().get("presets", {}) if r.status_code == 200 else {}
    check("模型预设三套", all(k in presets for k in ("快速", "标准", "严谨")))
    r = client.post("/api/model/presets", json={"action": "apply", "name": "严谨"})
    applied = r.json() if r.status_code == 200 else {}
    check("应用预设", r.status_code == 200 and applied.get("ok") is True and float(applied.get("temperature", 1)) <= 0.2)

    headers2 = {"X-Tab-Id": "anchor-test"}
    r = client.post("/api/tab/anchors", json={"role": "user", "text": "关键结论：比例必须在 30%-50%"}, headers=headers2)
    check("钉住消息", r.status_code == 200 and r.json().get("ok") is True and len(r.json().get("anchors") or []) == 1)
    r = client.get("/api/tab/anchors", headers=headers2)
    check("读取钉住列表", len(r.json().get("anchors") or []) == 1)
    r = client.post("/api/tab/anchors", json={"action": "delete", "index": 0}, headers=headers2)
    check("取消钉住", r.status_code == 200 and len(r.json().get("anchors") or []) == 0)

    print("\n== 5. 历史消息接口 ==")
    from dsagent import sessions as _sess
    sid = "20261201-000000-hist"
    sess.save({
        "id": sid, "created_at": "2026-12-01T00:00:00", "turns": 1,
        "totals": {"prompt_tokens": 1, "completion_tokens": 1},
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "历史问题：数据底座"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "read_file", "arguments": '{"path": "a.txt"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "文件内容"},
            {"role": "assistant", "content": "历史回答：四层架构"},
        ],
    })
    r = client.get("/api/session/messages", params={"id": sid})
    hist = r.json() if r.status_code == 200 else {}
    msgs = hist.get("messages") or []
    roles = [m.get("role") for m in msgs]
    check("GET /api/session/messages", r.status_code == 200 and hist.get("ok") is True)
    check("历史含 user/assistant/tool", roles.count("user") >= 1 and "assistant" in roles and "tool" in roles, str(roles))
    check("跳过 system", "system" not in roles, str(roles))
    tool_calls = [t for m in msgs if m.get("role") == "assistant" for t in (m.get("tools") or [])]
    check("工具调用被保留", any(t.get("name") == "read_file" for t in tool_calls), str(tool_calls)[:120])

    r = client.get("/api/session/messages", params={"id": "no-such"})
    check("不存在的会话 → 404", r.status_code == 404, str(r.status_code))

    r = client.get("/api/session/messages")
    cur = r.json() if r.status_code == 200 else {}
    check("当前会话消息接口", r.status_code == 200 and cur.get("ok") is True)

    print("\n== 5. 路由清单 ==")
    paths = {getattr(route, "path", "") for route in webapp.app.routes}
    for path in ("/api/sessions", "/api/search", "/api/stats", "/api/compact",
                 "/api/memory", "/api/memory/clean", "/api/skills", "/api/audit",
                 "/api/batch", "/api/session/select"):
        check(f"路由存在 {path}", path in paths, str(sorted(paths))[:120])

    # v67 测试隔离收尾：还原预设文件、清临时目录，绝不留下测试痕迹
    try:
        if _preset_backup is None:
            _preset_file.unlink(missing_ok=True)
        else:
            _preset_file.write_text(_preset_backup, encoding="utf-8")
    except OSError:
        pass
    import shutil as _shutil
    _shutil.rmtree(_ENV_DIR, ignore_errors=True)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())