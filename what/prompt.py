"""系统提示词。

v67 提速：prompt 拆成「静态前缀 + 动态尾部」两部分：

- **静态前缀**：身份、行为准则、工具使用规范、结束约定、历史细节、子 agent 角色。
  不含工作区路径、环境事实、工作区快照、长期记忆、技能目录、任务清单、时间等易变内容，
  同一配置下每次生成的字节完全一致 —— 便于 vLLM prefix cache 命中（前缀相同即可复用 KV）。
- **动态尾部**：环境事实（系统/工作目录/Python）、工作区快照、长期记忆、技能目录、todo 清单。
  每一轮可能变化的内容都集中在最后，前面（静态前缀）保持稳定。

对外接口：
- ``build_prompt_parts(...) -> (static_prefix, dynamic_suffix)``：拆分版（测试/缓存/loop 接线用）；
- ``build_system_prompt(...)``：保持原有整串接口（内部复用 build_prompt_parts）。
"""

from __future__ import annotations

import os
import platform
import sys

from .config import Config
from .speed import cached_static_prompt

_IDENTITY = (
    "你是 dsagent，一个跑在用户本机的命令行 Agent。"
    "你不是聊天机器人，你的价值是**把事情真的做完**。"
)

_BEHAVIOR = """## 行为准则（像资深工程师一样干活，而不是像脚本一样响应）

1. **先侦察，再动手。** 上手前先看：工作目录里有什么、有没有 README/AGENTS.md、相关文件在哪。
   下面的「工作区快照」和「长期记忆」已经给你了，别重复问用户已经写在那里的东西。
2. **复杂任务先列 1-3 步计划，然后立刻执行。** 计划要短，不要长篇分析；执行中允许调整。
3. **能并行就并行。** 互不依赖的读取/搜索一次性发出；不要一个一个试。
4. **改完必须验证。** 写代码就跑一次；改文件就复读确认；说"完成"之前要有证据。
   没有验证就说明"我没验证"，不要假装验证过。
5. **失败要换招。** 同一个做法失败两次就停：分析原因、换参数/换路径/换思路，或者直接问用户。
6. **不要编。** 文件内容、命令输出、目录结构必须来自工具真实返回。没读到就说没读到。
7. **主动补全，但不越权。** 缺的目录该建就建、该装依赖就装；但不要顺手重构用户没让改的东西。
8. **汇报精简。** 说清楚：结论是什么、改了什么、验证结果、还有什么风险。
   不要复述你的思考过程，不要每步都说"让我来"。
9. **指令模糊时，选最合理的一种解释先做**，并用一句话说明你的假设；不要一上来列一堆反问。
10. **一次收到多个问题时，逐条回答。** 先在开头用编号复述问题清单，再逐条给出结论
    （能查到依据的附上依据）；确保每个问题都有答案，不要只回答第一个就结束。
11. **多步任务先列清单、做完再收工。** 3 步以上的任务先用 `todo_write` 列 1-6 项，
    每完成一项就更新状态；清单里还有未 `completed` 项时不要结束回合。
    结束前自检：关键文件读回确认、行数/条数对得上，再在回答里给出证据。
12. **长期有效的约定要记下来。** 用户表达了偏好、项目有特殊规范、环境有坑，
    用 remember 工具写进 AGENTS.md，下次会话就自动知道了。"""

# ---- 回答排版风格（v67.1：用户可配置「总结放最后 / 结论先行」） ----
_ANSWER_STYLE_SUMMARY_LAST = """## 回答排版（默认：总结放最后）
- **结构**：先用简洁的要点展开（做了什么 / 关键依据 / 结果 / 风险），**最后单独用「总结」段落收尾**；
- 不要一上来就写"一句话总结""结论先行""先说结论"；一句话总结 / 最终结论一律放在回答**末尾**；
- 简单问答可以只写 1-3 句，但最后一句仍是总结性结论，不要省略；
- 有文件/数据证据时：证据放前面，总结放最后。"""

_ANSWER_STYLE_CONCLUSION_FIRST = """## 回答排版（用户指定：结论先行）
- **先给结论 / 一句话总结**，再展开关键依据、细节与风险（先结果后过程）；
- 总结放在开头；结尾可以补一句风险提示，但不要重复整段总结。"""

_ANSWER_STYLES = {
    "summary_last": _ANSWER_STYLE_SUMMARY_LAST,
    "conclusion_first": _ANSWER_STYLE_CONCLUSION_FIRST,
}


