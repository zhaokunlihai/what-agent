"""部署自检：不依赖模型也能跑，验证内网环境装得对不对。

用法：python -m what.selfcheck      （或运行 start-cli.cmd check）

检查项：
  1. Python 版本（3.12）
  2. 关键依赖能否导入
  3. 离线 wheelhouse 是否齐全
  4. 配置能否加载 + 内网模式地址校验
  5. 技能能否发现
  6. 工作目录是否可写
  7. 模型服务是否可达（没启动模型时只 WARN，不算失败）
"""

from __future__ import annotations

import importlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHEELS_DIR = ROOT.parent / "offline_pkg" / "wheels"

REQUIRED = "REQUIRED"
OPTIONAL = "OPTIONAL"

results: list[tuple[str, str, str, str]] = []  # (状态, 级别, 名称, 详情)


def add(ok: bool, name: str, detail: str = "", level: str = REQUIRED) -> None:
    mark = "通过" if ok else ("失败" if level == REQUIRED else "警告")
    results.append((mark, level, name, detail))
    icon = {"通过": "✅", "失败": "❌", "警告": "⚠️"}[mark]
    print(f"  {icon} {name}" + (f" —— {detail}" if detail else ""))


def check_python() -> None:
    version = ".".join(str(x) for x in sys.version_info[:3])
    add(sys.version_info >= (3, 12), "Python 版本", f"{version}（需要 >= 3.12）")


def check_imports() -> None:
    modules = [
        ("openai", "模型客户端"),
        ("rich", "终端渲染"),
        ("mcp", "MCP 协议"),
        ("starlette", "网页服务框架"),
        ("uvicorn", "网页服务器"),
        ("PIL", "图片处理"),
        ("fitz", "PDF 解析（PyMuPDF）"),
    ]
    for module, label in modules:
        try:
            imported = importlib.import_module(module)
            version = getattr(imported, "__version__", "") or getattr(imported, "version", "")
            add(True, f"依赖 import: {module}", f"{label} {version}".strip())
        except Exception as e:
            add(False, f"依赖 import: {module}", f"{type(e).__name__}: {e}")


def check_wheelhouse() -> None:
    if not WHEELS_DIR.is_dir():
        add(False, "离线 wheelhouse", f"没找到 {WHEELS_DIR}（首次安装需要它）", OPTIONAL)
        return
    total = 0
    for sub in ("base", "agent"):
        directory = WHEELS_DIR / sub
        count = len(list(directory.glob("*.whl"))) if directory.is_dir() else 0
        total += count
        add(count > 0, f"wheelhouse/{sub}", f"{count} 个 wheel", OPTIONAL)
    add(total >= 30, "wheelhouse 总量", f"{total} 个 wheel（预期 >= 42）")


def check_config():
    from .config import load_config

    try:
        cfg = load_config()
    except SystemExit as e:
        add(False, "配置加载", str(e)[:200])
        return None
    except Exception as e:
        add(False, "配置加载", f"{type(e).__name__}: {e}")
        return None
    mode = "内网离线模式" if cfg.offline else "普通模式"
    add(True, "配置加载", f"{cfg.model} @ {cfg.base_url}（{mode}）")
    return cfg


def check_skills() -> None:
    from .skills import BUILTIN_SKILLS_DIR, discover_skills

    try:
        skills = discover_skills(BUILTIN_SKILLS_DIR, ROOT / "skills")
        add(len(skills) > 0, "技能发现", f"{len(skills)} 个：{', '.join(sorted(skills)) or '无'}")
    except Exception as e:
        add(False, "技能发现", f"{type(e).__name__}: {e}")


def check_workspace(cfg) -> None:
    if cfg is None:
        add(False, "工作目录可写", "配置没加载成功，跳过", OPTIONAL)
        return
    target = cfg.workspace / ".selfcheck.tmp"
    try:
        target.write_text("ok", encoding="utf-8")
        content = target.read_text(encoding="utf-8")
        target.unlink()
        add(content == "ok", "工作目录可写", str(cfg.workspace))
    except Exception as e:
        add(False, "工作目录可写", f"{type(e).__name__}: {e}")


def check_model(cfg) -> None:
    if cfg is None:
        add(False, "模型服务可达", "配置没加载成功，跳过", OPTIONAL)
        return
    url = cfg.base_url.rstrip("/") + "/models"
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {cfg.api_key}"}, method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read(4000).decode("utf-8", "replace")
        try:
            data = json.loads(body)
            models = [m.get("id") for m in data.get("data", [])]
            detail = f"HTTP {response.status}，可用模型：{', '.join(str(m) for m in models[:6])}"
            if models and cfg.model not in models:
                detail += f"（注意：当前配置的 model={cfg.model} 不在列表里）"
        except Exception:
            detail = f"HTTP {response.status}，返回非标准 JSON"
        add(True, "模型服务可达", detail)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            add(True, "模型服务可达", f"HTTP {e.code}（服务在，但 key/权限不对，请检查 .env）", OPTIONAL)
        else:
            add(False, "模型服务可达", f"HTTP {e.code}：{e.reason}", OPTIONAL)
    except Exception as e:
        add(False, "模型服务可达", f"连不上：{type(e).__name__}: {e}（模型服务没起？先启动 vLLM/Ollama）", OPTIONAL)


def main() -> int:
    print("=" * 66)
    print("dsagent 部署自检")
    print(f"项目目录：{ROOT}")
    print(f"Python  ：{sys.executable}")
    print("=" * 66)

    print("\n[1/7] Python 版本")
    check_python()
    print("\n[2/7] 关键依赖")
    check_imports()
    print("\n[3/7] 离线 wheelhouse")
    check_wheelhouse()
    print("\n[4/7] 配置")
    cfg = check_config()
    print("\n[5/7] 技能")
    check_skills()
    print("\n[6/7] 工作目录")
    check_workspace(cfg)
    print("\n[7/7] 模型服务")
    check_model(cfg)

    required_fail = [r for r in results if r[1] == REQUIRED and r[0] == "失败"]
    optional_fail = [r for r in results if r[1] == OPTIONAL and r[0] == "失败"]
    passed = len([r for r in results if r[0] == "通过"])

    print("\n" + "=" * 66)
    print(f"结果：通过 {passed} 项，必检失败 {len(required_fail)} 项，可选项失败 {len(optional_fail)} 项")
    if required_fail:
        print("\n必须解决的问题：")
        for mark, level, name, detail in required_fail:
            print(f"  ❌ {name}：{detail}")
        print("\n结论：环境还没装好，按上面提示处理后重新运行 start-cli.cmd check")
        return 1
    if optional_fail:
        print("\n可选项目前不可用（不影响安装，但影响使用）：")
        for mark, level, name, detail in optional_fail:
            print(f"  ⚠️ {name}：{detail}")
    print("\n结论：环境就绪 ✅ 可以运行 start-cli.cmd 或 run-web.cmd")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
