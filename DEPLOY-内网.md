# dsagent 内网部署手册

> 适用：**完全不能上外网**的 Windows 64 位机器（银行内网 / 堡垒机环境）
> 目标：把 dsagent（命令行 Agent + 本地网页控制台）跑起来，并且只连内网模型服务
> 预计耗时：30 分钟（不含模型服务部署）

---

## 0. 先看清楚：要拷哪些东西

内网机上需要**两个目录，且必须是同一级**（`setup.cmd` 按相对路径找离线依赖）：

```
D:\ai\                          ← 放在哪个盘都行，建议短路径、不要中文
├─ deepseek_agent\              ← 项目（含 skills/、start-cli.cmd、setup.cmd …）
└─ offline_pkg\                 ← 之前打好的离线包（Python 安装器 + 198 个 wheel）
```

可选但推荐：

```
D:\ai\deepseek_agent-deploy.zip  ← 项目压缩包（已排除 .venv / 密钥 / 演示文件）
```

> ⚠️ 不要从外网机器直接拷 `.venv` 目录——虚拟环境绑定了本机路径，必须在目标机重新 `setup.cmd`。

---

## 1. 装 Python 3.12（离线包里有安装器）

### 方案 A：有管理员权限（推荐）

1. 双击 `D:\ai\offline_pkg\python\python-3.12.10-amd64.exe`
2. 勾选 **Add python.exe to PATH**
3. 选择 **Customize installation** → 安装到 `C:\Python312`（短路径，方便脚本找到）
4. 装完验证：`python -V` 应输出 `Python 3.12.10`

### 方案 B：没有管理员权限

1. 双击同一个安装器
2. **取消勾选 "Install for all users"**（这样不需要管理员）
3. 装到默认用户目录（`%LOCALAPPDATA%\Programs\Python\Python312`）
4. 装完新开一个命令行，`python -V` 或 `py -3.12 -V` 能出版本即可

> `setup.cmd` 会自动依次找：`C:\Python312` → `C:\Program Files\Python312` →
> `%LOCALAPPDATA%\Programs\Python\Python312` → `py -3.12` → PATH 里的 python。
> 找不到会明确提示，不会瞎装。

---

## 2. 放置项目

把 `deepseek_agent` 和 `offline_pkg` 按第 0 节的结构放好，例如 `D:\ai\`。

> 路径**不要**带中文和空格（虽然大部分情况能跑，但会显著增加踩坑概率）。

---

## 3. 安装依赖（离线）

打开 cmd，进入项目目录：

```cmd
cd /d D:\ai\deepseek_agent
setup.cmd
```

`setup.cmd` 会做四件事：

1. 找 Python 3.12
2. 创建 `.venv` 虚拟环境
3. **从 `..\offline_pkg\wheels` 离线安装 42 个 wheel**（全程不联网）
4. 自动跑部署自检

看到 `结论：环境就绪 ✅` 就说明装好了。

> 如果第 3 步报 `No matching distribution found`，说明 wheelhouse 没放对位置，
> 检查 `D:\ai\offline_pkg\wheels\base` 和 `...\agent` 是否存在。

### 情况 B：目标机已经装好 Python 和依赖（跳过第 3 步）

如果内网机已经有 Python 3.12，并且装好了 `requirements.txt` 里的包，可以**不建 venv**。

先验证依赖齐不齐：

```cmd
python -c "import openai, rich, mcp, starlette, uvicorn, fitz, PIL"
```

- 没报错 → 直接跳到第 4 步。`start-cli.cmd` / `run-web.cmd` / `start-cli.cmd model` / `start-cli.cmd check`
  会**自动选择解释器**：优先项目 `.venv`，没有就用系统 `python`。
- 报 `ModuleNotFoundError` → 用内网 pip 源补装：
  ```cmd
  python -m pip install -r requirements.txt -i http://<内网PyPI源>/simple
  ```
  或者直接跑 `setup.cmd`（从离线 wheelhouse 建 venv，最稳）。

---

## 4. 配置模型服务

复制配置模板，改成本内网模型地址：

```cmd
copy .env.intranet.example .env
notepad .env
```

### 情况一：模型服务在本机（vLLM / Ollama）

```ini
DSAGENT_OFFLINE=1
DEEPSEEK_BASE_URL=http://127.0.0.1:8000/v1     # vLLM 默认端口
DEEPSEEK_MODEL=Qwen3-27B-Instruct
DEEPSEEK_API_KEY=EMPTY
```

Ollama 的话：

```ini
DEEPSEEK_BASE_URL=http://127.0.0.1:11434/v1
DEEPSEEK_MODEL=qwen3:14b
```

### 情况二：模型服务在另一台内网机器（GPU 服务器）

```ini
DSAGENT_OFFLINE=1
DEEPSEEK_BASE_URL=http://10.0.0.20:8000/v1     # 换成那台机器的内网 IP
DEEPSEEK_MODEL=Qwen3-27B-Instruct
DEEPSEEK_API_KEY=EMPTY
```

### `DSAGENT_OFFLINE=1` 是干什么的

开启后**强制校验模型地址必须是本机/内网**：

- 允许：`127.0.0.1 / localhost / 10.x / 172.16-31.x / 192.168.x / 单标签主机名(如 gpu01) / *.local *.internal *.lan *.intranet`
- 拒绝：`api.deepseek.com`、`api.openai.com`、公网 IP、公网域名 → **直接拒绝启动**，防止内网机误连外网

> 模型要求：**必须支持 function calling**（Qwen2.5 / Qwen3 系列都支持）。
> 想做图片/扫描件识别，模型还要支持视觉（Qwen-VL 类）；纯文本模型也能用，只是 `read_pdf` 的图片页看不到。

---

## 4.5 换模型 / 对接内网 Qwen（只填 URL + Key）

**不用手改 `.env`**，用向导最省事：

```cmd
start-cli.cmd model
```

向导会问你两样东西：

1. **URL**：模型服务的 OpenAI 兼容地址，例如
   - vLLM：`http://10.0.0.20:8000/v1`（也可以只填 `10.0.0.20:8000`，会自动补 `http://` 和 `/v1`）
   - Ollama：`http://10.0.0.20:11434/v1`
   - 本机：`http://127.0.0.1:8000/v1`