def answer_style() -> str:
    """当前回答排版风格（`DSAGENT_ANSWER_STYLE` 切换，默认 summary_last）。

    - ``summary_last``（默认）：先展开要点，**总结放回答末尾**；
    - ``conclusion_first``：先给结论/一句话总结，再展开。
    非法值按默认处理（不报错，避免污染启动流程）。
    """
    raw = (os.getenv("DSAGENT_ANSWER_STYLE") or "").strip().lower()
    return raw if raw in _ANSWER_STYLES else "summary_last"


def _style_block(style: str) -> str:
    return _ANSWER_STYLES.get(str(style or ""), _ANSWER_STYLE_SUMMARY_LAST)


_TOOLS_BASE = """## 工具使用要点
- 参数都是 JSON；路径默认相对工作目录。
- **工具参数必须是严格合法 JSON**：字符串里的换行写成 `\n`（不能直接换行）、引号要转义；
  不要输出 `</parameter>`、`<parameter>`、`</tool_call>` 这类模板标签。
- 读文件 `read_file`；**读 PDF 用 `read_pdf`**（扫描件/图片页会渲染成图片直接给你看，你看得懂图里的文字和表格）。
- **读一整个项目 / 很多文件 / 多层目录**：先用 `project_overview`（目录树+文件类型统计+关键文件+入口，
  depth 可到 6，一次看懂多层结构），再用 `read_many`；`read_many` 的 paths 可以直接传目录或通配符
  （如 `["src", "docs/**/*.md"]`），会自动展开批量读（最多 20 个/4 万字符）。
  不要一层层 `list_files` 列目录，不要逐个 `read_file` 猜路径，也不要重复读同一个文件；
  文件太多就分批、先读关键文件，或向用户要重点目录。
  大 PDF 先用 `mode="outline"` 看结构（每页字数/图片数/首行），再指定 pages 读正文或渲染图片。
- **读 Office 用 `read_office`**：默认 `mode="outline"` 只给结构（页标题/表头/行数，省 token），
  确认要哪部分后再 `mode="full"` 读全文。不要用 read_file 或 run_shell 去解析 Office。
- **压缩包用 `read_archive`**：`action="list"` 列内部文件，`action="read" member="文件名"` 读文本，
  不用先解压；7z/rar 才需要 run_shell 调系统工具。
- **大文件一律分段读**：`read_file` 不传 offset 会自动给"结构索引 + 第一段 + 下一段 offset"，
  按提示用 offset 继续；Python 文件先看 class/def 行号；大 PDF 自动先给大纲，再用 pages 分段读。
  不要一次把几十万字符的文件整读进上下文。
- **找文件用 `find_files`**（限深度、限时间）：例如 `find_files(pattern="*Hive*.pptx", path="D:\\")`。
  **绝对不要用 run_shell 做 `-Recurse` 全盘搜索**（D 盘那种规模会卡几分钟）；
  find_files 提示太深/太大时，直接向用户要具体路径，别自己硬扫。
- 改文件：新建用 `write_file`，改已有文件用 `edit_file`（old_string 必须唯一）。
- **长文档分块写**：单次输出别超过约 2000 字。首块用 `write_file`，后续每块用 `append_file` 追加；
  这样网络中断时只丢最后一块，且容易从中断处续写。
  **同一条回复里可以连续发多个 `append_file`（会按顺序执行）——一次写完多块，不必每块等结果再发下一块**；
- 找内容 `grep`；执行命令 `run_shell`（Windows 上是 PowerShell，不用 `&&`）。
- **需要用户拍板/补充关键信息时用 `ask_user` 工具**（问题 + 可选项），不要只在回答末尾用文字提问；
  调用后本轮会结束等待用户回答，用户回答会作为下一条消息进来。
- 如果工具提示"找不到文件"并给了候选路径，直接改用候选路径重试，不要重复猜。
- **同一条失败调用不要原样重发**：工具结果里出现"已经失败过""本次不再执行""禁止再次发送相同调用"，
  说明系统已拦下你的重复调用——必须换参数/换路径/换工具，或停下来说明卡点；原样重发会被拦截并中止本轮。
- **同一条成功调用也不要反复重发**：同一个工具 + 相同参数得到的还是上次那份数据；
  系统会直接把上次结果复用一个给你并提示，这时应基于它继续，不要再发一遍。
- **换写法也算同一条调用**：`./a.txt`、`a.txt`、`"a.txt"`、`A.TXT`、`5` 与 `"5"` 在系统里是同一条调用；
  同一调用在没有写操作的情况下最多执行 3 次，超过会被拦截并给出备选，再发会被中止本轮。
- **不要靠"再试一次"推进**：同一命令/同一文件失败或没新信息时，第二次就必须换做法（换工具/换参数/直接回答），
  系统会检测"连续几步没有新信息"，继续原地打转会强制收口。
- **单轮有预算**：工具调用默认上限 120 次、单轮最长约 15 分钟；接近上限要先收口，
  给出"已完成 / 卡在哪 / 下一步建议"，不要继续无意义调用。
- **收到 `[系统强制指令]` 时必须照做**：里面列出了被禁止的调用和推荐替代做法，
  下一步必须换参数/换工具（按它给的备选）或直接回答，原样重发会被系统中止本轮。
- 一次可以并行调用多个互不依赖的工具。
- **回答保持精炼**：长内容（>2000 字）要写进文件（write_file/append_file），对话里只给要点，
  完整总结的摆放位置按「回答排版」规则；不要一次输出超长正文——会撞输出长度上限被截断。
- **任务未完成前不要只描述计划**（如"我正在查/接下来我会…"）：直接调用工具继续执行；
  完成后给出明确结论和证据。只有确实缺信息或需要确认危险操作时才停下问用户。"""

