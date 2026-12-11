# what（dsagent）· 本地离线 AI 助手

一个可离线运行、带本地网页控制台的 AI 助手：读写本机文件、读 PDF/Office、跑命令、批量处理、会话/记忆/审计。

- **License**: [MIT](LICENSE)
- **仅在本机运行**：默认只监听 127.0.0.1；如需局域网共享请配置 DSAGENT_WEB_HOST=0.0.0.0（无认证模式请自行评估风险）。
- **安全提示**：本工具可执行本机命令、读写文件；不要在不受信任的机器上以 -y（自动批准）模式运行。
- 安装、功能、配置见 [使用文档.md](使用文档.md)。

---
# dsagent · 命令行编码 Agent（会看环境、记事、纠错、压缩上下文）

> 用 DeepSeek（或任意 OpenAI 兼容接口）驱动的终端 Agent。它不只是"工具调用框架"：
> **每轮自动感知工作区、记得住项目约定、找不到文件会自己找、连续失败会换招、长会话自动压缩上下文**。
> 同时支持 PDF（含扫描件/图片页）、MCP 外部工具、子 agent、多模态图片、会话恢复。
> 只依赖 `openai` + `rich` + `mcp` + `pillow` + `pymupdf` 五个包，全部从离线 wheelhouse 安装，可直接跑在内网 Python 3.12 环境。
> 核心约 **3200 行**（含测试和示例约 4200 行），**1695 条测试断言全过**（v67：53 个测试文件 / 0 失败，`python tests/run_all.py` 一键跑；v66 基线 863 条）。

---

## 一、30 秒跑起来

```cmd
cd E:\deepseek_harsee\deepseek_agent

setup.cmd        :: 第一次：建 .venv（Python 3.12）+ 离线装依赖
start-cli.cmd          :: 启动交互模式
```

### 双击启动的权限模式

```text
start-cli.cmd           # 默认 = start.py --allow-outside -y（所有盘可读写 + 不弹确认）
start-cli-outside.cmd   # 所有盘可读写，但写操作仍需确认
python start.py         # 最保守：只在项目目录内，写操作需要确认
```

> `-y` 会自动批准写文件/跑命令，建议配合默认开启的 audit.jsonl 审计；
> 想改回"每次确认"就用 `start-cli-outside.cmd`，或直接 `python start.py`。

### 网页控制台（想先点点看的话）

```cmd
run-web.cmd      :: 然后浏览器打开 http://127.0.0.1:8765
DSAGENT-Desktop.exe  :: v67：双击开桌面窗口（功能=网页全部；无需命令行）
desktop.cmd      :: 同上（cmd 版入口，等价 exe）
```

或者用**单文件入口**（不依赖批处理，最稳）：

```cmd
python start.py             :: 命令行
python start.py web         :: 网页控制台
python start.py model       :: 换模型向导
python start.py check       :: 环境自检
```

- 聊天 + 工具调用可见 + 图片预览，写文件/执行命令默认自动允许（页面右上角可取消勾选）
- 顶部显示：模型 / 技能数 / 会话 ID / MCP 状态；「新会话」按钮清空上下文
- 适合快速体验；完整功能（逐次确认、`/sessions` 等斜杠命令、恢复会话）仍在命令行版

直接给任务：

```cmd
:: 普通任务
start-cli.cmd "把 demo 目录下所有 .txt 里的'第二行'改成'第二行（已修订）'，改完读一遍确认" -y

:: 带图片（也可以把图片路径写进文字：看下 @demo/test_image.png 里写了什么）
start-cli.cmd -i demo/test_image.png "这张图里写了什么字？"

:: 显式用 MCP 工具（demo 服务器自带的加法工具）
start-cli.cmd "用 mcp__demo__add 算一下 1234 加 5678" -y

:: 派子 agent
start-cli.cmd "用 task 工具让子 agent 去调研 demo 目录，总结每个文件是干嘛的" -y

:: 会话恢复：接着上次继续 / 恢复指定会话
start-cli.cmd -c "刚才那个方案你改成用异步实现"
start-cli.cmd --resume 20261030-101530-a1b2 "继续把剩下的测试补完"
start-cli.cmd --list-sessions
```

| 参数 | 作用 |
|---|---|
| `-m deepseek-flash` / `-m deepseek-v4-pro` | 选模型（默认 flash；**flash 支持图片**） |
| `-i 图片路径` | 随任务附带图片（可重复） |
| `-y` | 自动允许写文件 / 执行命令 / 调 MCP 工具 |
| `-c, --continue` | **接着最近一次会话继续** |
| `--resume <会话ID>` | **恢复指定会话** |
| `--list-sessions` | 列出历史会话 |
| `--show-thinking` | 显示模型思考过程 |
| `-C 路径` | 指定工作目录 |
| `--max-steps 25` | 单轮最多工具调用轮数 |
| `--mcp-config 路径` | 指定 MCP 配置文件（默认 `mcp.json`） |
| `--no-mcp` | 本次不加载 MCP |
| `--allow-outside` | 允许访问工作目录之外的文件 |

---

## 二、工具一览

### 内置工具

| 工具 | 能力 | 需确认 |
|---|---|---|
| `read_file` | 读**文本**文件（带行号，自动识别 UTF-8/GBK）。**大文件自动分段**：先给结构索引（Python class/def 行号、Markdown 标题、CSV 表头）+ 第一段 + 下一段 offset | 否 |
| `read_pdf` | **读 PDF**：`mode="outline"` 先看每页字数/图片数/首行（省 token）；`auto` **逐页智能判断**：有文本层抽正文+**自动识别表格转 markdown**，扫描/图表页渲染成图片；支持页码范围 | 否 |
| `read_office` | **读 PPT/Word/Excel**：默认 `mode="outline"` 给结构（页标题/表头/行数/图表数），`mode="full"` 读全文，`mode="charts"` **把图表转成数据表**（分类/系列/数值） | 否 |
| `read_archive` | **读压缩包**（zip/tar/tar.gz）：列内部文件、直接读单个文本，不用先解压 | 否 |
| `find_files` | **按文件名找文件**：限深度、限时间（默认 15s）、限结果数，不会把盘扫死 | 否 |
| `write_file` | 新建/覆盖文件（自动建目录） | ✅ |
| `append_file` | **追加写**（文件不存在则新建）：长文档分块写，网络中断只丢最后一块 | ✅ |
| `edit_file` | 精确字符串替换（唯一性校验） | ✅ |
| 参数容错 | 自动纠正字段别名（file_path→path、cmd→command 等）、字符串数字转数字；并按 JSON Schema 校验，错参返回明确提示 | — |
| `list_files` | glob 列目录（跳过 .git/.venv/node_modules） | 否 |
| `grep` | 正则搜内容，返回 `文件:行号: 内容` | 否 |
| `run_shell` | 执行命令（Windows 上 PowerShell），带超时 | ✅ |
| `remember` | 把**长期有效的约定**写进 `AGENTS.md`（下次会话自动加载） | 否 |
| `todo_write` | **任务清单**：多步任务先列 1-6 项、逐项打勾；清单没全完成时程序会强制继续，不许提前结束回合 | 否 |
| `load_skill` | **加载技能说明书**（步骤/字段/红线），匹配到技能时必须先调 | 否 |
| `list_skills` | 列出所有可用技能 | 否 |
| `task` | **派子 agent** 做自包含子任务 | 否（子 agent 内部操作照常确认） |