2. **token key**：内网 vLLM / Ollama 通常填 `EMPTY`；有网关鉴权就填实际 key

然后向导会自动：

- 拉取 `/models` 列表 → 让你选模型（Qwen 系列直接选）
- 发一次真实对话验证连通
- **测试 function calling**（agent 能不能调工具的关键）
- 写入 `.env`；自动判断是不是内网地址，是就打上 `DSAGENT_OFFLINE=1`

想跳过交互直接配：

```cmd
start-cli.cmd model --url http://10.0.0.20:8000/v1 --key EMPTY --model Qwen3-27B
```

**网页里也能换**：点右上角 **⚙ 模型** → 填 URL + Key → 「获取模型列表」→ 选模型 →「测试并应用」。

**交互模式里临时换**：

```
你 > /model                    查看当前模型/接口
你 > /model Qwen3-27B          只换模型名
你 > /endpoint http://10.0.0.20:8000/v1 EMPTY    换接口和 key
```

### ⚠️ Qwen 部署侧必须开工具解析

如果向导最后提示"没触发工具调用"，说明模型服务没开启 function calling 解析。启动参数参考：

```bash
# vLLM（Qwen 系列用 hermes 解析器）
vllm serve /models/Qwen3-27B --port 8000 \
  --enable-auto-tool-choice --tool-call-parser hermes

# SGLang
python -m sglang.launch_server --model-path /models/Qwen3-27B --port 8000 \
  --tool-call-parser qwen25
```

不开的话 agent 能聊天、但**不会调工具**（不能读写文件/读 PDF）。

---

## 5. 部署自检（不依赖模型也能跑）

```cmd
start-cli.cmd check
```

检查 7 类内容：Python 版本、7 个关键依赖、wheelhouse、配置与离线地址校验、技能发现、目录可写、模型服务可达。

预期输出：

```
结果：通过 15 项，必检失败 0 项，可选项失败 0 项
结论：环境就绪 ✅ 可以运行 start-cli.cmd 或 run-web.cmd
```

- **模型服务没启动**时，第 7 项是 ⚠️ 警告，不算失败——先把环境装好，模型服务后配
- 必检项有 ❌ 时按提示处理，处理后重跑 `start-cli.cmd check`

---

## 6. 启动使用

### 用一个文件启动（推荐，不碰批处理）