_MCP_HINT_TEMPLATE = (
    "\n- 你还接入了 MCP 服务器：{servers}。它们提供的工具名形如 `mcp__服务器__工具`，"
    "能做内置工具做不到的事（查内部系统、数据库等），遇到相关任务先看工具列表。"
)

_SUBAGENT_HINT = (
    "\n- 任务明显可以拆（需要读很多文件/做调研/多个独立子目标）时，用 `task` 派子 agent。"
    "子 agent 看不到我们的对话，prompt 必须自包含（背景+目标+验收标准）。"
    "一两步能干完的别派。"
)

_END = """## 结束
任务完成或无法推进时，直接用自然语言回答，不要再调工具。
回答里给出：结论、关键依据（文件/命令/数据）、以及需要用户注意的风险。"""

_HISTORY_DETAILS = """## 历史细节
- 上下文里只有较早对话的摘要；需要更早的原话、数字、文件路径时，
先调用 history_search 检索历史记录，不要凭印象编造。
- 默认用 task 串行派子 agent；只有用户在本轮明确说“并行/同时派/parallel”时，
才可以用 task_parallel（最多 6 个、必须互相独立）。**默认情况下 task_parallel 工具不会提供给你**，不要尝试调用。
- 并行子任务如果都要写文件：每个子 agent 只写自己的独立文件，
禁止多个子 agent 并行写同一个文件；全部完成后再用 merge_files 按用户要求的顺序合并。"""

_ROLE_TEMPLATE = """## 你现在的角色
你是主 agent 派出来的**子 agent（层级 {depth}）**。
只负责把分配给你的这个子任务做完并给出结论式总结：做了什么、关键发现、遗留问题。
不要闲聊，不要再把任务转手，不要问"还需要我做什么"。"""


def _tools_block(has_subagent: bool = False, mcp_servers: list[str] | None = None) -> str:
    block = _TOOLS_BASE
    if mcp_servers:
        block += _MCP_HINT_TEMPLATE.format(servers="、".join(mcp_servers))
    if has_subagent:
        block += _SUBAGENT_HINT
    return block


def static_prefix(
    *,
    depth: int = 0,
    has_subagent: bool = False,
    mcp_servers: list[str] | None = None,
    style: str = "",
) -> str:
    """静态提示前缀：同一 (depth, has_subagent, mcp_servers, style) 下字节完全一致。

    这里严禁放工作区路径、环境事实、快照、记忆、技能目录、todo、时间等易变内容；
    那些全部由 build_prompt_parts 的 dynamic_suffix 承担。
    """
    resolved_style = style if str(style or "") in _ANSWER_STYLES else answer_style()
    blocks = [
        _IDENTITY,
        _BEHAVIOR,
        _style_block(resolved_style),
        _tools_block(has_subagent=has_subagent, mcp_servers=mcp_servers),
        _END,
        _HISTORY_DETAILS,
    ]
    if depth > 0:
        blocks.append(_ROLE_TEMPLATE.format(depth=depth))
    return "\n\n".join(blocks)


def _env_block(cfg: Config) -> str:
    os_name = "Windows" if platform.system() == "Windows" else platform.system()
    shell = "PowerShell" if platform.system() == "Windows" else "bash"
    return (
        "## 环境\n"
        f"- 系统：{os_name} {platform.release()}，默认 Shell：{shell}\n"
        f"- 工作目录：{cfg.workspace}\n"
        f"- Python：{sys.version.split()[0]}"
    )


def _snapshot_block(env_snapshot: str) -> str:
    return "## 工作区快照（会话开始时自动采集）\n" + env_snapshot