### MCP 外部工具（动态加载）

`mcp.json` 里配置的 MCP 服务器连上后，它们的工具会自动出现在模型工具列表里，
名字格式 `mcp__服务器名__工具名`。**换服务器不用改代码**，改配置重启即可。

---

## 二点五、为什么它不像通用框架那么"傻"

通用 Agent 框架的"傻"通常集中在三件事：**不先看环境、不记事、不自我纠错**。dsagent 在这几块做了针对性设计。

### 1）会看环境（每轮自动刷新）

会话开始前自动采集并注入系统提示：

- 顶层目录 + 子项数量、关键文件（README / requirements / mcp.json / AGENTS.md）
- 本机工具链（Python 版本、git/node/java/uv 是否可用、默认 Shell）
- Git 分支 + 未提交改动数
- 最近修改的 8 个文件、文件总数

→ 效果：它不用问"你项目是什么结构"，也不用瞎猜路径。你说"那个研报"，它知道最近改过的是哪个文件。

### 2）会记事（AGENTS.md 长期记忆）

- 用户说"以后输出都放 `output/`"，它会调 `remember` 工具写进 `AGENTS.md`
- **下次新会话自动加载**，不用重复交代
- `/memory` 随时查看；文件是纯文本，可以直接手改

### 3）会纠错（失败熔断 + 模糊路径）

- 工具报"找不到文件"时，自动在工作区里找**同名 / 相似名 / 同类型最近文件**，把候选路径返回给模型
  → 它直接改用候选路径重试，而不是反复瞎猜（例如只给 `研报.pdf`，它能自己找到 `demo/研报.pdf`）
- 连续 2 次工具失败，或重复完全相同的调用 → 注入系统提醒，强制换策略
- 行为准则里写死："改完必须验证"、"不许编造"、"失败两次就换招"

### 4）会并行（只读操作）

同一条消息里的多个只读工具（读文件 / 列目录 / 搜索）用线程池**并行执行**，结果按原顺序回灌。
多文件任务明显更快，界面上会显示 `⚡ 并行执行 N 个只读操作`。

### 5）会压缩上下文

长会话达到阈值（默认 **15 万 token**，可调）时自动把早期对话摘要成一份"工作笔记"：

| 保留 | 丢弃 |
|---|---|
| 目标/要求、已完成的事、关键文件路径、关键数据、未决问题、用户偏好 | 寒暄、重复试探、被推翻的中间方案、冗长工具输出原文 |

- 摘要失败时有**抽取式兜底**，保证永远能压缩（不会因为模型抽风卡死）
- **完整原文仍在 `.jsonl` 流水日志**里，不会丢
- 手动触发：`/compact`；关闭：`--no-compact`；调阈值：`--compact-at 300000`
- 压缩后消息结构保证工具调用/结果成对，不会发出非法消息

---

## 三、六个核心能力怎么用

### 1）MCP 工具协议

`mcp.json`（项目根目录）：

```json
{
  "mcpServers": {
    "demo": {
      "command": "${PYTHON}",
      "args": ["${PROJECT_ROOT}/examples/demo_mcp_server.py"]
    },
    "内部知识库": {
      "url": "http://10.0.0.20:8080/mcp"
    },
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:\\data"],
      "env": { "NODE_OPTIONS": "--max-old-space-size=2048" }
    }
  }
}
```

支持两种传输：

| 写法 | 传输 | 适用 |
|---|---|---|
| `command` + `args` (+ `env`/`cwd`) | **stdio** | 本机进程型 MCP（npx / python / 内部工具） |
| `url` | **streamable HTTP** | 远程 MCP 服务（团队共用知识库、内部系统网关） |

支持占位符（省得写死路径）：

| 占位符 | 含义 |
|---|---|
| `${PROJECT_ROOT}` | 本项目目录 |
| `${PYTHON}` | 当前运行的 Python 解释器（venv 里的那个） |
| `${WORKSPACE}` | 当前工作目录 |
| `${ANY_ENV_VAR}` / `%ANY_ENV_VAR%` | 系统环境变量 |

验证是否接上：

```cmd
start-cli.cmd
你 > /mcp
```

会列出每个服务器的连接状态、工具数量。启动时也会打印一行 `MCP 已加载 N 个外部工具`。

**示例服务器** `examples/demo_mcp_server.py` 已经自带 4 个工具（add / get_time / echo / text_stats），
跑 `tests/test_mcp.py` 会真的把它拉起来验证一遍。

> 安全提醒：MCP 工具默认**需要确认**（除非加 `-y`）。接第三方 MCP 服务器前先看清楚它提供了什么工具——它是在你本机以你的权限运行的。

### 2）子 agent

主 agent 觉得任务可以拆，就会调用 `task` 工具派一个子 agent：

```
⚙ task {"description": "调研 demo 目录", "prompt": "统计 demo 目录下所有文件..."}
┌─ 子 agent d1：调研 demo 目录
  ⚙ list_files {"path": "demo", "pattern": "**/*"}
  ⚙ read_file  {"path": "demo/hello.txt"}
  ...
└─ 子 agent 完成：调研 demo 目录（1832 in / 96 out）
✓ 子任务「调研 demo 目录」已完成。子 agent 的结论：...
```

特点：

- **独立上下文**：子 agent 看不到主对话，所以模型的 `prompt` 必须自包含（系统提示词里已经这样要求它了）。
- **独立会话日志**：`.sessions/session-xxx-d1.jsonl`。
- **层级限制**：默认最多 1 层（子 agent 不能再派子 agent），防无限递归；改 `DSAGENT_MAX_SUBAGENT_DEPTH` 可调。
- **token 汇总**：子 agent 消耗的量会计入主会话总数。
- 子 agent 操作同样走**确认流程**（除非 `-y`）。

### 3）图片输入

`deepseek-flash` 是多模态的（`deepseek-v4-pro` 目前只支持文本），三种附图片的方式：

```cmd
:: 方式一：命令行参数
start-cli.cmd -i demo/test_image.png "这张图里写了什么？"

:: 方式二：文字里写 @路径（自动识别）
start-cli.cmd "看下 @demo/test_image.png 里的表格，把数字提取出来" -y

:: 方式三：交互模式里先排队
你 > /image demo/test_image.png
已加入待发送图片：demo/test_image.png（共 1 张）
你 > 这张图里写了哪两行字？
```

细节：

- 支持 `png / jpg / jpeg / webp / gif / bmp`。
- **自动处理**：长边 > 2048 或 > 1.5MB 的图会先用 Pillow 缩放到 2048 内并转 JPEG，避免请求体过大。
- 坏图会直接报错，不会把垃圾数据发给模型。
- 图片不会写进会话日志（日志里只记路径），不污染日志文件。
- 队列命令：`/images` 查看、`/clear-images` 清空。

