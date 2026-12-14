"""v67 参数防错专项测试（不调真模型，纯本地）。

覆盖：
  1) 220 条参数回放 fixtures（真实日志原样回放 + 真实参数故障注入 + 手工补全的
     别名/类型/容错 JSON/缺必填/未知字段/截断/工具建议），逐条断言；
  2) 容错 JSON、截断提示、全工具别名方向、类型纠正；
  3) 执行前 schema 校验：失败不执行工具，返回允许字段 + 正确 JSON 示例；
  4) 截断检测（loop 级 FakeLLM）：finish_reason=length + 参数不完整 → 不执行 + 分块写提示；
  5) Qwen3 正文 <tool_call> 兜底解析 + vLLM --tool-call-parser hermes 提示；
  6) schema 瘦身 + 每个工具 tool_example()。

用法：python tests/test_param_repair.py
"""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
from types import SimpleNamespace as NS

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import sessions as sess  # noqa: E402
from what.config import Config  # noqa: E402
from what.llm import LLM, VLLM_TOOL_PARSER_HINT  # noqa: E402
from what.loop import Agent  # noqa: E402
from what.tools import (  # noqa: E402
    PARALLEL_TASK_TOOL,
    TASK_TOOL,
    TOOL_SCHEMAS,
    ToolContext,
    ToolError,
    _ARG_ALIASES,
    _schema_index,
    coerce_arguments,
    execute_tool,
    normalize_arguments,
    parse_arguments,
    repair_arguments,
    tool_example,
    validate_arguments,
)
from what.ui import UI  # noqa: E402

PASS = 0
FAIL = 0

FIXTURES = ROOT / "tests" / "data" / "param-replay-v67.jsonl"
SCHEMA_CHARS_BEFORE = 10152  # v67 改动前 len(json.dumps(TOOL_SCHEMAS, ensure_ascii=False))

# schema 参数结构快照：只允许改描述/示例，不允许增删字段或改 required。
EXPECTED_SCHEMA = {
    "read_file": {"properties": ["limit", "offset", "path"], "required": ["path"]},
    "write_file": {"properties": ["content", "path"], "required": ["path", "content"]},
    "append_file": {"properties": ["content", "path"], "required": ["path", "content"]},
    "edit_file": {
        "properties": ["new_string", "old_string", "path", "replace_all"],
        "required": ["path", "old_string", "new_string"],
    },
    "list_files": {"properties": ["max_results", "path", "pattern"], "required": []},
    "grep": {
        "properties": ["ignore_case", "include", "max_results", "path", "pattern"],
        "required": ["pattern"],
    },
    "read_pdf": {"properties": ["max_images", "mode", "pages", "path"], "required": ["path"]},
    "find_files": {
        "properties": ["max_depth", "max_results", "path", "pattern", "timeout"],
        "required": ["pattern"],
    },
    "read_office": {
        "properties": ["max_rows", "max_slides", "mode", "path", "start_row", "start_slide"],
        "required": ["path"],
    },
    "todo_write": {"properties": ["todos"], "required": ["todos"]},
    "read_archive": {"properties": ["action", "max_bytes", "member", "path"], "required": ["path"]},
    "load_skill": {"properties": ["name"], "required": ["name"]},
    "list_skills": {"properties": [], "required": []},
    "remember": {"properties": ["note"], "required": ["note"]},
    "run_shell": {"properties": ["command", "timeout"], "required": ["command"]},
    "history_search": {"properties": ["limit", "query"], "required": ["query"]},
    "fill_template": {
        "properties": ["data", "output", "overwrite", "template"],
        "required": ["template", "output", "data"],
    },
    "read_image": {"properties": ["max_images", "path"], "required": ["path"]},
    "merge_files": {
        "properties": ["inputs", "output", "overwrite", "with_headers"],
        "required": ["inputs", "output"],
    },
    "pdf_tables": {"properties": ["max_tables", "output", "pages", "path"], "required": ["path"]},
    "pdf_merge": {"properties": ["inputs", "output", "overwrite"], "required": ["inputs", "output"]},
    "ocr": {"properties": ["max_files", "output", "pages", "path"], "required": ["path"]},
    "task": {"properties": ["description", "prompt"], "required": ["prompt"]},
    "task_parallel": {"properties": ["tasks"], "required": ["tasks"]},
}


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def load_fixtures() -> list[dict]:
    rows = []
    with FIXTURES.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


# ============================ Fake LLM ============================

class ScriptLLM:
    """按脚本回放模型行为；arguments 可以是 dict（自动 json.dumps）或原始字符串。"""

    def __init__(self, script: list[dict]) -> None:
        self.script = list(script)
        self.calls = 0
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    def stream(self, messages, tools, max_tokens=None, **kwargs):
        self.calls += 1
        step = self.script.pop(0) if self.script else {"content": "（脚本已用尽）"}
        content = step.get("content") or ""
        if content:
            yield {"type": "text", "text": content}
        calls = []
        for index, call in enumerate(step.get("tool_calls") or []):
            args = call.get("arguments")
            if not isinstance(args, str):
                args = json.dumps(args or {}, ensure_ascii=False)
            calls.append(
                {"id": f"call_{self.calls}_{index}", "name": call["name"], "arguments": args}
            )
        yield {
            "type": "final",
            "content": content,
            "tool_calls": calls,
            "finish_reason": step.get("finish_reason") or ("tool_calls" if calls else "stop"),
        }

    def complete(self, messages, max_tokens=4096, temperature=0.2) -> str:
        return ""


