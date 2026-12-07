# dsagent 桌面壳使用说明（v67）

> 一句话：**双击 `desktop.cmd` 就能用一个原生窗口使用完整的 dsagent Web 控制台**。
> 窗口里加载的是 `dsagent.webapp` 提供的同一个页面，所以对话、上传、文件预览、
> 任务面板、会话、模板、OCR、DB、远程等现有功能一个都不少——桌面壳只是给网页
> 套了一个原生窗口，并负责后端的自动探测 / 自动起停。

实现文件：

| 文件 | 作用 |
| --- | --- |
| `DSAGENT-Desktop.exe` | **双击即用的桌面版 exe**（PyInstaller 单文件启动器 ~8.6MB，自动找项目里的 Python 并启动桌面壳） |
| `dsagent/desktop.py` | 桌面壳主程序（探测后端 → 起停后端 → 创建 pywebview 窗口） |
| `dsagent/desktop_launcher.py` | 上面 exe 的源码（PyInstaller 打包入口，可自行重打包） |
| `desktop.cmd` | 双击入口（挑 Python 环境后运行 `python -m dsagent.desktop`，等价 exe；杀软误报 exe 时用它） |
| `检查是否v67.cmd` | 更新后的自检脚本：核对 v67 文件是否解压齐全 |
| `tests/test_desktop.py` | 自动化测试（参数、探测、真实起停后端、自检退出码等） |
| `docs/desktop-shell.md` | 本文档 |

> **杀软误报**：PyInstaller 单文件 exe 偶尔会被内网杀软拦（通用误报，不是病毒）——
> 加白名单，或改用功能完全相同的 `desktop.cmd`。
> **不要单独拷贝 exe**：它依赖同目录的 `dsagent\` 和 Python 环境。

---

## 1. 快速开始

### 方式 A：双击 exe（最推荐，不用命令行）

1. 把 `DSAGENT-Desktop.exe` 放在项目根目录（和 `run-web.cmd`、`dsagent\` 同一层）；
2. 双击它；
3. 第一次启动会先自检环境；后端没在跑时自动拉起后端（最多等 15 秒）；
4. 弹出标题为 `dsagent 桌面版` 的窗口，正常使用即可；
5. **直接关窗口**：程序退出，同时关闭"本次启动的"后端。

> exe 是"启动器"：不打包 dsagent 的全部依赖（内网机器本来就有 `.venv`），
> 它会自动找 `.venv\Scripts\python.exe` / `python312\python.exe` / `py -3.12`，
> 找到后运行 `python -m dsagent.desktop`。找不到环境时会弹窗提示 + 写日志
> `output/desktop-launcher.log`（不会"双击没反应"）。
>
> 自检：`DSAGENT-Desktop.exe --smoke`（无窗口，检查依赖/WebView2/后端探测，退出码 0/1）。

### 方式 A2：双击 desktop.cmd（不想用 exe 时）

1. 双击项目根目录的 `desktop.cmd`；
2. 第一次启动会先自检环境；后端没在跑时自动拉起后端（最多等 15 秒）；
3. 弹出标题为 `dsagent 桌面版` 的窗口，正常使用即可；
4. **直接关窗口**：程序退出，同时关闭"本次启动的"后端。

如果机器上没有 Python 环境，`desktop.cmd` 会按 `_pick-python.cmd` 的规则找环境，
找不到时会自动调用 `bind-python.cmd`，与 `run-web.cmd` 的行为一致。

### 方式 B：命令行

```bat
cd /d E:\deepseek_harsee\deepseek_agent
.venv\Scripts\python.exe -m dsagent.desktop
```

常用参数：

```bat
:: 换端口（默认 8765，被占用时用它）
.venv\Scripts\python.exe -m dsagent.desktop --port 8766

:: 只连已有后端，绝不自动启动（先手动 run-web.cmd 时用）
.venv\Scripts\python.exe -m dsagent.desktop --no-backend

:: 直接用系统默认浏览器打开（不建窗口，适合没有 WebView2 的机器）
.venv\Scripts\python.exe -m dsagent.desktop --browser