### 4）读 PDF（含扫描件 / 图片页）——给基金观点场景量身做的

```cmd
:: 直接让 agent 读（它自己决定用 read_pdf）
start-cli.cmd "读 demo/研报.pdf 前 5 页，把里面的观点和涉及的股票提取出来" -y
```

`read_pdf` 的行为：

| PDF 页面类型 | 处理方式 | 结果 |
|---|---|---|
| 正常文本层 | 抽取文本 | 便宜、快、准确 |
| 带截图/图表的页 | **整页渲染成 PNG，作为图片直接喂给多模态模型** | 表格、K 线图、图片里的文字都能看懂 |
| 纯扫描件（无文本层） | 同上，整页渲染 | 不用装 OCR 引擎也能读 |
| 页数太多 | `pages` 参数分段读（如 `3-8`） | 控制 token 成本 |

参数：`path`、`pages`（`all` / `1-3` / `2,5`）、`mode`（`auto` / `text` / `images`）、`max_images`（默认 4）。

**原理上最关键的一点**：标准工具调用协议只允许工具返回**文本**，没法直接回图片。
所以主循环做了扩展——工具把要展示的图片放进 `ctx.images_out`，loop 在工具结果之后**自动追加一条带图片的用户消息**给多模态模型。这样 `read_pdf` 就能做到"我先抽文本，看不懂的页面直接把图给你看"。

对比一下三条路：

| 方案 | 表格/图表 | 扫描件 | 额外依赖 | 成本 |
|---|---|---|---|---|
| 只抽文本层 | ❌ 丢内容 | ❌ 读不出 | 无 | 最低 |
| OCR（RapidOCR/Tesseract） | ⚠️ 能出字但丢了结构 | ✅ | onnxruntime + 模型 | 中 |
| **渲染成图给多模态模型（本方案）** | ✅ 保留结构 | ✅ | 无（模型本身多模态） | 按图片算 token |

> 图片缓存落在工作目录下的 `.dsagent_images/`，已 gitignore。

### 5）会话恢复

每次对话都会自动保存，**关掉终端、第二天开机都能接着聊**。

```cmd
:: 接着最近一次会话
start-cli.cmd -c "上次那个解析脚本，把异常处理补上"

:: 恢复指定会话（ID 在退出时和 /sessions 里都能看到）
start-cli.cmd --resume 20261030-101530-a1b2 "继续"

:: 看看有哪些历史会话
start-cli.cmd --list-sessions
```

交互模式里也能随时切：

```
你 > /sessions
你 > /resume 20261030-101530-a1b2
你 > /save
你 > /id
```

存储位置与格式（`.sessions/`）：

| 文件 | 内容 | 用途 |
|---|---|---|
| `session-<id>.json` | 完整状态：messages + token 用量 + 模型 + 工作目录 | `--resume` 恢复 |
| `session-<id>.meta.json` | 轻量元信息：时间、模型、轮数、标题 | `/sessions` / `--list-sessions` 快速列表 |
| `session-<id>.jsonl` | 人类可读流水日志 | 排查问题 / 审计 |

设计细节：

- **每轮对话结束、以及每个工具调用后都会 checkpoint**，异常中断也不丢进度。
- **中途崩溃的会话能修**：恢复时会自动丢弃"assistant 发了 tool_calls 但工具结果不完整"的残缺轮次（`repair_messages`），保证历史能重新发给模型。
- **恢复时会一并还原**：模型（除非你用 `-m` 覆盖）、工作目录（除非你用 `-C` 覆盖）、token 累计。
- **图片不落盘**：历史消息里的图片 base64 会替换成"[历史消息中的图片已省略]"，避免状态文件几百 MB；需要模型重新看图就再 `-i` 一次。
- `/clear` 只清上下文，**不换会话 ID**；想开新会话直接重开 `start-cli.cmd`。

---

### 6）技能（Skill）—— 让 agent 按"做法"办事，而不是每次自由发挥

工具解决"能不能做"，技能解决"做得对不对"。
技能就是一份份**任务说明书**，按需加载、不用改代码就能扩展：

```
skills/
└─ pdf-opinion-extract/
   └─ SKILL.md      ← frontmatter（name / description / when）+ 正文（步骤 / 字段 / 红线）
```

内置 4 个跟你们业务直接相关的技能：

| 技能 | 用途 |
|---|---|
| `pdf-opinion-extract` | 从基金观点 PDF 抽结构化观点（固定字段、页码溯源、置信度、矛盾检测） |
| `ontology-design` | 设计/校验本体（实体/关系/属性/约束），产出 NebulaGraph schema 草案 |
| `report-writing` | 把技术进展整理成汇报材料（结论先行、对比表、风险、下一步） |
| `intranet-deploy` | 内网离线部署检查清单与排障 |

工作机制：

1. 启动时扫描内置 `skills/` 和 `<工作区>/skills/`（同名覆盖），只把**技能目录**（名字 + 一句话 + 适用场景）注入系统提示——不占多少 token
2. 模型判断任务匹配时，调 `load_skill` 读完整正文，再按里面的步骤执行
3. 技能里写的字段定义、检查清单、红线**优先于**模型的默认习惯
4. `--skill NAME` 可以在启动时直接预加载某个技能

```cmd
start-cli.cmd --skill pdf-opinion-extract "把 demo/研报.pdf 抽取成结构化观点" -y
你 > /skills        :: 列出可用技能
```

> 三个概念别混：**工具**=能力（读 PDF/执行命令）、**技能**=做法（这类任务的步骤和标准）、**记忆**=长期约定（项目规范/用户偏好）。

---

## 四、交互模式命令

```
/help              帮助
/exit /quit        退出
/clear             清空上下文（保留系统提示；会话 ID 不变）
/model [名字]       查看当前模型/接口，或切换模型名
/endpoint <url> [key]  切换模型服务地址和 token key
/image <路径>       把图片加入下一条消息（可多张）
/images            查看待发送图片
/clear-images      清空待发送图片
/mcp               查看 MCP 服务器与工具状态
/sessions          列出最近会话
/resume <会话ID>    切换到另一个会话（latest 表示最近一次）
/save              立即保存当前会话
/id                显示当前会话 ID
/compact           手动压缩上下文
/stats             查看运行指标（轮数/步数/工具/耗时/token）
/allow [工具名]     本会话允许写操作/执行命令（无参数=全部允许）
/memory            查看 AGENTS.md 长期记忆
/skills            列出可用技能
```

启动参数补充：`--compact-at N`（压缩阈值）、`--no-compact`、`--no-parallel`（关闭只读并行）。

---

## 五、它是怎么工作的