class FakeCompletions:
    def __init__(self, steps: list[list]) -> None:
        self.steps = list(steps)
        self.kwargs: list[dict] = []

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        return iter(self.steps.pop(0))


def llm_chunk(content=None, finish=None):
    delta = NS(content=content, reasoning_content=None, tool_calls=None, model_extra=None)
    return NS(usage=None, choices=[NS(delta=delta, finish_reason=finish)])


def fake_llm(cfg: Config, steps: list[list]) -> LLM:
    llm = LLM(cfg)
    llm.client = NS(chat=NS(completions=FakeCompletions(steps)))
    return llm


def read_transcript_events(agent: Agent) -> list[dict]:
    events = []
    path = pathlib.Path(agent.session_path)
    if not path.is_file():
        return events
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def make_agent(tmp: pathlib.Path, script: list[dict], **overrides) -> Agent:
    options = dict(
        workspace=tmp,
        api_key="test",
        auto_approve=True,
        compact_enabled=False,
        parallel_reads=False,
        max_steps=5,
        auto_continue=1,
        auto_advance=2,
    )
    options.update(overrides)
    return Agent(Config(**options), UI(color=False), llm=ScriptLLM(script))


# ============================ fixtures 回放 ============================

def run_fixture_replay(fixtures: list[dict]) -> None:
    print("\n== 1. 参数回放 fixtures（逐条断言）==")
    real = [item for item in fixtures if str(item["source"]).startswith("real:")]
    derived = [item for item in fixtures if str(item["source"]).startswith("derived:")]
    check("fixtures 总数 ≥173", len(fixtures) >= 173, f"实际 {len(fixtures)}")
    check("真实样本与派生样本都有标注", len(real) > 0 and len(derived) > 0,
          f"real={len(real)} derived={len(derived)}")
    bad_label = [
        item["id"] for item in fixtures
        if not str(item.get("source", "")).startswith(("real:", "derived:"))
    ]
    check("每条 fixture 都有来源标注(real/derived)", not bad_label, str(bad_label[:5]))

    tools_covered = {item["tool"] for item in fixtures}
    check("fixtures 覆盖全部工具（含 task/task_parallel）",
          set(EXPECTED_SCHEMA) <= tools_covered,
          str(sorted(set(EXPECTED_SCHEMA) - tools_covered)))

    for item in fixtures:
        fid, tool, raw, expect = item["id"], item["tool"], item["raw_arguments"], item["expect"]
        source = item.get("source", "?")
        note = item.get("note", "")
        label = f"{fid} {tool} [{source.split(':')[0]}/{note}]{source}"[:110]
        if expect.get("kind") == "repair":
            ok = False
            detail = ""
            try:
                data = parse_arguments(raw)
                normalized = normalize_arguments(tool, data)
                schema_error = validate_arguments(tool, normalized)
                ok = normalized == expect.get("args") and not schema_error
                if ok and expect.get("must_contain"):
                    blob = json.dumps(normalized, ensure_ascii=False)
                    missing = [text for text in expect["must_contain"] if text not in blob]
                    ok = not missing
                    detail = f"缺少 {missing}" if missing else ""
                if not ok and not detail:
                    detail = f"得到 {json.dumps(normalized, ensure_ascii=False)[:90]}"
                    if schema_error:
                        detail = f"schema 拒绝：{schema_error[:80]}"
            except ToolError as exc:
                detail = f"修复失败：{str(exc)[:90]}"
            check(f"回放 {label}", ok, detail if not ok else "")
        else:
            rejected = False
            text = ""
            try:
                data = parse_arguments(raw)
            except ToolError as exc:
                rejected = True
                text = str(exc)
            else:
                normalized = normalize_arguments(tool, data)
                schema_error = validate_arguments(tool, normalized)
                rejected = bool(schema_error)
                text = schema_error
            missing = [token for token in expect.get("must_contain") or [] if token not in text]
            ok = rejected and not missing
            detail = ""
            if not ok:
                detail = (
                    f"缺少提示 {missing}；实际：{text[:100]}" if rejected
                    else f"本应拒绝却通过：{json.dumps(data, ensure_ascii=False)[:90]}"
                )
            check(f"回放 {label}", ok, detail)


# ============================ 容错 JSON ============================