把 `start.py` 放在项目目录（和 `dsagent\` 文件夹同级），之后只记这一个文件：

```cmd
python start.py             :: 命令行 Agent（交互模式）
python start.py web         :: 网页控制台 → 浏览器开 http://127.0.0.1:8765
python start.py model       :: 换模型向导（只填 URL + Key）
python start.py model --check   :: 只检查当前模型是否可达
python start.py check       :: 环境自检
python start.py -y "任务"    :: 一次性执行任务
```

- 不依赖 `.cmd` 批处理，不会有中文编码问题
- 不依赖当前目录（在哪个目录执行都行）
- 用 `.venv` 的话把 `python` 换成 `.venv\Scripts\python.exe`

### 命令行模式常用操作

启动：

```cmd
cd /d D:\ai\deepseek_agent
python start.py
```

第一次先换内网模型（只填 URL + Key）：

```cmd
python start.py model
```

进入交互模式后可用：

| 想做的事 | 输入 |
|---|---|
| 直接干活 | 输入中文任务，如：`读一下 demo/研报.pdf 第2页图片里的编号` |
| 看帮助 | `/help` |
| 查看/切换模型 | `/model` ｜ `/model Qwen3-27B` |
| 换接口和 key | `/endpoint http://10.0.0.20:8000/v1 EMPTY` |
| 查看/恢复会话 | `/sessions` ｜ `/resume latest` |
| 查看技能 | `/skills` |
| 查看长期记忆 | `/memory` |
| 压缩上下文（长会话） | `/compact` |
| MCP 状态 | `/mcp` |
| 中断当前回合 | `Ctrl+C` |
| 退出 | `/exit` |

命令行参数（在启动时加）：

| 参数 | 作用 |
|---|---|
| `-y` | 自动允许写文件/执行命令（否则每次问 y/n） |
| `-m 模型名` | 指定模型 |
| `-C 路径` | 指定工作目录（默认项目目录） |
| `--show-thinking` | 显示模型思考过程 |
| `--no-mcp` | 本次不加载 MCP |
| `--skill 技能名` | 启动时预加载技能 |
| `--resume latest` | 接着上次会话继续 |
| `--offline` | 强制只允许内网/本机模型地址 |

一次性执行任务（不进交互）：

```cmd
python start.py -y "把 demo 目录下所有 txt 里的第二行改成'第二行（已修订）'"
```

### 如果 .cmd 双击报错（一片 "is not recognized"）

旧版部署包里的 `.cmd` 批处理文件含中文，在中文 Windows 的 cmd 下会因编码问题被解析成碎片，
出现 `'f' 不是内部或外部命令`、`'sys' ...` 之类错误。**新包里已全部改成纯 ASCII + CRLF，不再有这个问题。**

如果仍然遇到，直接绕过批处理，用 Python 命令启动（前提是依赖已装好）：

```cmd
:: 换模型（URL + Key 向导）
python -m dsagent.modelconfig

:: 网页控制台（浏览器开 http://127.0.0.1:8765）
python -m dsagent.webapp

:: 命令行版
python -m dsagent

:: 环境自检
python -m dsagent.selfcheck
```

如果用的是项目的 `.venv`，把 `python` 换成 `.venv\Scripts\python.exe`。

### 网页控制台（推荐先体验）

```cmd
run-web.cmd
```

浏览器打开 **http://127.0.0.1:8765**（只监听本机，不对外网/局域网暴露）。

界面能力：
- 流式回复；工具调用显示成 `⚙ 工具名 {参数}` + `✓/✗ 结果`
- 工具从 PDF 抽出的图片直接显示缩略图
- 右上角「自动允许写文件/执行命令」勾选框（默认开，可取消）
- 「新会话」按钮清空上下文

### 命令行版（功能更全）

```cmd
start-cli.cmd
```

比网页版多：逐次确认（`y/n/a`）、`/sessions` `/resume` 会话恢复、`/skills` `/memory` `/compact` 等命令、`--skill` 预加载。

---

## 7. 验收清单（逐项打勾）

| # | 检查项 | 命令 / 方法 | 期望 |
|---|---|---|---|
| 1 | Python 版本 | `python -V` | 3.12.x |
| 2 | 依赖装好 | `start-cli.cmd check` | 通过 15 项，必检失败 0 |
| 3 | 离线模式生效 | `.env` 里 `DSAGENT_OFFLINE=1` | 启动不报"公网地址"错 |
| 4 | 模型可达 | `start-cli.cmd check` 第 7 项 | ✅ HTTP 200 |
| 5 | 网页能开 | 浏览器访问 `127.0.0.1:8765` | 出现聊天界面 |
| 6 | 能对话 | 输入"只回复两个字：就绪" | 流式输出"就绪" |
| 7 | 能读本地文件 | 输入"读一下 README.md 前 3 行" | 显示工具调用 + 内容 |
| 8 | 技能加载 | 输入"按技能读 demo/研报.pdf 第 2 页图片" | 出现 `load_skill` + `read_pdf` |
| 9 | 不联网 | 断外网后再问一个普通问题 | 仍正常回答（模型是内网的） |

