---
name: intranet-deploy
description: 内网/离线环境检查清单：装环境、跑离线包、排查"装不上/跑不起来"
when: 用户要在无外网机器部署、离线安装依赖、或排查内网环境问题时
---

# 内网离线部署技能

## 先确认三件事（问用户或查环境）
1. 有没有**管理员权限**？（决定用标准安装还是绿色模式）
2. 目标机是 **Windows 几 / x64？**（Python 3.12 要求 Win8.1+）
3. 外网能通吗？不能的话，所有依赖必须来自离线包。

## 部署顺序（不要跳步）

1. **校验包完整性**：`Get-FileHash` 对照 SHA256SUMS.txt；exe/msi 查数字签名
   （期望签名者：Python Software Foundation / Eclipse Foundation / Microsoft）
2. **确认 Python/JDK 是否已有**：`python -V`、`java -version`（别覆盖生产环境的老版本）
3. **安装**：
   - 有管理员：标准安装，写系统 PATH
   - 无管理员：绿色模式（解压即用 + 启动脚本设环境变量）
4. **离线装依赖**：`pip install --no-index --find-links <wheels目录> -r requirements.txt`
5. **自检**：跑一次关键 import + 版本检查，**不要相信"装完了"就完事**

## 常见坑（排查时按顺序看）
| 现象 | 原因 | 处理 |
|---|---|---|
| `pip` 找不到包 | wheel 没打进来 / 平台不匹配 (cp312/win_amd64) | 查 wheel 文件名标签 |
| 中文乱码 | Windows 代码页不一致 | 统一 UTF-8（`chcp 65001`、`PYTHONUTF8=1`） |
| `python` 不是预期版本 | PATH 被其他版本占据 | 用绝对路径或显式 venv |
| 杀软拦截 | 未签名脚本/二进制 | 走白名单流程，脚本可审计 |
| 路径带空格/中文 | 脚本未加引号 | 所有路径加引号，优先放短路径 |

## 红线
- 不要在外网机器和內网机器之间直接拷 `site-packages` 目录（要用 wheel 重装）
- 不要在没校验哈希的情况下运行安装包
- 不要为了省事关闭杀软/安全策略