def run_tolerant_tests() -> None:
    print("\n== 2. 容错 JSON ==")
    data = parse_arguments('{path: "work/a.txt", offset: "2"}')
    check("未加引号 key 被补引号", data == {"path": "work/a.txt", "offset": "2"}, str(data))

    data = parse_arguments('{"path": “work/a.txt”, "limit": 3}')
    check("全角引号被纠正", data == {"path": "work/a.txt", "limit": 3}, str(data))

    data = parse_arguments("{'path': 'work/a.txt', 'replace_all': true}")
    check("单引号 + JSON 字面量", data == {"path": "work/a.txt", "replace_all": True}, str(data))

    data = parse_arguments(
        '<parameter name="path">work/a.txt</parameter><parameter name="limit">5</parameter>'
    )
    check("旧式 <parameter name=x> XML 被解析", data == {"path": "work/a.txt", "limit": "5"},
          str(data))

    data = parse_arguments('好的：\n```json\n{"path": "work/a.txt"}\n```\n执行吧')
    check("说明文字 + 代码围栏中的 JSON", data == {"path": "work/a.txt"}, str(data))

    data = parse_arguments('{"path": "work/a.txt", "content": "第一行\n第二行"}')
    check("字符串内裸换行被转义", data.get("content") == "第一行\n第二行", str(data))

    # 合法 JSON 不能被“修复”改坏：值里带冒号/逗号/花括号
    raw_ok = '{"path": "a:b,c", "content": "x:y},z"}'
    check("合法 JSON 不被误改", parse_arguments(raw_ok) == json.loads(raw_ok))

    # 截断：必须给出「疑似截断 + 分块写」的可操作提示
    try:
        parse_arguments('{"path": "output/long.md", "content": "第一段还没写完')
        check("截断参数报错", False)
    except ToolError as exc:
        text = str(exc)
        check("截断提示疑似截断", "疑似截断" in text, text[:80])
        check("截断提示建议分块写", "分块写" in text and "append_file" in text, text[:120])

    try:
        parse_arguments("{这不是 JSON")
        check("彻底坏参数仍报错", False)
    except ToolError as exc:
        check("彻底坏参数仍报错", "JSON" in str(exc))

    canonical, err = coerce_arguments('{path: "a.txt", "limit": 3,}')
    check("coerce_arguments 输出恒为合法 JSON",
          err == "" and json.loads(canonical) == {"path": "a.txt", "limit": 3}, canonical)
    canonical, err = coerce_arguments('{"path": "output/x.md", "content": "没写完')
    check("coerce_arguments 修不好时退化为 {}", canonical == "{}" and bool(err), canonical)

    repaired = repair_arguments('{"path": "work/a.txt", "</parameter>": ""}')
    check("模板标签字段被清理", repaired == {"path": "work/a.txt"}, str(repaired))


# ============================ 别名方向 ============================

def run_alias_tests() -> None:
    print("\n== 3. 全工具别名表（alias → canonical，方向不能反）==")
    index = _schema_index()
    expected_tools = set(EXPECTED_SCHEMA)
    missing = sorted(expected_tools - set(_ARG_ALIASES))
    check("别名表覆盖全部工具（含 task/task_parallel）", not missing, str(missing))

    direction_errors: list[str] = []
    for tool, mapping in _ARG_ALIASES.items():
        props = set(((index.get(tool) or {}).get("properties") or {}).keys())
        for alias, canonical in mapping.items():
            if canonical not in props:
                direction_errors.append(f"{tool}: {alias}→{canonical}（canonical 不是真实参数）")
            if alias in props:
                direction_errors.append(f"{tool}: {alias} 本身就是真实参数，不该做别名")
    check("别名方向正确（canonical 必须是 schema 里的参数）",
          not direction_errors, str(direction_errors[:6]))

    check("load_skill 方向：skill→name（不是 name→skill）",
          _ARG_ALIASES.get("load_skill", {}).get("skill") == "name"
          and "skill" not in ((index.get("load_skill") or {}).get("properties") or {}),
          str(_ARG_ALIASES.get("load_skill")))
    check("remember 方向：content→note（不是 note→content）",
          _ARG_ALIASES.get("remember", {}).get("content") == "note"
          and "content" not in ((index.get("remember") or {}).get("properties") or {}),
          str(_ARG_ALIASES.get("remember")))

    no_alias = [
        tool for tool, schema in index.items()
        if (schema.get("properties") or {}) and not (_ARG_ALIASES.get(tool) or {})
    ]
    check("有参数的工具都配了别名", not no_alias, str(no_alias))

    # 抽查 normalize：别名 + 类型纠正组合
    normalized = normalize_arguments(
        "read_file", {"file_path": "readme.md", "offset": "3", "limit": "7"}
    )
    check("read_file 别名+数字纠正", normalized == {"path": "readme.md", "offset": 3, "limit": 7},
          str(normalized))
    normalized = normalize_arguments(
        "fill_template",
        {"file": "t.docx", "out": "o.docx", "fields": '{"name": "张三"}', "overwrite": "是"},
    )
    check("fill_template 别名+对象纠正",
          normalized == {"template": "t.docx", "output": "o.docx",
                         "data": {"name": "张三"}, "overwrite": True}, str(normalized))
    normalized = normalize_arguments(
        "todo_write", {"items": {"task": "单条", "status": "pending"}}
    )
    check("todo_write 对象当数组→包成 list",
          normalized == {"todos": [{"task": "单条", "status": "pending"}]}, str(normalized))


