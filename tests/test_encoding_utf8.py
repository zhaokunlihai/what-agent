"""v67.8 编码统一 UTF-8 测试（用户明确要求：以后所有编码都用 UTF-8）。

锁定：
1) 项目文本文件（源码/配置/脚本/文档/测试）必须能被 UTF-8 解码，且没有 GBK-only 文件；
2) Windows 批处理（.cmd）用 UTF-8 存盘，并在开头 `chcp 65001`；
3) Python 入口脚本带 stdout/stderr UTF-8 reconfigure；
4) AGENTS.md 记录了编码约定；
5) 交付更新包里的文本文件也都能按 UTF-8 解码（若包存在）。

用法：python tests/test_encoding_utf8.py
"""

from __future__ import annotations

import pathlib
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0

TEXT_EXTS = {".py", ".md", ".txt", ".json", ".jsonl", ".cmd", ".bat", ".ps1", ".ini",
             ".cfg", ".yaml", ".yml", ".toml", ".csv", ".example"}
SKIP_DIRS = {".venv", "venv", "output", ".sessions", "work", "__pycache__", ".git",
             "stage", "dist", "build", "node_modules", "demo", "examples", "测试",
             ".dsagent_images"}
ENTRY_SCRIPTS = ["start.py", "verify_update.py", "sync_github.py", "install_offline.py",
                 "check_ocr.py", "tests/run_all.py"]


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def project_text_files() -> list[pathlib.Path]:
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.parts[len(ROOT.parts):]
        if any(part in SKIP_DIRS for part in relative):
            continue
        if path.suffix.lower() in TEXT_EXTS or path.name in (".env.example", ".gitignore"):
            files.append(path)
    return files


def main() -> int:
    print("=" * 60)
    print("编码统一 UTF-8 检查")
    print("=" * 60)

    print("\n== 1. 项目文本文件都能按 UTF-8 解码 ==")
    files = project_text_files()
    bad = []
    bom = []
    for path in files:
        raw = path.read_bytes()
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            bad.append(str(path.relative_to(ROOT)))
            continue
        if raw.startswith(b"\xef\xbb\xbf"):
            bom.append(str(path.relative_to(ROOT)))
    check(f"扫描文本文件（{len(files)} 个）无 GBK/非 UTF-8", not bad, str(bad[:5]))
    check("没有 UTF-8 BOM（避免 cmd/python 解析异常）", not bom, str(bom[:5]))

    print("\n== 2. 批处理 .cmd：UTF-8 + 开头 chcp 65001 ==")
    cmd_files = [p for p in files if p.suffix.lower() in (".cmd", ".bat")]
    for path in cmd_files:
        text = path.read_text(encoding="utf-8")
        head = "\n".join(text.splitlines()[:5]).lower()
        check(f"{path.name} 用 UTF-8 且开头 chcp 65001",
              "chcp 65001" in head, path.name)

    print("\n== 3. Python 入口脚本带 UTF-8 reconfigure ==")
    for name in ENTRY_SCRIPTS:
        path = ROOT / name
        if not path.is_file():
            check(f"{name} 存在", False)
            continue
        text = path.read_text(encoding="utf-8")
        ok = ('reconfigure(encoding="utf-8"' in text or "reconfigure(encoding='utf-8'" in text)
        check(f"{name} 有 stdout/stderr UTF-8 reconfigure", ok, "")

    print("\n== 3.5 subprocess 捕获输出必须指定 UTF-8 ==")
    import re

    missing_enc = []
    for path in files:
        if path.suffix != ".py":
            continue
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"subprocess\.(run|Popen|check_output)\s*\(", text):
            segment = text[match.start():match.start() + 800]
            if "text=True" in segment and "encoding=" not in segment:
                line = text[:match.start()].count("\n") + 1
                missing_enc.append(f"{path.name}:{line}")
    check("所有 subprocess 文本捕获都带 encoding（防 Windows GBK 乱码/崩溃）",
          not missing_enc, str(missing_enc[:6]))

    print("\n== 4. 长期记忆与关键配置 ==")
    agents = ROOT / "AGENTS.md"
    agents_text = agents.read_text(encoding="utf-8", errors="replace") if agents.is_file() else ""
    check("AGENTS.md 记录「编码统一 UTF-8」",
          "编码统一" in agents_text and "UTF-8" in agents_text)
    env_example = ROOT / ".env.example"
    check(".env.example 可按 UTF-8 读取",
          env_example.is_file() and isinstance(env_example.read_text(encoding="utf-8"), str))
    req = ROOT / "requirements.txt"
    check("requirements.txt 可按 UTF-8 读取",
          req.is_file() and isinstance(req.read_text(encoding="utf-8"), str))

    print("\n== 5. 交付包里文本文件也是 UTF-8（若已打包） ==")
    pkg = ROOT.parent / "dsagent-update-20261207-v67.zip"
    if pkg.is_file():
        bad_pkg = []
        with zipfile.ZipFile(pkg) as zf:
            for name in zf.namelist():
                if name.endswith((".whl", ".exe")):
                    continue
                raw = zf.read(name)
                try:
                    raw.decode("utf-8")
                except UnicodeDecodeError:
                    bad_pkg.append(name)
        check(f"包内 {len(zf.namelist()) if 'zf' in dir() else '?'} 个文件中的文本均为 UTF-8",
              not bad_pkg, str(bad_pkg[:5]))
    else:
        check("更新包不存在，跳过包内编码检查", True, str(pkg))

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