```
                ┌────────────────────────────────────────────────┐
   你（文字/图片）│  Agent.run_turn()  多轮循环                     │
        │       │                                                │
        ▼       │  1. messages + 全部工具定义（内置+MCP+task）      │
   build_user_ │            │                                    │
   content()    │            ▼                                    │
                │  2. 流式调模型（content + reasoning + tool_calls）│
                │            │                                    │
                │            ▼                                    │
                │  3. 有 tool_calls？                              │
                │     ├─ 内置工具 → tools.py                       │
                │     ├─ mcp__*   → mcp_client.py（异步桥接）      │
                │     ├─ task     → 新建子 Agent 跑完再返回        │
                │     └─ 没有     → 输出最终回答，结束              │
                │            │                                    │
                │            └──── 结果回灌，继续下一轮 ────────────┘
                └────────────────────────────────────────────────┘
```

文件结构：

```
deepseek_agent/
├─ dsagent/
│  ├─ __main__.py   入口：参数、REPL、图片准备、MCP 生命周期、会话恢复
│  ├─ config.py     .env / 环境变量 / CLI 三级配置
│  ├─ prompt.py     系统提示词（含 MCP / 子 agent / 图片说明）
│  ├─ llm.py        OpenAI 兼容客户端：流式、工具调用累积、重试
│  ├─ loop.py       核心循环：调模型 → 分发工具 → 回灌；子 agent；会话持久化
│  ├─ tools.py      6 个内置工具 + task 工具定义 + 路径沙箱
│  ├─ mcp_client.py MCP 客户端：后台线程跑 asyncio，支持 stdio / HTTP
│  ├─ images.py     图片编码、压缩、@路径提取、多模态消息构造
│  ├─ pdf.py        PDF 解析：文本层 + 页面渲染成图片
│  ├─ compact.py    上下文估算 / 安全切分 / 自动摘要（含兜底）
│  ├─ context.py    环境感知 + AGENTS.md 长期记忆
│  ├─ skills.py     技能发现 / frontmatter 解析 / 目录渲染
│  ├─ modelconfig.py 换模型向导：探测接口、拉模型列表、测试工具调用、写 .env
│  ├─ sessions.py   会话持久化 / 恢复 / 崩溃修复
│  ├─ webapp.py     本地网页控制台（Starlette + SSE，127.0.0.1:8765）
│  └─ ui.py         终端渲染、流式输出、操作确认├─ skills/                  内置技能（每个目录一个 SKILL.md）
│  ├─ pdf-opinion-extract/  基金观点 PDF 结构化抽取
│  ├─ ontology-design/      本体设计与 Nebula schema
│  ├─ report-writing/       汇报材料写作
│  └─ intranet-deploy/      内网离线部署检查清单
├─ examples/
│  └─ demo_mcp_server.py   示例 MCP 服务器（4 个工具）
├─ tests/
│  ├─ test_tools.py    内置工具 18 条断言
│  ├─ test_images.py   图片模块 17 条断言
│  ├─ test_mcp.py      MCP 集成测试（真拉服务器，8 条断言）
│  ├─ test_sessions.py 会话模块 21 条断言
│  ├─ test_pdf.py      PDF 解析 20 条断言
│  ├─ test_compact.py  上下文压缩 25 条断言
│  ├─ test_smart.py    环境感知/记忆/模糊路径 18 条断言
│  ├─ test_loop.py     主循环（假模型脚本）27 条断言
│  ├─ test_skills.py   技能系统 26 条断言
│  └─ test_offline.py  内网离线模式 18 条断言
├─ mcp.json         MCP 服务器配置
├─ .env             密钥与模型配置（已 gitignore）
├─ setup.cmd              首次安装（离线建 venv + 装依赖）
├─ bind-python.cmd        绑定用户级/自定义目录的 Python（用户级安装用）
├─ start.py               统一入口（CLI / web / model / check，跨目录可用）
├─ start-cli.cmd          命令行启动（可带参数：model / check / web）
├─ start-cli-outside.cmd  命令行启动（允许访问其他盘，如 D 盘文件）
├─ run-web.cmd            网页控制台
└─ _pick-python.cmd       脚本公用：自动找 Python（env var → python-path.txt → .venv → 系统）
```

几个关键实现点：

1. **MCP 的同步/异步桥接**：MCP SDK 是 async 的，agent 是同步的；`mcp_client.py` 在后台线程里跑一个常驻事件循环，主线程用 `run_coroutine_threadsafe` 调，工具调用超时 180s。
2. **工具名规范化**：`mcp__服务器__工具`，超过 64 字符会截断加哈希（OpenAI function name 有长度限制）。
3. **schema 清洗**：MCP 的 `inputSchema` 里 `$schema` 之类的字段会去掉，转成 OpenAI 能接受的 JSON Schema。
4. **子 agent 防递归**：`depth` 逐层 +1，到 `max_subagent_depth` 就不再给 `task` 工具。
5. **图片压缩在本地做**：base64 直接塞进 data URL，不额外传文件；会话日志只记路径。
6. **工具异常不炸进程**：所有工具（含 MCP）的异常都转成 `错误：...` 文本回灌给模型，让它自己纠正。

---

## 六、换模型 / 换服务商（含内网离线部署）

### 内网离线部署（不联网）

**只有模型服务需要可达**，其余全部本地：

| 组件 | 是否联网 |
|---|---|
| 模型 API | ✅ 唯一需要（指向内网 vLLM / Ollama） |
| 网页控制台 | ❌ 只监听 `127.0.0.1`，无 CDN、无遥测、无外部资源 |
| MCP 示例服务器 | ❌ 本地 Python 子进程（stdio） |
| Python 依赖 | ❌ 全部来自前面打的离线 wheelhouse |
| 工具（读写文件/执行命令/PDF） | ❌ 纯本地 |

配置（复制 `.env.intranet.example` 为 `.env`）：

```ini
DSAGENT_OFFLINE=1                              # 开启离线模式校验
DEEPSEEK_BASE_URL=http://127.0.0.1:8000/v1     # vLLM
DEEPSEEK_MODEL=Qwen3-27B-Instruct
DEEPSEEK_API_KEY=EMPTY
```

`DSAGENT_OFFLINE=1`（或命令行 `--offline`）会**强制校验模型地址**：只允许
`127.0.0.1 / localhost / 10.x / 172.16-31.x / 192.168.x / 单标签主机名 / *.local *.internal *.lan *.intranet`。
配成 `api.deepseek.com` 这类公网地址会**直接拒绝启动**，防止内网机误连外网。

> 内网机部署顺序：拷贝整个项目 + `offline_pkg` → 跑 `setup.cmd`（离线装依赖）→ 改 `.env` 指向本地模型 → `run-web.cmd` 或 `start-cli.cmd`。

### 上下文窗口自适应（内网小窗口模型必填）

```ini
# .env：告诉程序模型窗口多大，压缩阈值自动按 55% 算
DSAGENT_CONTEXT_WINDOW=32768     # 32k 模型填 32768；128k 填 131072
```

- 不填 = 沿用 150k 默认阈值（大窗口模型/公网模型）；
- 也可以手动指定：`DSAGENT_COMPACT_AT=18000`（优先级最高）；
- 接近窗口（>80%）或服务端报 context 超限时，会**自动丢弃较早对话轮次**保证请求能发出；
- `/stats` 会显示：`上下文：约 62%（窗口 32,768 tokens，压缩阈值 18,022）`；
- `--no-compact` 关闭压缩时，防超窗裁剪仍然生效（只丢老对话，不调模型）。