# ============================ 类型纠正 ============================

def run_type_tests() -> None:
    print("\n== 4. 类型纠正（数字/布尔/数组/对象）==")
    base = {"path": "a.txt", "old_string": "a", "new_string": "b"}
    for raw, expected in (("true", True), ("yes", True), ("1", True), ("是", True),
                          ("false", False), ("no", False), ("0", False), ("否", False)):
        got = normalize_arguments("edit_file", {**base, "replace_all": raw})["replace_all"]
        check(f"布尔字符串 {raw!r}→{expected}", got is expected, repr(got))

    got = normalize_arguments("edit_file", {**base, "replace_all": "maybe"})["replace_all"]
    check("无法识别的布尔保持原样（交给 schema 拒绝）", got == "maybe", repr(got))

    got = normalize_arguments("read_file", {"path": "a.txt", "offset": "12"})["offset"]
    check("字符串数字→int", got == 12 and isinstance(got, int), repr(got))

    got = normalize_arguments("find_files", {"pattern": "*", "timeout": "1,000"})["timeout"]
    check("非法数字字符串不误转", got == "1,000", repr(got))

    got = normalize_arguments(
        "merge_files", {"inputs": '["a.md", "b.md"]', "output": "all.md"}
    )["inputs"]
    check("数组 JSON 字符串→list", got == ["a.md", "b.md"], repr(got))

    got = normalize_arguments(
        "merge_files", {"inputs": "a.md；b.md\nc.md", "output": "all.md"}
    )["inputs"]
    check("逗号/分号字符串→数组", got == ["a.md", "b.md", "c.md"], repr(got))

    got = normalize_arguments(
        "fill_template", {"template": "t", "output": "o", "data": '{"k": 1}'}
    )["data"]
    check("对象 JSON 字符串→dict", got == {"k": 1}, repr(got))

    got = normalize_arguments("merge_files", {"inputs": {"a": 1}, "output": "o"})["inputs"]
    check("对象当数组→包成 list", got == [{"a": 1}], repr(got))


# ============================ 执行前校验 / 不执行 ============================

def run_execute_guard_tests(tmp: pathlib.Path) -> None:
    print("\n== 5. 执行前 schema 校验（失败不执行 + 允许字段 + 示例）==")
    cfg = Config(workspace=tmp, api_key="test", auto_approve=True)
    ctx = ToolContext(cfg)

    ok, out = execute_tool(ctx, "write_file", {
        "path": "param-guard/unknown-field.md",
        "content": "不应该被写出来",
        "encoding": "utf-8",
    })
    check("未知字段被拦下", (not ok) and "不认识参数" in out, out[:90])
    check("未知字段错误给出只接受字段", "只接受" in out and "path" in out, out[:90])
    check("未知字段错误给出正确示例", "示例" in out and '"path"' in out, out[:120])
    check("未知字段时工具未执行", not (tmp / "param-guard" / "unknown-field.md").exists())

    ok, out = execute_tool(ctx, "write_file", {"path": "param-guard/missing.md"})
    check("缺必填参数被拦下", (not ok) and "缺少必填参数" in out and "content" in out, out[:90])
    check("缺必填错误给出示例", "示例" in out and '"content"' in out, out[:120])
    check("缺必填时工具未执行", not (tmp / "param-guard" / "missing.md").exists())

    ok, out = execute_tool(ctx, "read_file", {"path": 123})
    check("类型错被拦下", (not ok) and "参数不合法" in out, out[:90])
    check("类型错提示正确类型", "string" in out, out[:90])

    ok, out = execute_tool(ctx, "read_file", {"path": "work/a.txt", "offset": "abc"})
    check("无法转数字被拦下", (not ok) and "参数不合法" in out, out[:90])

    # 修复成功的参数要真的执行（多步骤：写 + 追加 + 读回）
    raw_args = '{file_path: "param-guard/e2e.md", text: "第一段：真实修复后应写入"}'
    repaired = parse_arguments(raw_args)
    normalized = normalize_arguments("write_file", repaired)
    ok, out = execute_tool(ctx, "write_file", normalized)
    check("修复后的参数真的执行写文件", ok, out[:80])
    ok, out = execute_tool(ctx, "append_file", {
        "file_path": "param-guard/e2e.md", "body": "\n## 第二段\n分块追加成功",
    })
    check("别名 append 成功", ok, out[:60])
    ok, out = execute_tool(ctx, "read_file", {"file_path": "param-guard/e2e.md"})
    content = (tmp / "param-guard" / "e2e.md").read_text(encoding="utf-8")
    check("写+追加内容可读回", ok and "第一段：真实修复后应写入" in content
          and "第二段" in content,
          content.replace("\n", "|")[:100])

    ok, out = execute_tool(ctx, "read_file", {"todos": [{"task": "A", "status": "pending"}]})
    check("参数像是另一个工具→给出工具建议",
          (not ok) and "todo_write" in out, out[:120])

    ok, out = execute_tool(ctx, "write_file", {
        "inputs": ["a.md", "b.md"], "output": "all.md",
    })
    check("写工具参数像合并工具→建议 merge_files",
          (not ok) and "merge_files" in out, out[:120])

    ok, out = execute_tool(ctx, "read_filee", {"path": "a.txt"})
    check("未知工具名→建议最接近的工具",
          (not ok) and "不存在名为" in out and "read_file" in out, out[:120])

    # 校验全部工具：合法参数不得被新校验误伤
    valid_calls = {
        "read_file": {"path": "a.txt"},
        "write_file": {"path": "a.txt", "content": "x"},
        "append_file": {"path": "a.txt", "content": "x"},
        "edit_file": {"path": "a.txt", "old_string": "a", "new_string": "b"},
        "list_files": {},
        "grep": {"pattern": "x"},
        "read_pdf": {"path": "a.pdf"},
        "find_files": {"pattern": "*"},
        "read_office": {"path": "a.docx"},
        "todo_write": {"todos": [{"task": "A"}]},
        "read_archive": {"path": "a.zip"},
        "load_skill": {"name": "x"},
        "list_skills": {},
        "remember": {"note": "x"},
        "run_shell": {"command": "echo hi"},
        "history_search": {"query": "x"},
        "fill_template": {"template": "t", "output": "o", "data": {}},
        "read_image": {"path": "a.png"},
        "merge_files": {"inputs": ["a"], "output": "o"},
        "pdf_tables": {"path": "a.pdf"},
        "pdf_merge": {"inputs": ["a"], "output": "o"},
        "ocr": {"path": "a.png"},
    }
    bad = []
    for name, args in valid_calls.items():
        normalized = normalize_arguments(name, args)
        error = validate_arguments(name, normalized)
        if error:
            bad.append(f"{name}: {error}")
    check("全部内置工具的合法参数可通过新校验", not bad, str(bad[:3]))
    for task_name, item in (("task", TASK_TOOL), ("task_parallel", PARALLEL_TASK_TOOL)):
        if task_name not in _schema_index():
            bad.append(f"{task_name} 不在 _schema_index")
    check("task/task_parallel 纳入 schema 索引", not bad, str(bad[-2:]))


