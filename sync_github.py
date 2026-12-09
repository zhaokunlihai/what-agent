"""每天自动同步本地仓库到 GitHub（网络不通 git push 时走 API）。

用法：python sync_github.py
- 先在项目根目录执行 git add -A 并提交（有改动才提交）
- 然后通过 GitHub API 上传全部已跟踪文件，更新 main 分支
- 日志：output/sync-github.log
- Token：优先环境变量 GITHUB_TOKEN，其次 output/.github-sync-token
"""

from __future__ import annotations

import base64
import concurrent.futures as cf
import datetime as dt
import json
import os
import pathlib
import subprocess
import time
import sys

# 编码统一 UTF-8（Windows 控制台/管道默认 GBK 会让中文/✅ 崩）
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

ROOT = pathlib.Path(__file__).resolve().parent
OWNER = os.getenv("GITHUB_SYNC_OWNER", "zhaokunlihai")
REPO = os.getenv("GITHUB_SYNC_REPO", "what-agent")
API = "https://api.github.com"
LOG = ROOT / "output" / "sync-github.log"
LOCK = ROOT / "output" / ".sync-github.lock"


def log(message: str) -> None:
    line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
    print(line)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def token() -> str:
    value = (os.getenv("GITHUB_TOKEN") or "").strip()
    if value:
        return value
    path = ROOT / "output" / ".github-sync-token"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def acquire_lock() -> bool:
    try:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        if LOCK.exists():
            age = time.time() - LOCK.stat().st_mtime
            if age < 600:
                return False
        LOCK.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except OSError:
        return True


def release_lock() -> None:
    try:
        LOCK.unlink(missing_ok=True)
    except OSError:
        pass


def run(*args: str) -> int:
    return subprocess.run(args, cwd=ROOT, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode


def git_commit() -> str:
    run("git", "add", "-A")
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8")
    if not (status.stdout or "").strip():
        return "无本地改动"
    run("git", "-c", "user.name=what", "-c", "user.email=2297131663@qq.com",
        "commit", "-m", f"chore: auto sync {dt.date.today().isoformat()}")
    return "已提交本地改动"


def sync(token_value: str) -> str:
    import httpx

    headers = {"Authorization": f"token {token_value}", "User-Agent": "what-daily-sync"}
    base = f"{API}/repos/{OWNER}/{REPO}"

    def req(client, method: str, url: str, **kwargs):
        last = None
        for _ in range(6):
            try:
                resp = client.request(method, url, **kwargs)
                if resp.status_code in (400, 403, 429):
                    # 并发上传时 GitHub 偶尔返回 400/403（二级限流/校验），退避后重试
                    log(f"GitHub {resp.status_code}：{url.split('/')[-1]}，30 秒后重试")
                    time.sleep(30)
                    last = resp
                    continue
                if resp.status_code < 500:
                    return resp
                last = resp
            except httpx.HTTPError as exc:
                last = exc
            time.sleep(2)
        if isinstance(last, Exception):
            raise last
        return last

    files = [f for f in subprocess.check_output(
        ["git", "ls-files"], cwd=ROOT, text=True, encoding="utf-8").splitlines()
        if (ROOT / f).is_file()]
    with httpx.Client(headers=headers, timeout=180) as client:
        head = req(client, "GET", f"{base}/git/ref/heads/main")
        head.raise_for_status()
        parent = head.json()["object"]["sha"]
        # 今天已经同步过就跳过（避免 Windows 任务和 Agent 任务重复提交）
        latest = req(client, "GET", f"{base}/commits/main").json()
        latest_date = (latest.get("commit", {}).get("author", {}).get("date") or "")[:10]
        if latest_date == dt.date.today().isoformat() and os.getenv("SYNC_FORCE") != "1":
            return f"今天已同步过（远端 {latest.get('sha', '')[:10]}），跳过"

        def upload(path: str):
            data = (ROOT / path).read_bytes()
            resp = req(client, "POST", f"{base}/git/blobs",
                       json={"content": base64.b64encode(data).decode("ascii"),
                             "encoding": "base64"})
            resp.raise_for_status()
            return path.replace("\\", "/"), resp.json()["sha"]

        blobs: dict[str, str] = {}
        with cf.ThreadPoolExecutor(max_workers=3) as pool:
            for path, sha in pool.map(upload, files):
                blobs[path] = sha
        tree = [{"path": p, "mode": "100644", "type": "blob", "sha": s}
                for p, s in blobs.items()]
        tree_sha = req(client, "POST", f"{base}/git/trees", json={"tree": tree}).json()["sha"]
        commit = req(client, "POST", f"{base}/git/commits", json={
            "message": f"chore: daily sync {dt.date.today().isoformat()}",
            "tree": tree_sha, "parents": [parent]}).json()["sha"]
        req(client, "PATCH", f"{base}/git/refs/heads/main",
            json={"sha": commit, "force": True}).raise_for_status()
        return f"远端已更新 {commit[:10]}（{len(files)} 个文件）"


def main() -> int:
    if not acquire_lock():
        log("另一个同步正在进行，跳过")
        return 0
    try:
        return _main_locked()
    finally:
        release_lock()


def _main_locked() -> int:
    value = token()
    if not value:
        log("失败：没有 token（设置 GITHUB_TOKEN 或 output/.github-sync-token）")
        return 1
    try:
        log(git_commit())
        log(sync(value))
        return 0
    except Exception as exc:  # noqa: BLE001
        log(f"失败：{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
