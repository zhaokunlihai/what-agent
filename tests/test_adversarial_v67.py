"""v67.9 对抗性回归测试：Web 文件名安全 / 事件文件轮转。

背景（主动挖 bug 发现）：
1. `/api/save/text` 的 `ext` 参数没过滤 → `ext="txt/../../pwn2"` 能写到 `output/files` 之外
   （路径穿越 + 任意相对路径写文件）；`ext="../pwn"` 还会 500。
2. `/api/upload` 传 300 字符文件名 → 500（路径过长）；同秒同名会直接覆盖。
3. TabState 事件落盘文件（output/tab-events/tab-*.jsonl）只追加不轮转 → 长期使用无限增长，
   每次打开标签页都要全量读，越来越慢。

用法：python tests/test_adversarial_v67.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["DEEPSEEK_API_KEY"] = "test-key"
os.environ["DEEPSEEK_BASE_URL"] = "http://127.0.0.1:9/v1"
os.environ["DSAGENT_NO_AUDIT"] = "1"
_ENV_DIR = pathlib.Path(tempfile.mkdtemp(prefix="advtest_env_"))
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


def snapshot(base: pathlib.Path) -> set[str]:
    return {str(p.relative_to(base)).replace("\\", "/") for p in base.rglob("*") if p.is_file()}


def jbody(resp) -> dict:
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return {}


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="advtest_ws_"))
    (tmp / "output" / "files").mkdir(parents=True)
    (tmp / "output" / "uploads").mkdir(parents=True, exist_ok=True)
    sess.set_sessions_dir(tmp / ".sessions")

    state = webapp.get_state()
    state.cfg.workspace = tmp
    state.extras.workspace = tmp
    state.extras.output = tmp / "output"
    state.extras.memory_path = tmp / "AGENTS.md"

    from starlette.testclient import TestClient

    client = TestClient(webapp.app)

    print("\n== 1. save/text：ext 路径穿越已修复 ==")
    before = snapshot(tmp)
    written = []
    for ext in ("../../pwn", "../pwn", "txt/../../pwn2", "..\\..\\pwn3", "???", ""):
        resp = client.post("/api/save/text",
                           json={"name": "x", "content": "PWNED", "ext": ext})
        body = jbody(resp)
        written.append(body.get("path", ""))
        check(f"ext={ext!r} 返回 200", resp.status_code == 200, str(resp.status_code))
        _p = str(body.get("path", "")).replace("\\", "/")
        check(f"ext={ext!r} 结果只含安全扩展名",
              _p.startswith("output/files/") and ".." not in _p, _p)
    after = snapshot(tmp)
    outside = [p for p in after - before if not p.startswith("output/files/")]
    check("没有文件写到 output/files 之外", not outside, str(outside[:5]))
    check("6 次保存生成 6 个文件（同名同秒不覆盖）",
          len([p for p in after - before if p.startswith("output/files/")]) == 6,
          str(sorted(p for p in after - before if p.startswith("output/files/"))))
    check("返回路径都不含 ..（没有穿越）",
          all(".." not in path for path in written), str(written))

    print("\n== 2. save/text：name 边界 ==")
    for name in ("..", ".", "", "a/b", "CON", "中文 名字.md"):
        resp = client.post("/api/save/text", json={"name": name, "content": "x", "ext": "txt"})
        body = jbody(resp)
        check(f"name={name!r} 不 500", resp.status_code == 200, str(resp.status_code))
        path = str(body.get("path", "")).replace("\\", "/")
        check(f"name={name!r} 落在 output/files", path.startswith("output/files/") and ".." not in path,
              path)

    print("\n== 3. upload：超长/非法文件名不再 500 ==")
    before = snapshot(tmp)
    long_name = "a" * 300 + ".txt"
    resp = client.post("/api/upload", json={"name": long_name, "data": "aGVsbG8="})
    body = jbody(resp)
    check("300 字符文件名返回 200", resp.status_code == 200, str(resp.status_code))
    check("文件名被截断到安全长度", len(str(body.get("name", ""))) <= 80,
          f"{len(str(body.get('name', '')))} 字符")
    check("文件已写到 uploads", (tmp / str(body.get("path", ""))).is_file(),
          str(body.get("path")))
    resp = client.post("/api/upload", json={"name": "x/../evil.bin", "data": "aGVsbG8="})
    body = jbody(resp)
    _p3 = str(body.get("path", "")).replace("\\", "/")
    check("路径穿越文件名被过滤", "/" not in str(body.get("name", ""))
          and _p3.startswith("output/uploads/"), _p3)
    resp = client.post("/api/upload", json={"name": "not-base64!!", "data": "!!!not base64!!!"})
    check("非法 base64 → 400", resp.status_code == 400, str(resp.status_code))
    check("非法 base64 不产生文件",
          not [p for p in snapshot(tmp) - before if not p.startswith("output/uploads/")])

    print("\n== 4. upload：同秒同名不覆盖 ==")
    before = snapshot(tmp)
    names = []
    for _ in range(3):
        resp = client.post("/api/upload", json={"name": "same.bin", "data": "aGVsbG8="})
        names.append(jbody(resp).get("path", ""))
    check("3 次同名上传生成 3 个不同文件", len(set(names)) == 3, str(names))
    check("文件都在 uploads 且都存在",
          all(str(n).replace("\\", "/").startswith("output/uploads/") and (tmp / n).is_file()
              for n in names))

    print("\n== 5. save_table：name 安全 ==")
    for name in ("../../evil", "..", "a/b"):
        resp = client.post("/api/save/table", json={"name": name, "rows": [["a", "b"]]})
        body = jbody(resp)
        path = str(body.get("path", "")).replace("\\", "/")
        check(f"table name={name!r} 不 500 且在 output/files",
              resp.status_code == 200 and path.startswith("output/files/") and ".." not in path,
              f"{resp.status_code} {path}")

    print("\n== 6. TabState 事件文件轮转 ==")
    tab = webapp.TabState(state, "rotation-test")
    check("TabState 事件文件已创建", tab.events_path is not None and tab.events_path.parent.is_dir())
    # 造一个 2.5MB 的事件文件
    lines = []
    for index in range(4000):
        lines.append(json.dumps({"i": index, "type": "text", "text": "x" * 600},
                                ensure_ascii=False))
    tab.events_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    size_before = tab.events_path.stat().st_size
    check("预置事件文件 > 2MB", size_before > 2 * 1024 * 1024, f"{size_before / 1024 / 1024:.1f}MB")
    tab2 = webapp.TabState(state, "rotation-test")  # 重新加载：只剩最近 1000 条
    check("重载后内存只保留最近事件（≤2000）", 0 < len(tab2.events) <= 2000, str(len(tab2.events)))
    for index in range(200):
        tab2.record_event({"type": "text", "text": f"new-{index}"})
    size_after = tab2.events_path.stat().st_size
    check("轮转后文件明显变小（< 2MB）", size_after < 2 * 1024 * 1024,
          f"{size_before / 1024 / 1024:.1f}MB → {size_after / 1024 / 1024:.1f}MB")
    text = tab2.events_path.read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.strip()]
    valid = 0
    for line in rows:
        try:
            json.loads(line)
            valid += 1
        except json.JSONDecodeError:
            pass
    check("轮转后每行都是合法 JSON", valid == len(rows), f"{valid}/{len(rows)}")
    check("最新事件保留在文件里", "new-199" in text)
    check("没有残留 .tmp 文件", list(tab2.events_path.parent.glob("*.tmp")) == [])

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