# ============================ tool_example / schema 瘦身 ============================

def run_schema_tests() -> None:
    print("\n== 6. tool_example + schema 瘦身 ==")
    descriptions = {}
    for item in TOOL_SCHEMAS + [TASK_TOOL, PARALLEL_TASK_TOOL]:
        function = item["function"]
        descriptions[function["name"]] = function.get("description") or ""

    bad_example = []
    bad_desc = []
    for name in EXPECTED_SCHEMA:
        example = tool_example(name)
        try:
            parsed = json.loads(example)
        except json.JSONDecodeError:
            bad_example.append(f"{name}: 不是合法 JSON {example!r}")
            continue
        required = EXPECTED_SCHEMA[name]["required"]
        if name == "list_skills":
            # 无参数工具：示例就是空对象才是正确的
            if parsed != {}:
                bad_example.append(f"{name}: 无参数工具示例应为 {{}}，得到 {example!r}")
        elif not isinstance(parsed, dict) or not parsed:
            bad_example.append(f"{name}: 示例为空/非对象 {example!r}")
            continue
        missing = [field for field in required if field not in parsed]
        if missing:
            bad_example.append(f"{name}: 示例缺必填字段 {missing} {example}")
        description = descriptions.get(name, "")
        if "示例" not in description or example not in description:
            bad_desc.append(f"{name}: description 里没有正确示例")
    check("每个工具都有可解析的 JSON 示例（含必填字段）", not bad_example,
          str(bad_example[:4]))
    check("每个工具 description 内嵌正确 JSON 示例", not bad_desc, str(bad_desc[:4]))
    check("未知工具的 tool_example 返回空", tool_example("no_such_tool") == "")

    structure_bad = []
    index = _schema_index()
    for name, expected in EXPECTED_SCHEMA.items():
        schema = index.get(name) or {}
        props = sorted((schema.get("properties") or {}).keys())
        required = list(schema.get("required") or [])
        if props != expected["properties"] or required != expected["required"]:
            structure_bad.append(
                f"{name}: props={props} required={required} 期望 {expected}"
            )
    check("schema 参数结构未改动（只许改描述/示例）", not structure_bad,
          str(structure_bad[:3]))

    # v67.6 新增了 project_overview / read_many 两个工具，v68.3 新增 ask_user（决策卡）；
    # 「瘦身」只针对 v67 原有 22 个工具比较（新工具单列检查有示例即可）。
    _new_tools = {"project_overview", "read_many", "ask_user"}
    _origin_schemas = [
        item for item in TOOL_SCHEMAS
        if (item.get("function") or {}).get("name") not in _new_tools
    ]
    check("v67.6/v68 新增工具（project_overview/read_many/ask_user）不算进瘦身基线",
          len(_origin_schemas) == len(TOOL_SCHEMAS) - 3,
          f"{len(_origin_schemas)}/{len(TOOL_SCHEMAS)}")
    after = len(json.dumps(_origin_schemas, ensure_ascii=False))
    check("schema 比改动前更短（瘦身，仅原有工具）", after < SCHEMA_CHARS_BEFORE,
          f"{SCHEMA_CHARS_BEFORE} → {after}（-{SCHEMA_CHARS_BEFORE - after}）")
    check("schema 瘦身 ≥5%（仅原有工具）", after <= int(SCHEMA_CHARS_BEFORE * 0.95),
          f"{SCHEMA_CHARS_BEFORE} → {after}")
    check("新增工具 description 也带示例", all(
        "示例" in ((item.get("function") or {}).get("description") or "")
        for item in TOOL_SCHEMAS
        if (item.get("function") or {}).get("name") in _new_tools
    ))