---

## 8. 常见问题排障

| 现象 | 原因 | 处理 |
|---|---|---|
| 双击 `.cmd` 出现 `'f'`、`'sys'`、`'检依赖是否齐全'` 等一堆"不是内部或外部命令" | 旧版批处理文件含中文，cmd 按 GBK 解析导致行被拆碎 | **用新部署包**（已改纯 ASCII+CRLF）；或直接 `python -m dsagent.modelconfig` 绕过批处理 |
| `没找到 Python 3.12` | 没装 / 没进 PATH | 用离线包装 Python；或自定义 `setup.cmd` 里 `PY_EXE` |
| `pip: No matching distribution found` | wheelhouse 不在 `..\offline_pkg\wheels` | 按第 0 节放好两个目录 |
| `离线模式：模型地址 … 是公网域名，已被拒绝` | `.env` 还指向外网 | 改成内网 IP 或 `127.0.0.1` |
| `模型服务可达 ⚠️ 连不上` | 模型服务没启动 / 端口或 IP 不对 / 防火墙 | 先 `curl http://<ip>:8000/v1/models` 验证 |
| `HTTP 401 / 403` | key 不对 | vLLM/Ollama 占位 key 填 `EMPTY`，具体看模型服务配置 |
| 浏览器打不开 `127.0.0.1:8765` | 服务没起 / 端口被占 | 看 `run-web.cmd` 窗口报错；换端口：`set DSAGENT_WEB_PORT=8766` 再启动 |
| 中文乱码 | 代码页不对 | 脚本已强制 UTF-8；老系统可先 `chcp 65001` |
| 回答里"看不到图片" | 模型不是视觉模型 | 换 Qwen-VL 类模型，或只用文本页 |
| 长 PDF 处理很慢/被压缩 | 模型上下文小 | 用 `pages` 分段读；模型上下文建议 ≥ 32k |

---

## 9. 安全与合规要点（给安全评审）

| 项 | 说明 |
|---|---|
| 监听地址 | 网页控制台只绑 `127.0.0.1`，不对外暴露 |
| 外网访问 | 无（`DSAGENT_OFFLINE=1` 会拒绝公网模型地址） |
| 前端资源 | 单文件内联，无 CDN / 无外部字体 / 无遥测（已验证外部 URL 数 = 0） |
| 依赖来源 | 全部来自离线 wheelhouse（已校验哈希的官方包） |
| 密钥 | 只在 `.env`（已 gitignore），代码无硬编码 |
| 文件访问 | 路径沙箱默认限制在工作目录内；可加 `--allow-outside` 放开 |
| 操作审计 | 所有工具调用可见；会话流水在 `.sessions/*.jsonl`；可加 `--yes` 关闭确认（默认开） |
| 数据出网 | 只有发给模型服务的内容（内网模型则不出网） |

---

## 10. 已知限制

1. **网页版不支持逐次确认**（用勾选框统一控制），完整确认流在命令行版。
2. 网页版**单用户单会话**，多人用需要加认证并改监听地址（要过安全评审）。
3. 不支持在网页里上传文件；文件需已在机器上（命令行版同理）。
4. `starlette 1.10.0 / uvicorn 0.54.0` 版本锁定，**不要单独升级**。
5. 模型必须支持 function calling；不支持的话 agent 只能纯聊天，不能调工具。

---

## 11. 回滚 / 卸载

不需要注册表操作，删目录即可：

```cmd
rmdir /s /q D:\ai\deepseek_agent\.venv      :: 只删虚拟环境
rmdir /s /q D:\ai\deepseek_agent            :: 整体删除
```

Python 3.12 如果不再需要，用系统"应用和功能"卸载。

---

## 附：把项目做成压缩包带到内网

在能上网/有项目的机器上（项目根目录的**上一级**执行）：

```powershell
tar -a -c -f deepseek_agent-deploy.zip deepseek_agent `
  --exclude "deepseek_agent/.venv" `
  --exclude "deepseek_agent/.env" `
  --exclude "deepseek_agent/.sessions" `
  --exclude "deepseek_agent/demo" `
  --exclude "deepseek_agent/output" `
  --exclude "deepseek_agent/.dsagent_images" `
  --exclude "*/__pycache__*"
```

> 注意排除 `.env`——里面有你的公网 API Key，不要带进内网。