### 关闭思考模式（内网 Qwen3 推荐）

内网 Qwen3 默认开 thinking，工具调用容易乱、流也长。三种关法任选：

```ini
:: .env 里加一行（推荐）
DSAGENT_ENABLE_THINKING=0
```
```powershell
:: 或者启动时临时关
start-cli.cmd --no-thinking
```
```
:: 或者进 CLI 后看状态
/model        # 会显示：思考模式：关闭（客户端强制）/ 服务端默认
```

- 不填 = 不干预，由服务端决定；
- 服务端不认这个参数时（公网部分服务商），程序会自动去掉参数重试一次，不会报错；
- 高级适配（不同服务的参数名不一样）：
  ```ini
  DSAGENT_EXTRA_BODY={"chat_template_kwargs":{"enable_thinking":false}}
  ```

### 一条命令换模型（内网 Qwen / vLLM / Ollama）

```cmd
start-cli.cmd model
```

只需要填两样：**模型服务 URL + token key**（内网 vLLM/Ollama 的 key 通常填 `EMPTY`）。
向导会自动：拉 `/models` 列表 → 选模型 → 真实对话测试 → **function calling 测试** → 写入 `.env`。
内网地址会自动打上 `DSAGENT_OFFLINE=1`。

非交互：

```cmd
start-cli.cmd model --url http://10.0.0.20:8000/v1 --key EMPTY --model Qwen3-27B
```

网页里点右上角 **⚙ 模型** 也能填 URL + Key、拉列表、测试并应用（即时生效，不重启）。

> ⚠️ Qwen 的部署侧要开工具解析，否则 agent 不能调工具：
> vLLM `--enable-auto-tool-choice --tool-call-parser hermes`；
> SGLang `--tool-call-parser qwen25`。

### 换成别家 / 本地模型

`.env`：

```ini
DEEPSEEK_API_KEY=sk-xxx
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
DEEPSEEK_MODEL=deepseek-flash
```

内网自建 Qwen（vLLM / Ollama 任选）：

```ini
# vLLM
DEEPSEEK_BASE_URL=http://10.0.0.10:8000/v1
DEEPSEEK_MODEL=Qwen3-27B-Instruct
DEEPSEEK_API_KEY=EMPTY

# Ollama（本地）
DEEPSEEK_BASE_URL=http://127.0.0.1:11434/v1
DEEPSEEK_MODEL=qwen3:14b
```

> 换模型后注意两点：① 图片输入要求模型支持视觉（Qwen-VL 类可以）；② 工具调用要求模型支持 function calling（Qwen2.5/3 系列支持）。

---

## 七、安全设计

| 风险 | 处理 |
|---|---|
| 误删/误改文件 | `write_file` / `edit_file` 默认逐次确认；`edit_file` 要求 `old_string` 唯一 |
| 乱执行命令 | `run_shell` 默认逐次确认，完整命令先给你看；超时 120s |
| MCP 工具越权 | MCP 工具默认逐次确认；stdio 服务器跑在本机当前用户权限下，接之前要看清 |
| 子 agent 失控 | 层级上限 + 步数上限 + 每次操作仍走确认 |
| 访问系统敏感文件 | 路径沙箱：默认只能在工作目录内 |
| 密钥泄露 | 只从 `.env` / 环境变量读取，代码无硬编码，`.env` 已 gitignore |
| 会话文件泄露 | `.sessions/` 里存完整对话历史，注意目录权限；已 gitignore，不要提交仓库 |
| 图片泄露 | 图片只在本机编码后发给模型接口；日志只记路径不存 base64 |

> ⚠️ 这个 key 已经出现在聊天记录里，正式使用前建议吊销重发。

---

## 八、本次实测记录（2026-10-30，真实 API）