# ============================ 截断检测（loop 级）============================

def run_truncation_loop_tests(tmp: pathlib.Path) -> None:
    print("\n== 7. 截断检测（FakeLLM loop 级）==")
    sess.set_sessions_dir(tmp / ".sessions")

    agent = make_agent(tmp, [
        {
            "content": "长报告内容如下，我直接写文件：",
            "finish_reason": "length",
            "tool_calls": [{
                "name": "write_file",
                "arguments": '{"path": "output/long-report.md", "content": "# 第一章\\n'
                             '正文第一段，还没有输出完',
            }],
        },
        {"content": "已改为分块写：首块完成，后续用 append_file。"},
    ])
    answer = agent.run_turn("写一份长报告")
    check("截断后模型拿到提示并继续", answer == "已改为分块写：首块完成，后续用 append_file。",
          answer)
    check("被截断的工具调用未执行", not (tmp / "output" / "long-report.md").exists())
    events = read_transcript_events(agent)
    truncated_events = [e for e in events if e.get("type") == "truncated_tool_call"]
    check("记录了 truncated_tool_call 事件", len(truncated_events) >= 1,
          str(truncated_events[:1]))
    tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
    tool_text = "\n".join(str(m.get("content", "")) for m in tool_msgs)
    check("工具结果回灌「长度上限截断」说明", "长度上限" in tool_text and "截断" in tool_text,
          tool_text[:120])
    check("工具结果提示分块写（write_file + append_file + 2000）",
          "分块写" in tool_text and "write_file" in tool_text
          and "append_file" in tool_text and "2000" in tool_text, tool_text[:220])
    check("截断重试计入 auto_advance",
          int(agent.last_turn_stats.get("auto_advance") or 0) >= 1,
          str(agent.last_turn_stats.get("auto_advance")))
    check("截断回合正常结束", agent.last_turn_stats.get("end_reason") == "completed",
          str(agent.last_turn_stats.get("end_reason")))

    # 参数完整但 finish_reason=length：工具照执行，同时提醒重输完整参数（兼容旧行为）
    agent2 = make_agent(tmp, [
        {
            "content": "我先写文件",
            "finish_reason": "length",
            "tool_calls": [{"name": "write_file",
                            "arguments": {"path": "output/complete.md", "content": "hello 截断"}}],
        },
        {"content": "写好了。"},
    ])
    answer2 = agent2.run_turn("写个短文件")
    check("参数完整的截断调用仍执行", answer2 == "写好了。" and
          (tmp / "output" / "complete.md").is_file(), answer2)
    notes = [str(m.get("content") or "") for m in agent2.messages
             if m.get("role") == "user"]
    check("参数完整时也给长度截断提醒",
          any("长度上限处被截断" in text for text in notes), str(notes[-1])[:100])
    events2 = [e for e in read_transcript_events(agent2) if e.get("type") == "truncated_tool_call"]
    check("参数完整时记为不跳过（incomplete 为空）",
          bool(events2) and events2[0].get("incomplete") == []
          and events2[0].get("skipped") == 0, str(events2[:1]))


# ============================ Qwen3 <tool_call> 兜底 ============================