:: 复用/指定一个已有地址（例如反向代理、另一台机器）
.venv\Scripts\python.exe -m dsagent.desktop --url http://127.0.0.1:8765/

:: 自检（不弹窗口、不起后端，用户排障和测试用）
.venv\Scripts\python.exe -m dsagent.desktop --smoke

:: 只打印启动计划（不建窗口、不起后端）
.venv\Scripts\python.exe -m dsagent.desktop --dry-run
```

### 参数与环境变量

| 参数 | 环境变量 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--port` | `DSAGENT_DESKTOP_PORT` | `8765` | 后端端口；被别的程序占用时会报错并提示换端口 |
| `--host` | `DSAGENT_DESKTOP_HOST` | `127.0.0.1` | 后端监听地址；填 `0.0.0.0` 可开局域网（探测仍走 127.0.0.1） |
| `--url` | `DSAGENT_DESKTOP_URL` | 按 host/port 拼 | 直接指定要加载/探测的地址；非本机地址不会为它启动本地后端 |
| `--no-backend` | `DSAGENT_DESKTOP_NO_BACKEND=1` | 关 | 只探测/复用，不自动启动后端 |
| `--browser` | — | 关 | 用系统默认浏览器代替桌面窗口 |
| `--smoke` | — | 关 | 自检模式，退出码 0/1 |
| `--dry-run` | — | 关 | 试运行，只打印计划 |

优先级：命令行 > 环境变量 > `--url` 里解析出的值 > 默认值。

> 环境变量里写 `1/true/yes/on` 都算开启；例如
> `set DSAGENT_DESKTOP_NO_BACKEND=1`。
> 如果后端设置了访问口令 `DSAGENT_WEB_TOKEN`，窗口里会先显示口令登录页。

---

## 2. 自动探测 / 自动起停后端的逻辑

每次启动按下面的顺序处理，**不会碰用户已有的服务**：

1. **探测目标地址**是否为 dsagent 服务：
   - 先 `GET /api/tab/info`，返回含 `model`/`workspace`/`tab_id` 等字段的 JSON 即判定为 dsagent；
   - 再兜底 `GET /`，页面里出现「本地智能助手」「dsagent 控制台」「what ·」
     或口令登录页「访问口令」也判定为 dsagent；
   - 单次探测超时 1.5 秒，避免拖慢启动。
2. **已有服务 → 直接复用**：例如你正开着 `run-web.cmd`（默认 8765），
   桌面壳只是连上去开窗口，退出时**不会关闭它**。
3. **端口空闲 → 自己启动后端**：用子进程运行同一条命令
   `python -m dsagent.webapp`（等价于 `run-web.cmd`），环境变量
   `DSAGENT_WEB_HOST/DSAGENT_WEB_PORT` 指向本次端口；然后轮询等端口就绪
   （最多 **15 秒**）。后端启动输出追加到 `output/desktop-backend.log`。
4. **端口被非 dsagent 程序占用 → 报错并提示换端口**（不会去杀别人的进程）：

   ```text
   [x] 端口 127.0.0.1:8765 已被其他程序占用（能连通，但不是 dsagent 服务）。
       请换一个端口重试：python -m dsagent.desktop --port 8766
   ```

5. **指定了 `--no-backend` 且没有可用后端 → 报错**，提示先运行 `run-web.cmd`。
6. **退出清理**：窗口关闭 / 浏览器模式结束 / Ctrl+C 时，只结束"第 3 步自己启动的"
   子进程；复用的已有服务原样保留。另外后端被放进 Windows Job Object
   （kill-on-close），即使桌面壳进程被强杀（例如直接关控制台窗口），
   本次启动的后端也会被一起结束，不会留下孤儿进程。

### 为什么用 subprocess 而不是 uvicorn.Server 子线程？

| 方案 | 结论 |
| --- | --- |
| **subprocess 运行 `python -m dsagent.webapp`（采用）** | 与 GUI 主线程、pythonnet/.NET 完全隔离；后端崩溃不会带崩窗口；`terminate/kill + Job Object` 清理是进程级、最可靠；与 `run-web.cmd` 命令、环境、日志行为完全一致 |
| uvicorn.Server 子线程 | 要在 GUI 进程里额外起 asyncio 事件循环，pywebview（WinForms/WebView2）与 uvicorn 的线程/事件循环互相影响时排障困难；`should_exit` 依赖事件循环响应，卡住时关不掉；后端异常退出会污染 GUI 进程上下文 |