| 测试项 | 结果 |
|---|---|
| `tests/test_tools.py` 内置工具 | **21/21 通过**（含 PowerShell 中文输出不乱码） |
| `tests/test_images.py` 图片模块 | **17/17 通过**（含大图压缩、坏图报错、@路径提取） |
| `tests/test_pdf.py` PDF 解析 | **20/20 通过**（页码范围、文本层、图片页渲染、max_images、错误处理） |
| `tests/test_mcp.py` MCP 集成 | **8/8 通过**（真拉起 stdio MCP 服务器、发现 4 个工具、调用成功） |
| `tests/test_sessions.py` 会话模块 | **21/21 通过**（保存/加载/列表排序/崩溃修复/图片剥离/标题） |
| `tests/test_compact.py` 上下文压缩 | **25/25 通过**（token 估算、安全切分、工具输出裁剪、摘要、故障兜底） |
| `tests/test_smart.py` 环境感知/记忆 | **18/18 通过**（快照、记忆去重、模糊路径候选） |
| `tests/test_loop.py` 主循环（假模型） | **27/27 通过**（工具往返、缓存、熔断提醒、写操作、子 agent、压缩、会话恢复） |
| `tests/test_skills.py` 技能系统 | **26/26 通过**（frontmatter、发现与覆盖、目录渲染、加载工具、注入提示、预加载） |
| `tests/test_offline.py` 内网离线模式 | **18/18 通过**（内网地址放行、公网地址拒绝、配置集成） |
| `tests/test_modelconfig.py` 换模型 | **31/31 通过**（URL 规范化、内网判定、拉模型列表、鉴权/连不上报错、.env 更新、离线自动开关） |
| `tests/test_office.py` Office/找文件 | **20/20 通过**（读 pptx 分页+表格、docx、xlsx、格式报错、find_files 深度/结果限制） |
| `tests/test_batch_a.py` 自动接力/大纲/指标/压缩包 | **24/24 通过**（接力轮数、步数统计、大纲不含正文、zip 读取、二进制拒绝） |
| `tests/test_stream_fix.py` 流式中断修复 | **19/19 通过**（未输出去重试、已输出抛 partial、Agent 自动续写、append_file 追加） |
| `tests/test_json_repair.py` 非法工具参数自愈 | **15/15 通过**（控制字符转义、模板标签清理、历史清洗后重试 400、修不好则跳过但历史合法） |
| `tests/test_auto_advance.py` 未完成推进/参数校验 | **26/26 通过**（"说了不做"、结尾冒号自动推进、字段别名、schema 校验、ck_query 已移除） |
| `tests/test_truncation.py` 长度截断续写 | **13/13 通过**（finish_reason=length 自动续写、次数用完提示、带工具调用时提醒重输） |
| `tests/test_multi_question.py` 多问题逐条回答 | **15/15 通过**（问题计数、提醒注入、单问题不注入、可关闭、多模态消息） |
| `tests/test_big_file.py` 大文件统一分段 | **20/20 通过**（Python 结构索引、Markdown 标题、CSV 表头、PPT start_slide、大 PDF 自动大纲、压缩包截断提示） |
| `tests/test_tool_pairs.py` 工具调用配对自愈 | **12/12 通过**（缺 tool 结果自动补齐、孤儿结果清理、400 后修复重试、中断会话保存前修复） |
| `tests/test_stress.py` 故障压力测试 | **34/34 通过**（非法 env、重复 id、坏文件、畸形参数、中断恢复、压缩不拆配对、异常输出） |
| `tests/test_batch.py` 批量任务/断点续跑 | **20/20 通过**（jsonl/csv/txt/BOM、失败不中断、续跑跳过已完成、失败重试） |
| `tests/test_context_pressure.py` 上下文压力 | **19/19 通过**（5k/9k 阈值压缩、100k 级压力、单轮超长、摘要失败降级） |
| `tests/test_stress_run.py` 真实模型压测框架 | **18/18 通过**（固定任务生成、报告/明细、统计结束原因、单条失败不中断） |
| `tests/test_boundaries.py` 路径/编码/文件类型边界 | **24/24 通过**（中文空格路径、UTF-16/GBK/BOM、docx图/表、xlsx合并/公式、加密PDF、嵌套zip、坏会话） |
| `tests/test_cli_smoke.py` CLI 冒烟 | **17/17 通过**（--version/--help、错误提示无堆栈、exit/EOF、会话列表、/help /id /model /stats /allow 交互命令） |
| `tests/test_perf_baseline.py` 性能基线 | **7/7 通过**（导入<5s、10MB读取、2000行py索引、grep 300文件、30页PDF大纲） |
| `tests/test_todo.py` 任务清单/强制完成 | **18/18 通过**（清单校验、未完成强制推进、次数用完 todo_pending、新回合清旧清单） |
| `tests/test_llm_api.py` 模型接口异常 | **31/31 通过**（流分片重组、429/5xx 重试、断流 partial、stream_options 降级、错误翻译） |
| `tests/test_session_memory.py` 会话/记忆/脱敏 | **14/14 通过**（坏会话文件、坏 transcript、remember 累加与上限、日志隐藏 key/密码） |
| `tests/test_thinking.py` 思考模式开关 | **15/15 通过**（环境变量解析、extra_body 注入、complete 也带参、服务端不支持时自动降级、CLI 参数） |
| `tests/test_context_window.py` 上下文窗口自适应 | **18/18 通过**（窗口→阈值 55%、超限自动裁剪、服务端 context 400 后裁剪重试、关闭压缩也防超窗） |
| `tests/test_pdf_smart.py` PDF 表格智能选择 | **11/11 通过**（文本页抽正文、图片页渲染、表格页自动识别转 markdown、大纲标表格、图片上限） |
| `tests/test_office_charts.py` Office 图表理解 | **15/15 通过**（PPT/Excel 图表分类+系列数值、Word 图表 XML 解析、无图不崩） |
| `tests/test_audit.py` 审计日志 | **16/16 通过**（事件记录、敏感信息脱敏、开关、shell/写文件单独记账、500 条 <0.5s） |
| `tests/test_search_memory.py` 会话搜索/记忆管理 | **17/17 通过**（关键词搜会话、记忆去重、超 3000 字自动归档、/memory clean） |
| `tests/test_webapp.py` Web 页面回归 | **13/13 通过**（页面关键控件、内联 JS 用 node --check 校验、路由函数存在） |
| `tests/test_webapp_api.py` Web 功能 API | **29/29 通过**（info/会话/搜索/统计/记忆/技能/审计/模型信息/压缩/重置/批量/会话切换） |
| `tests/test_deploy_ux.py` 部署体验 | **13/13 通过**（缺配置友好提示、.env BOM 兼容、网页优雅退出） |
| **合计** | **747 条断言全过** |

### 真实任务实测（DeepSeek-V4.1-Flash）

| 场景 | 结果 |
|---|---|
| 环境感知（要求不调工具） | ✅ 准确说出顶层目录、关键文件、工具链、最近修改文件，并主动声明"这些来自快照，我没读文件" |
| 长期记忆跨会话 | ✅ 会话 A 说"输出统一放 output/"，会话 B 直接答"output/"（自动读 AGENTS.md） |
| 模糊路径 | ✅ 只说 `研报.pdf`，自己能定位到 `demo/研报.pdf` |
| 并行只读 | ✅ `⚡ 并行执行 2 个只读操作`，两个文件一次读完 |
| PDF 带图识别 | ✅ 第 2 页图片 `6789`、第 3 页扫描件 `8877` + "该股票已于 10 月 22 日暴雷"全读对；**并主动指出第 1 页看好与第 3 页暴雷矛盾** |
| 长任务自动压缩 | ✅ 修复后复测：自动裁剪旧工具输出 + 跨轮摘要生效（见下） |
| 基础工具链 | ✅ `run_shell` / `write_file` / `edit_file` / `grep` 全链路正确 |
| MCP 工具调用 | ✅ 模型自己发现并**并行调用** `mcp__demo__add`(→42) 和 `get_time`，结果正确 |
| 子 agent | ✅ 主 agent 派子 agent 统计目录，子 agent 三重交叉验证后给结论，主 agent 再抽查（合计 12.5k tokens） |
| 图片识别 | ✅ 读出图片两行中文（`基金经理观点抽取` / `测试编号：DS-2026-42`）+ 黑/红颜色 + 全角冒号 |
| 会话恢复 | ✅ 记住 `7391` → `-c` 恢复后答对 → `--resume <ID>` 再次答对，token 跨会话累计 |

---

## 八点五、性能与稳定性优化记录

| 优化项 | 问题 | 做法 |
|---|---|---|
| PowerShell 中文乱码 | `run_shell` 在 Windows 上按系统代码页输出，中文返回给模型是乱码 | 执行前 `chcp 65001` + 强制 `[Console]::OutputEncoding = UTF8`，子进程注入 `PYTHONUTF8=1` |
| 只读工具重复执行 | 模型同一轮里重复读同一文件/搜同一关键词，白跑一遍还多花 token | 同一轮内按 `(工具, 参数)` 缓存只读结果；**任何写操作/命令执行后自动失效** |
| 子 agent 重复建连 | 每个子 agent 都 new 一个 LLM 客户端，连接池不复用 | 子 agent 复用父 agent 的 LLM 客户端 |
| 上下文压缩抖动 | 阈值低时会连续反复摘要 | 加压缩水位（水位 + keep 条数才允许再次压缩） |
| 记忆重复写入 | 模型自带日期前缀导致 `[2026-10-30] [2026-10-30]` | 统一去掉标签前缀 + 内容去重 |
| 主循环无测试 | 核心循环逻辑（工具往返/熔断/压缩/恢复）没有自动化验证 | 新增 `FakeLLM` 假模型脚本驱动，27 条断言覆盖全部分支，不花钱不联网 |

---

## 八点六、批量任务 / 真实模型压测 / 结束原因

### 批量任务（支持断点续跑）

```powershell
:: 任务文件：.jsonl / .csv / .txt / 目录（目录=每个文件一条"处理文件"任务）
python -m dsagent --batch tasks.jsonl --batch-out output/batch1 -y
:: 中断后重跑同一条命令即可：已成功的自动跳过，失败的自动重试
python -m dsagent --batch tasks.jsonl --batch-out output/batch1 -y
```