def run_qwen_tool_call_tests() -> None:
    print("\n== 8. Qwen3 正文 <tool_call> 兜底解析 ==")
    check("代码里有 vLLM hermes 解析器提示",
          "--tool-call-parser hermes" in VLLM_TOOL_PARSER_HINT
          and "vllm" in VLLM_TOOL_PARSER_HINT.lower(), VLLM_TOOL_PARSER_HINT[:80])

    cfg = Config(api_key="x", base_url="http://example/v1", model="qwen3-test")
    content = (
        "好的，我先读配置。\n"
        '<tool_call>{"name": "read_file", "arguments": {"path": "what/config.py"}}</tool_call>'
    )
    llm = fake_llm(cfg, [[llm_chunk(content=content, finish="tool_calls")]])
    events = list(llm.stream([{"role": "user", "content": "读配置"}], [{"type": "function"}]))
    final = events[-1]
    calls = final.get("tool_calls") or []
    check("正文 <tool_call> 被解析成 tool_calls",
          len(calls) == 1 and calls[0]["name"] == "read_file", str(calls))
    check("解析出的参数是合法 JSON",
          json.loads(calls[0]["arguments"]) == {"path": "what/config.py"},
          calls[0]["arguments"] if calls else "")
    check("正文里的 <tool_call> 标签被清除",
          "<tool_call>" not in (final.get("content") or ""), final.get("content")[:80])
    retry_messages = [e.get("message", "") for e in events if e.get("type") == "retry"]
    check("给出 vLLM --tool-call-parser hermes 提醒",
          any("hermes" in text for text in retry_messages), str(retry_messages))

    # 多个 tool_call 块 + 伪 JSON 参数（单引号）
    content2 = (
        "分两步：\n"
        "<tool_call>{'name': 'read_file', 'arguments': {'path': 'a.md'}}</tool_call>\n"
        '<tool_call>{"name": "grep", "arguments": "{\'pattern\': \'TODO\'}"}</tool_call>'
    )
    llm2 = fake_llm(cfg, [[llm_chunk(content=content2, finish="tool_calls")]])
    events2 = list(llm2.stream([{"role": "user", "content": "两步"}], [{"type": "function"}]))
    calls2 = events2[-1].get("tool_calls") or []
    check("多个 <tool_call> 块都解析", len(calls2) == 2, str([c["name"] for c in calls2]))
    check("多个调用的 id 唯一", len({c["id"] for c in calls2}) == 2, str(calls2))
    if len(calls2) == 2:
        check("伪 JSON 参数被复用 repair_arguments 修复",
              json.loads(calls2[0]["arguments"]) == {"path": "a.md"}
              and json.loads(calls2[1]["arguments"]) == {"pattern": "TODO"},
              str([c["arguments"] for c in calls2]))

    # 没有 <tool_call> 时不得误产生工具调用
    llm3 = fake_llm(cfg, [[llm_chunk(content="只是普通回答，没有工具。", finish="stop")]])
    events3 = list(llm3.stream([{"role": "user", "content": "聊天"}], [{"type": "function"}]))
    check("普通正文不误判为工具调用", not (events3[-1].get("tool_calls") or []),
          str(events3[-1].get("tool_calls")))

    # 协作接口（task-4）：LLM.stream 支持按次传 max_tokens，老调用保持兼容
    print("\n== 9. LLM.stream 按次 max_tokens（兼容老调用）==")
    cfg_max = Config(api_key="x", base_url="http://example/v1", model="qwen3-test",
                     max_tokens=4321)
    steps = [[llm_chunk(content="ok", finish="stop")] for _ in range(3)]
    llm_max = fake_llm(cfg_max, steps)
    list(llm_max.stream([{"role": "user", "content": "hi"}], None))
    check("不传 max_tokens 时沿用 cfg.max_tokens",
          llm_max.client.chat.completions.kwargs[-1]["max_tokens"] == 4321,
          str(llm_max.client.chat.completions.kwargs[-1].get("max_tokens")))
    list(llm_max.stream([{"role": "user", "content": "hi"}], None, max_tokens=256))
    check("按次传入 max_tokens 生效",
          llm_max.client.chat.completions.kwargs[-1]["max_tokens"] == 256,
          str(llm_max.client.chat.completions.kwargs[-1].get("max_tokens")))
    list(llm_max.stream([{"role": "user", "content": "hi"}], None))
    check("按次覆盖不影响下一次默认值",
          llm_max.client.chat.completions.kwargs[-1]["max_tokens"] == 4321,
          str(llm_max.client.chat.completions.kwargs[-1].get("max_tokens")))


# ============================ 复杂多步骤端到端（证据可核对）============================