代价是多一个 Python 子进程、多约 1~2 秒启动时间；由于"已开网页版"时是直接复用、
秒开，这个代价只在冷启动时出现，可以接受。

---

## 3. 依赖安装（离线 / 在线）

### 3.1 Python 依赖

`requirements.txt` 已追加（v67）：

```text
pywebview==6.2.1
websockets==17.4     # WebSocket 事件通道用
wsproto==1.3.2       # WebSocket 事件通道用
```

`pywebview` 在 Windows 上还会用到 `pythonnet`、`clr_loader`、`proxy_tools`、`bottle`
（pip 会自动按依赖安装；离线时这些 wheel 已经放在
`output/offline-wheels-addon-v67/`）：

```text
pywebview-6.2.1-py3-none-any.whl
pythonnet-3.2.1-cp311.cp312.cp313.cp314.cp315-none-any.whl
clr_loader-0.3.1-py3-none-any.whl
proxy_tools-0.1.0-py3-none-any.whl
cffi-2.1.1-cp312-cp312-win_amd64.whl
pycparser-3.12-py3-none-any.whl
bottle / h11 / websockets / wsproto 等
```

离线安装（项目已提供 `安装离线依赖.cmd`，也可手动）：

```bat
.venv\Scripts\python.exe -m pip install --no-index --find-links output\offline-wheels-addon-v67 ^
    pywebview==6.2.1 websockets==17.4 wsproto==1.3.2
```

在线安装：

```bat
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3.2 WebView2 Runtime（Windows 必需）

桌面窗口内核是 **Microsoft Edge WebView2**。Win10/Win11 一般自带；
**Windows Server / 精简系统 / 部分内网镜像** 可能没有，需要手动安装：

- 下载（选 Evergreen Runtime，独立安装包）：
  <https://developer.microsoft.com/microsoft-edge/webview2/>
- 静默安装示例：`MicrosoftEdgeWebView2RuntimeInstallerX64.exe /silent /install`
- 安装后重新双击 `desktop.cmd`。

桌面壳的检测方式（任一条命中即视为已安装）：

1. 注册表 `HKLM\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients` /
   `HKLM\SOFTWARE\Microsoft\EdgeUpdate\Clients` /
   `HKCU\Software\Microsoft\EdgeUpdate\Clients` 下存在名字含
   `Microsoft Edge WebView2 Runtime`（或 Client GUID
   `{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}`）且 `pv` 版本非空；
2. 文件系统存在 `msedgewebview2.exe`
   （`%ProgramFiles(x86)%\Microsoft\EdgeWebView\Application\...`）。

**没有 WebView2 也不会卡死**：程序会打印中文提示（含下载地址），
并自动调用 `webbrowser.open(url)` 用系统默认浏览器打开同一页面；
下次可以直接用 `desktop.cmd --browser`。如果窗口创建阶段才抛错（检测通过但运行时异常），
同样会自动降级到浏览器，不会让你没得用。

---

## 4. `--smoke` 自检说明

`desktop.cmd --smoke`（或 `python -m dsagent.desktop --smoke`）不创建窗口、
不启动后端，只检查并打印，退出码 `0=通过 / 1=有问题`：

- Python 版本、`dsagent.desktop` 模块；
- `pywebview` 是否可导入、版本；
- `uvicorn` / `starlette` 后端依赖；
- WebView2 Runtime 检测结果（缺失只是 `[WARN]`，因为会自动降级浏览器）；
- `pythonnet` / `clr_loader`（WebView2 后端依赖）；
- **后端探测逻辑**：目标地址上是否已有 dsagent 服务 / 端口是否被别的程序占用 /
  未运行时会自动拉起；
- 探测准确性：随机空闲端口不会被误判成 dsagent；
- WebSocket 通道依赖（`websockets`/`wsproto`，缺失只 `[WARN]`）；
- 双击入口 `desktop.cmd` 是否存在。

示例输出：

```text
  [OK] Python 版本：3.12.13（...\.venv\Scripts\python.exe）
  [OK] pywebview：6.2.1
  [OK] WebView2 Runtime：WebView2 Runtime 158.0.4370.45
  [OK] 后端探测：http://127.0.0.1:8765/ 已有 dsagent 服务（model=...），启动时直接复用
