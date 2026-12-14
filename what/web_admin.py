"""Web 控制台的扩展能力：文件树/预览、模板、结果归档、记忆条目、资料检索、
分享页、定时任务、后台队列。

独立成模块，避免 webapp.py 继续膨胀；全部同步 IO，由 webapp 的线程/协程调用。
"""

from __future__ import annotations

import base64
import difflib
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

TEXT_EXT = {
    ".md", ".txt", ".py", ".json", ".jsonl", ".csv", ".tsv", ".log", ".xml", ".html",
    ".css", ".js", ".yaml", ".yml", ".ini", ".cfg", ".toml", ".sh", ".bat", ".cmd",
}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
DOC_EXT = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".sessions", "node_modules", ".mypy_cache"}


def _safe_name(name: str, default: str = "item") -> str:
    clean = "".join(ch for ch in str(name) if ch.isalnum() or ch in "._- ")
    clean = clean.strip().replace(" ", "-")
    return clean[:80] or default


class WebExtras:
    def __init__(self, workspace: Path, memory_path: Path, memory_archive: Path,
                 limit: int = 3000) -> None:
        self.workspace = Path(workspace)
        self.output = self.workspace / "output"
        self.memory_path = Path(memory_path)
        self.memory_archive = Path(memory_archive)
        self.memory_limit = limit
        self.templates_file = self.output / "templates.json"
        self.results_dir = self.output / "results"
        self.shares_dir = self.output / "shares"
        self.schedule_file = self.output / "scheduled.json"
        self.schedule_log_dir = self.output / "scheduled"
        self.lock = threading.Lock()
        self._cache: dict[tuple, tuple[float, object]] = {}

    def _iter_workspace_files(self):
        """遍历工作区但剪掉缓存/依赖目录，避免 rglob 走进 .venv 把 CPU 吃满。"""
        import os

        for root, dirs, files in os.walk(self.workspace):
            dirs[:] = [d for d in dirs
                       if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                if name.startswith("."):
                    continue
                yield Path(root) / name

    def _find_by_suffix(self, name: str) -> Path | None:
        """路径被截断（如中文名带空格）时，按文件名后缀在工作区里找唯一匹配。"""
        name = (name or "").strip()
        if not name:
            return None
        matches = []
        for path in self._iter_workspace_files():
            try:
                if path.name.endswith(name):
                    matches.append(path)
                    if len(matches) > 3:
                        break
            except OSError:
                continue
        return matches[0] if len(matches) == 1 else None

    def _cached(self, key: tuple, ttl: float, producer):
        """极简 TTL 缓存：重扫（文件树/资料检索/预览）几秒内复用。"""
        now = time.time()
        hit = self._cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        value = producer()
        if len(self._cache) > 200:
            self._cache.clear()
        self._cache[key] = (now, value)
        return value

    # ---------------------------------------------------------- 文件树/预览
    def list_files(self, query: str = "", limit: int = 40) -> list[str]:
        return self._cached(("files", query, limit), 5.0,
                            lambda: self._list_files(query, limit))

    def _list_files(self, query: str = "", limit: int = 40) -> list[str]:
        q = (query or "").strip().lower().replace("\\", "/")
        results: list[str] = []
        count = 0
        for path in self._iter_workspace_files():
            count += 1
            if count > 4000:
                break
            rel = path.relative_to(self.workspace).as_posix()
            if q and q not in rel.lower():
                continue
            results.append(rel)
            if len(results) >= limit:
                break
        return results

    def preview_file(self, rel_path: str, max_chars: int = 40000) -> dict[str, Any]:
        return self._cached(("preview", rel_path, max_chars), 5.0,
                            lambda: self._preview_file(rel_path, max_chars))

    def _preview_file(self, rel_path: str, max_chars: int = 40000) -> dict[str, Any]:
        rel = (rel_path or "").strip().replace("\\", "/")
        target = (self.workspace / rel).resolve()
        try:
            target.relative_to(self.workspace.resolve())
        except ValueError:
            return {"ok": False, "error": "路径越界"}
        if not target.is_file():
            fallback = self._find_by_suffix(target.name)
            if fallback is not None:
                target = fallback
            else:
                return {"ok": False, "error": "文件不存在"}
        suffix = target.suffix.lower()
        size = target.stat().st_size
        if suffix in TEXT_EXT:
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
            clipped = len(text) > max_chars
            return {"ok": True, "kind": "text", "path": rel, "size": size,
                    "text": text[:max_chars], "clipped": clipped}
        if suffix in IMAGE_EXT:
            try:
                data = base64.b64encode(target.read_bytes()).decode("ascii")
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "kind": "image", "path": rel, "size": size,
                    "data_url": f"data:image/{suffix.lstrip('.')};base64,{data}"}
        if suffix == ".pdf":
            try:
                from .pdf import extract_pdf

                out = extract_pdf(str(target), max_pages=3, smart=False)
                return {"ok": True, "kind": "pdf", "path": rel, "size": size,
                        "text": out[:20000], "clipped": len(out) > 20000}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"PDF 解析失败：{exc}"}
        if suffix == ".docx":
            try:
                from docx import Document

                doc = Document(str(target))
                paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()][:60]
                text = "\n".join(paras) + f"\n\n表格数：{len(doc.tables)}"
                return {"ok": True, "kind": "office", "path": rel, "size": size, "text": text}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"Word 预览失败：{exc}"}
        if suffix == ".xlsx":
            try:
                from openpyxl import load_workbook

                wb = load_workbook(str(target), read_only=True, data_only=True)
                ws = wb.active
                rows = []
                for index, row in enumerate(ws.iter_rows(values_only=True)):
                    if index >= 30:
                        break
                    rows.append("\t".join("" if cell is None else str(cell) for cell in row))
                return {"ok": True, "kind": "office", "path": rel, "size": size,
                        "text": "工作表：" + str(ws.title) + "\n" + "\n".join(rows)}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"Excel 预览失败：{exc}"}
        if suffix == ".pptx":
            try:
                from pptx import Presentation

                prs = Presentation(str(target))
                chunks = []
                for index, slide in enumerate(prs.slides):
                    if index >= 10:
                        break
                    texts = [shape.text.strip() for shape in slide.shapes
                             if hasattr(shape, "text") and shape.text.strip()]
                    if texts:
                        chunks.append(f"第 {index + 1} 页：\n" + "\n".join(texts))
                return {"ok": True, "kind": "office", "path": rel, "size": size,
                        "text": "幻灯片 " + str(len(prs.slides)) + " 页\n\n" + "\n\n".join(chunks)}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"PPT 预览失败：{exc}"}
        if suffix in DOC_EXT:
            return {"ok": True, "kind": "office", "path": rel, "size": size,
                    "text": "这是旧版 Office 文档，可让 AI 读取（read_office）。"}
        return {"ok": True, "kind": "binary", "path": rel, "size": size,
                "text": f"二进制文件（{suffix or '无后缀'}，{size} 字节），请让 AI 处理。"}

    # ---------------------------------------------------------- 模板
    def _load_json(self, path: Path, default: Any) -> Any:
        if not path.is_file():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return default

    def _save_json(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    def list_templates(self) -> list[dict[str, Any]]:
        data = self._load_json(self.templates_file, [])
        return data if isinstance(data, list) else []

    def save_template(self, name: str, prompt: str) -> list[dict[str, Any]]:
        items = self.list_templates()
        name = (name or "").strip()[:60]
        prompt = (prompt or "").strip()
        if not name or not prompt:
            raise ValueError("模板名和内容不能为空")
        for item in items:
            if item.get("name") == name:
                item["prompt"] = prompt
                break
        else:
            items.append({"name": name, "prompt": prompt})
        self._save_json(self.templates_file, items)
        return items

    def delete_template(self, name: str) -> list[dict[str, Any]]:
        items = [item for item in self.list_templates() if item.get("name") != name]
        self._save_json(self.templates_file, items)
        return items

    # ---------------------------------------------------------- 结果归档
    def save_result(self, name: str, content: str, session_id: str = "") -> dict[str, Any]:
        self.results_dir.mkdir(parents=True, exist_ok=True)
        safe = _safe_name(name or "任务结果")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        filename = f"{stamp}-{safe}.md"
        body = f"# {name}\n\n- 会话：{session_id or '-'}\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n\n{content}\n"
        (self.results_dir / filename).write_text(body, encoding="utf-8")
        return {"name": name, "file": filename}

    def list_results(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.results_dir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in sorted(self.results_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            title = text.splitlines()[0].lstrip("# ").strip() if text else path.stem
            items.append({
                "file": path.name, "name": title,
                "created": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime)),
                "chars": len(text),
            })
        return items

    def diff_results(self, a: str, b: str) -> str:
        def read(name: str) -> list[str]:
            safe = _safe_name(name, "x")
            path = self.results_dir / Path(name).name
            if path.suffix != ".md" or not path.is_file():
                path = self.results_dir / (safe + ".md")
            if not path.is_file():
                return [f"（找不到 {name}）"]
            return path.read_text(encoding="utf-8", errors="replace").splitlines()

        diff = difflib.unified_diff(read(a), read(b), fromfile=a, tofile=b, lineterm="")
        return "\n".join(diff)[:40000] or "（两份结果没有差异）"

    # ---------------------------------------------------------- 记忆条目
    def memory_entries(self) -> list[str]:
        if not self.memory_path.is_file():
            return []
        lines = self.memory_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return [line.strip() for line in lines if line.strip().startswith("- ")]

    def save_memory_entries(self, entries: list[str]) -> dict[str, Any]:
        header = "# AGENTS.md · dsagent 长期记忆\n\n> 由 Web 控制台维护；自动读取。\n\n"
        cleaned = [e if e.startswith("- ") else "- " + e for e in entries if str(e).strip()]
        body = header + "\n".join(cleaned) + ("\n" if cleaned else "")
        self.memory_path.parent.mkdir(parents=True, exist_ok=True)
        self.memory_path.write_text(body, encoding="utf-8")
        return {"entries": len(cleaned), "chars": len(body), "limit": self.memory_limit}

    # ---------------------------------------------------------- 资料检索
    def search_docs(self, keyword: str, limit: int = 30) -> list[dict[str, Any]]:
        return self._cached(("docs", keyword, limit), 5.0,
                            lambda: self._search_docs(keyword, limit))

    def _search_docs(self, keyword: str, limit: int = 30) -> list[dict[str, Any]]:
        kw = (keyword or "").strip()
        if not kw:
            return []
        needle = kw.lower()
        hits: list[dict[str, Any]] = []
        scanned = 0
        for path in self._iter_workspace_files():
            if path.suffix.lower() not in TEXT_EXT:
                continue
            try:
                if path.stat().st_size > 2 * 1024 * 1024:
                    continue
            except OSError:
                continue
            scanned += 1
            if scanned > 600:
                break
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for no, line in enumerate(lines, start=1):
                if needle in line.lower():
                    hits.append({
                        "file": path.relative_to(self.workspace).as_posix(),
                        "line": no, "snippet": line.strip()[:180],
                    })
                    if len(hits) >= limit:
                        return hits
        return hits

    # ---------------------------------------------------------- 分享
    def save_share(self, html: str) -> str:
        self.shares_dir.mkdir(parents=True, exist_ok=True)
        name = f"share-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.html"
        (self.shares_dir / name).write_text(html, encoding="utf-8")
        return name

    def read_share(self, name: str) -> str | None:
        safe = Path(name).name
        if not re.fullmatch(r"share-[\w.-]+\.html", safe):
            return None
        path = (self.shares_dir / safe).resolve()
        try:
            path.relative_to(self.shares_dir.resolve())
        except ValueError:
            return None
        return path.read_text(encoding="utf-8") if path.is_file() else None


class Scheduler:
    """极简 Web 定时任务：到点用 Agent 跑 prompt，结果落盘。"""

    def __init__(self, file: Path, log_dir: Path, runner: Callable[[str, str], str],
                 cfg_getter: Callable[[], Any]) -> None:
        self.file = file
        self.log_dir = log_dir
        self.runner = runner
        self.cfg_getter = cfg_getter
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.jobs: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not self.file.is_file():
            return []
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return data if isinstance(data, list) else []

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.jobs, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.file)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(job) for job in self.jobs]

    def add(self, prompt: str, every_minutes: int) -> dict[str, Any]:
        prompt = (prompt or "").strip()
        every_minutes = max(1, min(int(every_minutes or 60), 24 * 60))
        if not prompt:
            raise ValueError("任务内容不能为空")
        job = {
            "id": uuid.uuid4().hex[:8], "prompt": prompt, "every_minutes": every_minutes,
            "next_run": time.time() + every_minutes * 60, "last_run": 0, "last_ok": None,
            "last_result": "", "enabled": True,
        }
        with self._lock:
            self.jobs.append(job)
            self._save()
        return job

    def delete(self, job_id: str) -> bool:
        with self._lock:
            before = len(self.jobs)
            self.jobs = [j for j in self.jobs if j.get("id") != job_id]
            if len(self.jobs) == before:
                return False
            self._save()
            return True

    def toggle(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            for job in self.jobs:
                if job.get("id") == job_id:
                    job["enabled"] = not job.get("enabled", True)
                    job["next_run"] = time.time() + int(job.get("every_minutes", 60)) * 60
                    self._save()
                    return dict(job)
        return None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(10):
            now = time.time()
            for job in self.list():
                if not job.get("enabled", True) or job.get("next_run", 0) > now:
                    continue
                self._run_job(job)

    def _run_job(self, job: dict[str, Any]) -> None:
        job_id = job.get("id", "")
        try:
            answer = self.runner(job.get("prompt", ""), job_id)
        except Exception as exc:  # noqa: BLE001
            answer = f"执行失败：{type(exc).__name__}: {exc}"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            (self.log_dir / f"{stamp}-{job_id}.md").write_text(
                f"# 定时任务 {job_id}\n\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n\n{answer}\n",
                encoding="utf-8")
        except OSError:
            pass
        with self._lock:
            for item in self.jobs:
                if item.get("id") == job_id:
                    item["last_run"] = time.time()
                    item["last_ok"] = not str(answer).startswith("执行失败")
                    item["last_result"] = str(answer)[:1000]
                    item["next_run"] = time.time() + int(item.get("every_minutes", 60)) * 60
                    break
            self._save()


class TaskQueue:
    """后台任务队列：串行执行（用 webapp 的锁保证和对话不冲突）。"""

    def __init__(self, runner: Callable[[str], str]) -> None:
        self.runner = runner
        self.items: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def add(self, task: str) -> dict[str, Any]:
        item = {"id": uuid.uuid4().hex[:8], "task": (task or "").strip(),
                "status": "pending", "result": "", "error": "", "created": time.strftime("%H:%M:%S")}
        if not item["task"]:
            raise ValueError("任务内容不能为空")
        with self._lock:
            self.items.append(item)
        self._wake.set()
        return item

    def clear(self, only_done: bool = True) -> int:
        with self._lock:
            before = len(self.items)
            if only_done:
                self.items = [i for i in self.items if i["status"] not in ("done", "error")]
            else:
                self.items = [i for i in self.items if i["status"] == "running"]
            return before - len(self.items)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self.items]

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(2.0)
            self._wake.clear()
            item = None
            with self._lock:
                for candidate in self.items:
                    if candidate["status"] == "pending":
                        candidate["status"] = "running"
                        item = dict(candidate)
                        break
            if not item:
                continue
            try:
                answer = self.runner(item["task"])
                status, result, error = "done", str(answer)[:2000], ""
            except Exception as exc:  # noqa: BLE001
                status, result, error = "error", "", f"{type(exc).__name__}: {exc}"
            with self._lock:
                for candidate in self.items:
                    if candidate["id"] == item["id"]:
                        candidate.update(status=status, result=result, error=error)
                        break