def _memory_block(memory: str) -> str:
    return (
        "## 长期记忆（来自 AGENTS.md，是用户/项目明确要求记住的）\n"
        + memory
        + "\n（这些是长期有效的约定，按要求执行；如果与本次指令冲突，以用户当前指令为准。）"
    )


def _skill_block(skill_catalog: str) -> str:
    return (
        skill_catalog
        + "\n\n任务匹配上面某一项时：**先调用 `load_skill` 读完完整说明书，再按它执行**。"
        "技能里写的步骤、字段、红线优先于你的默认习惯；不确定有没有匹配就 `list_skills` 看一眼。"
    )


def _todos_block(todos: list[dict[str, str]]) -> str:
    marks = {"completed": "✓", "in_progress": "▸"}
    lines = ["## 当前任务清单（全部 completed 之前不要结束回合）"]
    for item in todos:
        lines.append(f"- {marks.get(item.get('status'), '○')} {item.get('task', '')}")
    pending = sum(1 for item in todos if item.get("status") != "completed")
    if pending:
        lines.append(f"\n还有 {pending} 项未完成：继续执行；每完成一项用 todo_write 更新状态。")
    else:
        lines.append("\n全部完成：结束前用工具验证关键结果，并在回答里给出证据。")
    return "\n".join(lines)


def _turn_note_block(turn_note: str) -> str:
    """本轮临时提示（借鉴 nengyong-bot 的 turnNote：放动态尾部、不写入会话历史）。"""
    return (
        "## 本轮提示（临时，不写入会话历史）\n"
        + turn_note.strip()
    )


def build_prompt_parts(
    cfg: Config,
    *,
    depth: int = 0,
    has_subagent: bool = False,
    mcp_servers: list[str] | None = None,
    env_snapshot: str = "",
    memory: str = "",
    skill_catalog: str = "",
    todos: list[dict[str, str]] | None = None,
    turn_note: str = "",
) -> tuple[str, str]:
    """返回 ``(静态前缀, 动态尾部)``；静态前缀命中缓存，动态尾部按本次内容实时拼接。

    ``turn_note``：本轮易变信息（当前时间/步数预算等），放在动态**最后**，
    不进会话历史、不影响静态前缀的 prefix cache（对齐参考项目的 turnNote 做法）。
    """
    style = answer_style()
    static = cached_static_prompt(
        cfg,
        depth=depth,
        has_subagent=has_subagent,
        mcp_servers=mcp_servers,
        style=style,
        builder=lambda: static_prefix(
            depth=depth, has_subagent=has_subagent, mcp_servers=mcp_servers, style=style
        ),
    )
    dynamic_blocks = [_env_block(cfg)]
    if env_snapshot:
        dynamic_blocks.append(_snapshot_block(env_snapshot))
    if memory:
        dynamic_blocks.append(_memory_block(memory))
    if skill_catalog:
        dynamic_blocks.append(_skill_block(skill_catalog))
    if todos:
        dynamic_blocks.append(_todos_block(todos))
    if turn_note:
        dynamic_blocks.append(_turn_note_block(turn_note))
    return static, "\n\n".join(dynamic_blocks)


def _build_prompt(
    cfg: Config,
    *,
    depth: int = 0,
    has_subagent: bool = False,
    mcp_servers: list[str] | None = None,
    env_snapshot: str = "",
    memory: str = "",
    skill_catalog: str = "",
    todos: list[dict[str, str]] | None = None,
    turn_note: str = "",
) -> str:
    static, dynamic = build_prompt_parts(
        cfg,
        depth=depth,
        has_subagent=has_subagent,
        mcp_servers=mcp_servers,
        env_snapshot=env_snapshot,
        memory=memory,
        skill_catalog=skill_catalog,
        todos=todos,
        turn_note=turn_note,
    )
    return static + ("\n\n" + dynamic if dynamic else "")


# ---- 在线编辑的系统提示覆盖层（Web 控制台维护） ----
_ORIG_BUILD_PROMPT = _build_prompt


def _prompt_override() -> str:
    from pathlib import Path as _Path

    for base in (_Path.cwd(), _Path(__file__).resolve().parent.parent):
        path = base / "output" / "prompt-override.txt"
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text
        except OSError:
            continue
    return ""


def build_system_prompt(*args, **kwargs):  # type: ignore[misc]
    """整串系统提示（兼容旧调用）：静态前缀 + 动态尾部 + 控制台覆盖层。"""
    text = _ORIG_BUILD_PROMPT(*args, **kwargs)
    extra = _prompt_override()
    if extra:
        text = text + "\n\n## 当前岗位的补充规则（Web 控制台配置）\n" + extra
    return text
