# -*- coding: utf-8 -*-
"""批量生成 output/ 下的一批交付文件（基于项目真实信息，不臆造数据）。"""
import re, csv, pathlib, datetime as dt

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "output"
OUT.mkdir(exist_ok=True)
TAG = dt.date.today().strftime("%Y%m%d")
made = []

def log(p):
    made.append(p)
    print("OK", p.relative_to(ROOT), f"{p.stat().st_size/1024:.1f}KB")

# ---------- 1. 从 README 解析内置工具表 ----------
readme = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
tools = []
inside = False
for ln in readme:
    s = ln.strip()
    if s.startswith("### 内置工具"):
        inside = True
        continue
    if inside:
        if s.startswith("###") or s.startswith("##"):
            break
        if s.startswith("|") and not set(s.replace("|", "").strip()) <= set("-: "):
            cells = [c.strip() for c in s.strip().strip("|").split("|")]
            if len(cells) == 3 and cells[0] != "工具":
                name = re.sub(r"[`*]", "", cells[0])
                tool = [] if not name.startswith("参数容错") else ["参数容错"]
                tools.append({
                    "tool": name,
                    "desc": re.sub(r"\*\*|`", "", cells[1]),
                    "confirm": cells[2],
                })
assert len(tools) >= 12, f"解析工具表异常，只有 {len(tools)} 条"

p = OUT / f"dsagent-内置工具速查-{TAG}.md"
lines = [f"# dsagent 内置工具速查 · {TAG}", "",
         f"> 数据来源：README.md「二、工具一览 → 内置工具」，脚本 work/gen_batch_files.py 解析，共 {len(tools)} 条。", "",
         "| # | 工具 | 能力 | 需确认 |", "|---|---|---|---|"]
for i, t in enumerate(tools, 1):
    lines.append(f"| {i} | `{t['tool']}` | {t['desc']} | {t['confirm']} |")
lines += ["", "## 使用要点", "- 只读类工具（read_*/grep/find_files/list_files）可并行调用，写/执行类（write_file/edit_file/run_shell）串行确认。",
          "- 大文件先读结构索引（read_file 自动给 Python class/def 行号、Markdown 标题、CSV 表头），再按 offset 分段。",
          "- 多步任务先 `todo_write` 列 1-6 项，清单未全 completed 时程序会强制继续。",
          "- 匹配到技能（intranet-deploy / ontology-design / pdf-opinion-extract / report-writing）时先 `load_skill` 再动手。"]
p.write_text("\n".join(lines) + "\n", encoding="utf-8")
log(p)

p = OUT / f"dsagent-内置工具速查-{TAG}.csv"
with p.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["序号", "工具", "能力", "需确认"])
    w.writeheader()
    for i, t in enumerate(tools, 1):
        w.writerow({"序号": i, "工具": t["tool"], "能力": t["desc"], "需确认": t["confirm"]})
log(p)

# ---------- 2. 模块职责一览（首行 docstring + 行数） ----------
rows = []
for py in sorted((ROOT / "dsagent").glob("*.py")):
    txt = py.read_text(encoding="utf-8", errors="replace")
    body = txt.splitlines()
    doc = ""
    m = re.search(r'^\s*(?:"""|\'\'\')(.*?)(?:"""|\'\'\')', txt, re.S)
    if m:
        doc = " ".join(x.strip() for x in m.group(1).strip().splitlines() if x.strip())
    rows.append({"模块": py.name, "行数": len(body), "说明": doc[:120]})
p = OUT / f"dsagent-模块职责一览-{TAG}.csv"
with p.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["模块", "行数", "说明"])
    w.writeheader()
    w.writerows(rows)
log(p)

print("PHASE1 tools=%d modules=%d total_py_lines=%d" % (
    len(tools), len(rows), sum(r["行数"] for r in rows)))