- 结果：`output/batch1/results.jsonl`（每条含 steps / tool_calls / end_reason / 耗时 / 错误）
- 汇总：`output/batch1/summary.json`
- 常用参数：`--batch-max 20`（只跑前 20 条）、`--batch-no-resume`（不跳过）

### 真实模型压测

```powershell
python -m dsagent --stress --stress-out output/stress-20261127 -y
```

自动准备测试素材（大 py、pdf、xlsx、待改文件等）并跑 8 个固定任务，产出：
- `report.md`：结束原因统计、工具使用统计、明细表、失败模式提示
- `results.jsonl`：每步明细

压测指标里最有用的是 `end_reason`：`completed` / `max_steps` / `length_truncated` / `unfinished` / `stream_error` / `error`。

## 八点七、图片理解（真实模型实测）

```powershell
python -m dsagent "这张图里写了什么字？只回答文字内容。" -i 截图.png -y
```

实测（DeepSeek-V4.1-Flash）：生成一张写有 `HELLO DSAGENT 2026` 的图片，模型正确识别并主动说明「图片右侧被裁掉」——图片输入链路（编码/注入/多模态）正常。

'## 八点八、PDF 表格 / Office 图表（v17 新增）

### PDF：逐页智能判断

`read_pdf` 的 `mode="auto"`（默认）现在会逐页判断：

- 有文本层 → 抽正文；**检测到表格 → 自动转 markdown 表格**（无需 pdfplumber）
- 扫描件 / 图片页 / 图表页 → 渲染成图片交给多模态模型看
- 返回里带"自动判断：第1页文本层；第2页扫描件→渲染图片"的说明

```
read_pdf(path="研报.pdf", pages="1-5")          # 自动判断
read_pdf(path="研报.pdf", mode="outline")       # 先看结构（含每页表格数）
```

### Office：图表转数据表

```
read_office(path="周报.pptx", mode="charts")    # PPT 图表：类型/分类/系列/数值
read_office(path="附件.docx", mode="charts")    # Word 内嵌图表（XML 缓存数据）
read_office(path="台账.xlsx", mode="charts")    # Excel 图表清单
```

- 大纲模式会标出每页/每表的图表数量；
- 图表数据以数据表形式给出，模型可以直接读数值做分析，**不依赖 LibreOffice**；
- 装了 LibreOffice 的机器后续可再加渲染成图片（当前版本优先保证数据可读）。

'## 八点九、审计日志 / 会话搜索 / 记忆管理（v18 新增）

### 审计日志（默认开启，本地 JSONL）

每个工具调用、写文件、shell 命令、回合结束都会记到工作区 `audit.jsonl`：

```json
{"ts":"2026-11-27T18:10:01","event":"tool_call","tool":"run_shell",
 "arguments":{"command":"dir"},"ok":true,"seconds":0.02}
{"event":"file_write","tool":"write_file","path":"output/报告.md"}
{"event":"turn_end","steps":3,"tool_calls":2,"end_reason":"completed"}
```

- 只追加、不改历史；**异步缓冲**（20 条/轮末落盘，不 fsync），单条约 0.1ms，对速度无感；
- 自动脱敏：API key、Bearer、URL 账号密码不会写进去；
- 关闭：`.env` 加 `DSAGENT_NO_AUDIT=1`；改位置：`DSAGENT_AUDIT_PATH=D:\\audit\\audit.jsonl`；
- 写日志失败不影响主流程。

### 会话搜索

```
/search 关键词
```

在历史会话流水里搜（最近 200 个会话），返回会话 ID、时间、命中次数和上下文片段。

### 记忆管理

```
/memory            # 查看字符数/条目数/归档文件
/memory clean      # 去重 + 把最早条目归档到 AGENTS.archive.md
```

- 超过 3000 字符时，`remember` 会自动去重并把最早条目移到 `AGENTS.archive.md`，不会把上下文撑爆。

'## 八点十、Web 控制台 v2：命令行功能全搬（v19）

打开 `run-web.cmd` → http://127.0.0.1:8765/ （界面默认浅色，右上角 🌙 可切深色），左侧是会话列表 + 功能导航，右上角有：

| 功能 | 说明 |
|---|---|
| **功能面板** | 会话列表/切换、搜索历史会话、运行统计、长期记忆、技能、审计日志、批量任务 |
| **会话** | 点击历史会话直接切换（等于 CLI `/resume`） |
| **搜索** | 关键词搜历史会话（等于 `/search`） |
| **统计** | 轮数/步数/工具/耗时/tokens/上下文%/上一轮结束原因（等于 `/stats`） |
| **记忆** | 查看 AGENTS.md + 去重归档（等于 `/memory`、`/memory clean`） |
| **审计** | 最近审计事件（等于看 audit.jsonl） |
| **批量** | 多行任务批量跑、逐条进度（等于 `--batch`） |
| **压缩上下文** | 一键压缩（等于 `/compact`） |
| **图片** | 底部 🖼 选择、粘贴、拖拽，最多 4 张（等于 `-i`） |
| **自动允许写操作** | 等于 CLI `-y` |

> 本版修了两个 web 老 bug：① Python 字符串里 `\n` 转义把整段 JS 弄挂（"点发送没反应"）；② 启动时页面还在用旧 HTML（赋值语句在 `main()` 之后执行不到）。

## 八点十一、v67 更新（2026-12-07）

一个包包含全部改动；测试先行、可开关回退。核心 5 块：

### 1. 参数防错（小模型救火）

- 执行前 schema 校验：缺必填 / 多传未知字段 / 类型错 → **不执行**，返回「允许字段 + 正确 JSON 示例」；
- 全工具别名表（`file_path/filename/file`→`path`、`cmd`→`command`、`files/paths`→`inputs`、`skill`→`name`…，内置工具全覆盖）；
- 类型纠正（`"3"`→3、`"true"/"是"`→布尔、`"a,b"`→数组、`"{}"`→对象）；
- 容错 JSON（单引号、尾逗号、全角引号、未加引号 key、代码围栏、`</parameter>` 标签、裸换行）；
- 截断检测：`finish_reason=length` + 参数不完整 → 不执行，提示「分块写：`write_file` 首块 + `append_file` 追加，每块 ≤2000 字」；
- 工具描述瘦身 + 每工具内嵌正确 JSON 示例（schema XML 10,152→9,551 字符，描述文字 -43%）；
- Qwen3 把 `<tool_call>{...}</tool_call>` 写正文时自动解析兜底，并提示 vLLM 加 `--tool-call-parser hermes`；
- **220 条真实参数错误回放 fixtures**（real=61 / derived=159），`tests/test_param_repair.py` 317 断言逐条验证「能修复/给对提示」。

### 2. WebSocket 事件通道 + 自动回退