def run_complex_workflow_tests(tmp: pathlib.Path) -> dict:
    print("\n== 9. 复杂多步骤：修复参数 → 写/追加/清单/读回（真实文件证据）==")
    sess.set_sessions_dir(tmp / ".sessions")
    agent = make_agent(
        tmp,
        [
            {"tool_calls": [{
                "name": "write_file",
                # 未加引号 key + 别名 file_path → 修复后才能执行
                "arguments": '{file_path: "workflow/report.md", "content": '
                             '"# 数据底座分层\\n第一段：ODS+DWD+DWS+ADS 四层。"}',
            }]},
            {"tool_calls": [{
                "name": "append_file",
                # 单引号伪 JSON + 别名 body → 修复后才能执行
                "arguments": "{'path': 'workflow/report.md', 'body': "
                             "'\\n## 第二段\\n分块写入完成，共两块。'}",
            }]},
            {"tool_calls": [{
                "name": "todo_write",
                # items→todos 别名 + 中文状态（工具里映射为 completed）
                "arguments": '{"items": [{"task": "写报告", "status": "完成"}, '
                             '{"task": "校验内容", "status": "pending"}]}',
            }]},
            {"tool_calls": [{
                "name": "read_file",
                "arguments": '{"file_path": "workflow/report.md"}',
            }]},
            {"content": "完成：报告已写、已分块追加、已读回校验。"},
        ],
        max_steps=8,
        auto_advance=0,
    )
    answer = agent.run_turn("写一份分层的报告并自检")
    check("多步骤回合正常结束", answer.startswith("完成"), answer)

    report = tmp / "workflow" / "report.md"
    content = report.read_text(encoding="utf-8") if report.is_file() else ""
    check("写文件（未加引号 key+别名）真的落盘", report.is_file())
    check("第一段内容正确", "第一段：ODS+DWD+DWS+ADS 四层" in content, content[:60])
    check("追加段落内容正确（单引号伪 JSON 修复）", "第二段" in content and "分块写入完成" in content,
          content.replace("\n", "|")[:100])
    import hashlib

    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    check("报告内容可核对（sha256 非空）", len(digest) == 16, digest)

    tool_msgs = [str(m.get("content") or "") for m in agent.messages if m.get("role") == "tool"]
    check("read_file 读回内容含两段",
          any("第一段" in text and "第二段" in text for text in tool_msgs),
          str(tool_msgs[-1])[:100] if tool_msgs else "")
    check("todo_write 状态被规范化",
          [item["status"] for item in agent.ctx.todos] == ["completed", "pending"],
          str(agent.ctx.todos))
    check("重名参数被修复后历史仍是合法 JSON",
          all(json.loads(call["function"]["arguments"])
              for message in agent.messages
              if message.get("role") == "assistant" and message.get("tool_calls")
              for call in message["tool_calls"]))
    events = read_transcript_events(agent)
    repaired_events = [e for e in events if e.get("type") == "arguments_repaired"]
    check("记录 arguments_repaired 事件（证明走的是修复路径）",
          len(repaired_events) >= 2, f"{len(repaired_events)} 条")
    check("多步骤场景未误触发截断事件",
          not any(e.get("type") == "truncated_tool_call" for e in events))
    check("工具调用次数 = 4", agent.last_turn_stats.get("tool_calls") == 4,
          str(agent.last_turn_stats.get("tool_calls")))

    evidence = {
        "scenario": "复杂多步骤：修复非法参数后真实执行写/追加/清单/读回",
        "session": agent.session_id,
        "report_path": str(report.relative_to(tmp)),
        "report_chars": len(content),
        "report_sha256_16": digest,
        "todos": agent.ctx.todos,
        "events": [e for e in events if e.get("type") in
                   ("arguments_repaired", "truncated_tool_call", "tool_call")][:20],
        "tool_calls": agent.last_turn_stats.get("tool_calls"),
        "answer": answer,
    }
    return evidence


# ============================ 证据输出 ============================

def write_evidence(fixtures: list[dict], extra: dict) -> None:
    """把可核对证据写到 output/param-replay/（测试产物不散落到工作区）。"""
    try:
        evidence_dir = ROOT / "output" / "param-replay"
        evidence_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "fixtures": {
                "path": "tests/data/param-replay-v67.jsonl",
                "total": len(fixtures),
                "real": sum(1 for item in fixtures if str(item["source"]).startswith("real:")),
                "derived": sum(
                    1 for item in fixtures if str(item["source"]).startswith("derived:")
                ),
                "kind_repair": sum(1 for item in fixtures if item["expect"]["kind"] == "repair"),
                "kind_reject": sum(1 for item in fixtures if item["expect"]["kind"] == "reject"),
            },
            "schema": {
                "chars_before": SCHEMA_CHARS_BEFORE,
                "chars_after": len(json.dumps(TOOL_SCHEMAS, ensure_ascii=False)),
            },
            "assertions": {"pass": PASS, "fail": FAIL},
            "complex_workflow": extra,
        }
        (evidence_dir / "evidence-v67.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n证据已写入 {evidence_dir / 'evidence-v67.json'}")
    except OSError:
        pass


# ============================ main ============================

def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_param_repair_"))
    sess.set_sessions_dir(tmp / ".sessions")
    print(f"临时工作区: {tmp}")

    fixtures = load_fixtures()
    run_fixture_replay(fixtures)
    run_tolerant_tests()
    run_alias_tests()
    run_type_tests()
    run_execute_guard_tests(tmp)
    run_schema_tests()
    run_truncation_loop_tests(tmp)
    run_qwen_tool_call_tests()
    workflow_evidence = run_complex_workflow_tests(tmp)

    real = sum(1 for item in fixtures if str(item["source"]).startswith("real:"))
    print(f"\nfixtures 构成: real={real}  derived={len(fixtures) - real}  总数={len(fixtures)}")
    print(f"schema 字符数: 改动前 {SCHEMA_CHARS_BEFORE} → 当前 "
          f"{len(json.dumps(TOOL_SCHEMAS, ensure_ascii=False))}")
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    write_evidence(fixtures, workflow_evidence)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