结果: PASS=10  FAIL=0
```

排障时先跑 `--smoke`，再按 `[FAIL]` 项处理。

---

## 5. PyInstaller 打包指引（可选）

目标：做一个 `dsagent-desktop.exe`，双击即用，机器上不需要装 Python
（但仍需要 WebView2 Runtime，见 3.2；后端由 exe 自己以 `--backend-only`
子命令拉起，`desktop.py` 里已按 `sys.frozen` 自动切换）。

### 5.1 推荐命令（onedir，不要 onefile）

先准备一个打包入口文件 `desktop_exe.py`（放项目根，临时文件即可，也可长期保留）：

```python
from dsagent.desktop import main

raise SystemExit(main())
```

然后：

```bat
.venv\Scripts\python.exe -m pip install pyinstaller

.venv\Scripts\pyinstaller.exe --noconfirm --clean --onedir --console ^
  --name dsagent-desktop ^
  --collect-all webview ^
  --collect-submodules dsagent ^
  --collect-submodules uvicorn ^
  --hidden-import clr ^
  --hidden-import pythonnet ^
  --hidden-import clr_loader ^
  --hidden-import proxy_tools ^
  desktop_exe.py
```

产物：`dist\dsagent-desktop\dsagent-desktop.exe`。

打包后先自检，再双击或给别人：

```bat
dist\dsagent-desktop\dsagent-desktop.exe --smoke
dist\dsagent-desktop\dsagent-desktop.exe
```

### 5.2 打包坑（按踩坑概率排序）

1. **一定要 `--onedir`，不要 `--onefile`**：onefile 每次启动解压自身；
   而桌面壳拉起后端时会再执行一次 exe（`--backend-only`），等于每次启动解压两次，
   慢一倍还容易触发杀软。
2. **`--collect-all webview` 不能省**：pywebview 的 Windows 后端需要
   `webview/lib` 里的 `.NET`/WebView2 互操作 DLL（`Microsoft.Web.WebView2.Core.dll`、
   `WebBrowserInterop.*.dll` 等）。漏了会报找不到 DLL / 窗口创建失败。
   若仍缺，手动补：`--add-data "<venv>\Lib\site-packages\webview\lib;webview\lib"`。
3. **`clr`（pythonnet）是动态导入的**：必须 `--hidden-import clr --hidden-import pythonnet
   --hidden-import clr_loader`，否则打包后 ImportError。
4. **uvicorn 有大量动态导入的协议模块**（`uvicorn.protocols.*`、
   `uvicorn.lifespan.*`、`uvicorn.loops.*`）：加 `--collect-submodules uvicorn`，
   否则后端子进程一启动就报 `ModuleNotFoundError`。
5. **dsagent 自身也是动态导入**（`python -m dsagent.webapp` 等价路径被
   `--backend-only` 复用）：加 `--collect-submodules dsagent`；
   技能目录/模板等资源如需要，再补 `--add-data "skills;skills"` 之类。
6. **先 `--console` 再考虑 `--windowed`**：`--console` 能看到后端启动日志和中文报错；
   稳定后可改 `--windowed`（此时程序没有控制台，降级浏览器的提示看不到，
   排障建议保留 console 版本）。
7. **WebView2 Runtime 不打包**：它是系统级运行时，目标机 Win10/11 一般自带，
   Server 版需先装（见 3.2）。打包机有、目标机没有时，exe 会自动降级浏览器。
8. **写权限**：程序会往项目目录的 `output\desktop-backend.log` 写日志。
   不要装到 `C:\Program Files` 这类只读目录；放用户目录（如 `D:\dsagent\`）最省事。
9. **杀软误报**：PyInstaller 产物常见误报，必要时加白名单或签名。
10. 打包后**必须在干净目录（或干净机器）双击验证**：`--smoke` 全 OK、
    窗口能打开、`output/desktop-backend.log` 有后端启动记录、关窗口后端口释放。

---

## 6. 故障排查

先跑自检：

```bat
desktop.cmd --smoke
.venv\Scripts\python.exe -m dsagent.desktop --dry-run
```

| 现象 | 原因 / 处理 |
| --- | --- |
| 双击后窗口一闪而过 / 中文乱码 | 用命令行运行看完整报错；`desktop.cmd` 已 `chcp 65001`，若系统代码页异常，先 `chcp 936` 再试 |
| `[x] 端口 ... 已被其他程序占用（能连通，但不是 dsagent 服务）` | 换端口：`desktop.cmd --port 8766`，或设置 `DSAGENT_DESKTOP_PORT=8766`；不要手动杀别人的进程 |
| `未检测到 Microsoft Edge WebView2 Runtime` | 按 3.2 安装 Evergreen Runtime 后重开；临时可用 `desktop.cmd --browser` |
| `桌面窗口启动失败：...` | 多看 `--smoke` 的 WebView2/pythonnet 项；程序已自动降级浏览器，不影响使用；如果反复失败，用 `--browser` 并反馈 `[!]` 后面的异常信息 |
| 窗口白屏 / 页面一直转圈 | ① 后端没起来：看 `output/desktop-backend.log`；② 模型未配置时后端会拒绝启动，先跑 `start-cli.cmd model`；③ 检查是否被安全软件拦截本地端口 |
| `[x] 等后端就绪超时（15 秒）` | 看日志尾部：多为模型未配置 / 依赖缺失 / 杀软拦截；也可先手动 `run-web.cmd` 起来再用 `--no-backend` |
| 后端启动后立刻退出 | `output/desktop-backend.log` 有 Python traceback 或中文提示；常见是 `.env` 模型配置缺失，先 `start-cli.cmd model` |
| 关窗口后端口还占着 | 正常应被一起结束。检查是否还有旧进程：`netstat -ano \| findstr 8765`，用任务管理器结束上一次残留的 python（注意不要结束用户自己的 `run-web.cmd` 服务） |
| 想继续用网页版 / 不想弹窗口 | `desktop.cmd --browser`，或直接用原来的 `run-web.cmd`；两者后端可以共用同一个端口（桌面壳检测到已有服务会复用，不会重复启动） |
| 设置了 `DSAGENT_WEB_TOKEN` 后窗口显示口令页 | 正常，输入管理员给的口令即可（cookie 会记住） |
| 提示 `--url ... 连不上，而且它不是本机地址` | `--url` 指向的远端地址不可达；确认服务已启动，或改用 `--host/--port` 启动本地后端 |
| `--no-backend` 下报"没有检测到 dsagent 后端" | 先 `run-web.cmd`，或去掉 `--no-backend` |

---

## 7. 设计要点（维护者）

- **零 Web 功能改动**：桌面壳不复制页面、不改 `webapp.py`/`webui.py`；
  窗口 URL 就是同一个控制台，功能随 Web 版自动同步。
- **启动顺序**：探测（1.5s 超时）→ 复用或起后端 → 轮询就绪（≤15s）→ 建窗口。
- **只关自己的**：`BackendHandle.owned` 区分"复用"和"本次启动"；
  复用句柄 `stop_backend()` 直接返回 `False`，不会向用户已有进程发信号。
- **日志**：后端 stdout/stderr 追加到 `output/desktop-backend.log`
  （子进程 `PYTHONUNBUFFERED=1`，异常退出也能拿到最后几行）。
- **二级保险**：Windows Job Object（`KILL_ON_JOB_CLOSE`）+
  `atexit` 清理 + `try/finally`，三层兜底避免孤儿后端。
- **懒加载**：`import dsagent.desktop` 不会加载 pywebview/远端依赖，测试与
  `--smoke` 都轻量；只有真正建窗口时才 `import webview`。
- **打包兼容**：`sys.frozen` 时后端用 `[exe, --backend-only, --host, --port]`
  自拉起，源码运行时用 `[python, -m, dsagent.webapp]`。