- 新增 `WS /ws/tab?tab=..&since=N`（seq 续传、12s 心跳、done→close 帧，保留 `DSAGENT_WEB_TOKEN` 口令校验）；
- 前端 TransportManager：**WS → 长轮询 → 短轮询** 自动降级，单通道互斥、断线按 seq 续传不丢不重，顶部显示当前通道；
- 开关 `DSAGENT_TRANSPORT=auto|ws|longpoll|poll`（默认 auto）；`longpoll`/`poll` 一键回到 v66 行为，`/api/tab/events` 一行未改；
- 实测：WS live 推送 117.9ms vs 长轮询 wait 唤醒 415.0ms；断线重连 since=lastId+1 零重复。

### 3. 预设按钮修复

- 修「点不动」：下拉框选中即应用并保持选中；参数写入 `output/model-presets.json`（active）+ `.env`；刷新/重启保持；顶栏显示当前预设、思考按钮同步；新增「存为预设」；
- 用本机 Edge 真浏览器 E2E 验证（选中→刷新→仍保持→服务端参数真变）。

### 4. pywebview 桌面壳（双击即用）

- **`DSAGENT-Desktop.exe`** 双击打开独立窗口（WebView2），加载同一个 Web 控制台，**功能与浏览器完全一致**；
- exe 是启动器：自动找项目里的 Python（`.venv`/`python312`/`py -3.12`）再起桌面壳，找不到会弹窗+写日志；`--smoke` 无界面自检；
- 自动探测/拉起后端（只关自己启动的）、WebView2 缺失自动降级浏览器；
- `desktop.cmd` 是等价的 cmd 入口；`docs/desktop-shell.md` 含 PyInstaller 重打包指引与坑。

### 5. 提速项（除「8B/27B 模型分流」外全做）

| 项 | 实测 |
|---|---|
| system prompt 稳定化（静态前缀固定、动态内容后置） | 静态前缀 2647 字符 hash 稳定，真实两轮公共前缀 73% |
| workspace_snapshot 5s 缓存 + 写后失效 | 冷计算 817.7ms → 命中 0.004ms |
| 旧工具输出软裁剪（>24 留最近 6） | 120,300 → 24,540 字符（-79.6%） |
| 工具 schema 按需暴露（首轮 8 核心） | 首轮 schema 9,551 → 3,550 字符（-62.8%） |
| 普通问答 max_tokens 预算 | 8192 → 2048（`DSAGENT_NO_PLAIN_BUDGET=1` 可关） |
| Qwen3 默认关 thinking | 未显式配置时 False，显式配置优先 |

- **写文件提速（v67.3）**：追加写大文件不再全量读取（14MB 文件 55ms→11ms）；写前预览/写后 diff 大文件直接给摘要（119ms→0.3ms）；同一条回复可连续发多个 append_file，写长文档一次往返写完多块；`DSAGENT_WRITE_CHUNK_CHARS` 可调单块字数。
- **主动挖 bug（v67.9）**：修掉 `save/text` 扩展名路径穿越、`upload` 超长文件名 500与同秒覆盖、标签页事件文件无限增长 3 个问题；新增对抗性回归测试 45 条断言。
- **统一 UTF-8（v67.8）**：源码/配置/脚本/文档全部 UTF-8（0 个 GBK 文件），`.cmd` 用 UTF-8 + `chcp 65001`，入口脚本强制 stdout/stderr UTF-8；`tests/test_encoding_utf8.py` 锁定。
- **多层目录（v67.7）**：`project_overview` 支持 depth 到 6（目录树+每目录文件数）；`read_many` 支持传目录/通配符自动展开；单轮目录检索超 15 次会拦截并要求改用概览/批量读。
- **批量读（v67.6）**：`project_overview` 一次看懂整个项目（目录/类型统计/关键文件/入口），`read_many` 一次并行读多个文件（最多 20 个/4 万字符，自动跳过二进制/超大/不存在）；用户说"读整个项目/很多文件"时首轮自动放开，实测 3 次模型调用完成。
- **强制换做法（v67.5）**：重复调用被拦/复用后，除禁止重发外还按工具给出具体备选（read_file→read_pdf/read_office/read_archive/ocr/grep…），本步后注入 `[系统强制指令]`，再原样重发直接中止本轮。
- **拒绝重复成功调用（v67.4）**：同一调用成功执行且结果完全相同时，第 3 次直接复用上次结果（信息不丢）并提示，重复两次仍发则中止本轮；`DSAGENT_DUP_CALL_LIMIT` 可调、`DSAGENT_NO_DUP_BREAKER=1` 可关。
- **拒绝原地复读（v67.2）**：同一条工具调用（工具+相同参数）失败 2 次后不再执行，重复发送直接中止本轮（`end_reason=repeated_tool_failure`）；`DSAGENT_TOOL_FAIL_LIMIT` 可调，`DSAGENT_NO_REPEAT_BREAKER=1` 可关。
- **回答排版可配置（v67.1 按用户反馈）**：默认「先展开要点、最后一段给总结」（总结放末尾）；`.env` 设 `DSAGENT_ANSWER_STYLE=conclusion_first` 可切回旧的「结论先行」样式，重启生效。
- 新增 `tests/run_all.py`：一条命令跑全量并汇总断言数/失败数/耗时（`-k` 过滤、`-j` 并行、`--json` 报告）。

## 九、常见问题

**Q: 内网能用吗？会联网吗？**
只有模型服务需要可达。网页控制台只监听 `127.0.0.1`、MCP 示例是本地进程、依赖来自离线 wheelhouse、页面无 CDN/遥测。
配 `DSAGENT_OFFLINE=1` 后还会强制校验模型地址必须是内网/本机，**配成公网地址直接拒绝启动**。详见「六、换模型 / 换服务商」。

**Q: MCP 服务器连不上？**
先看启动时打印的状态，或交互里 `/mcp`。常见原因：`command` 里的可执行文件不在 PATH（用 `${PYTHON}` 或绝对路径）；npx 类服务器第一次要联网下载；`mcp.json` 不是合法 JSON。

**Q: MCP 服务器的日志会刷屏吗？**
不会。stdio 服务器的 stderr 会被重定向到 `.sessions/mcp-<服务器名>.err.log`，排查问题时去那里看。

**Q: 图片发过去模型说看不到？**
确认模型是 `deepseek-flash`（v4-pro 目前纯文本）。另外图片过大时会自动压缩，极小的图（<50px）可能识别不出内容。

**Q: 子 agent 不调用？**
子 agent 是模型自己判断是否拆任务的。可以在任务里明确说"用 task 工具派子 agent 做"；或者任务本身足够大时它才会拆。

**Q: 想加自己的 MCP 服务器？**
往 `mcp.json` 的 `mcpServers` 里加一项，重启即可，代码不用动。

**Q: 想加内置工具？**
`tools.py` 里写个 `def tool_xxx(ctx, ...)`，加进 `_HANDLERS` 和 `TOOL_SCHEMAS`。

**Q: 换了电脑 / 删了 .sessions 会怎样？**
会话记录就在项目 `.sessions/` 里，整个目录拷走就能带走历史；删了只是丢历史上下文，其他功能不受影响。

**Q: 恢复会话后为什么模型看不到之前的图片？**
历史消息里的图片 base64 不落盘（否则状态文件会很大），恢复时变成"[历史消息中的图片已省略]"。需要模型重新看图就再 `-i` 附一次。

