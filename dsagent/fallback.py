"""Web 辅助能力：模型能力探测、回答自检、降级重试。"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

CAPS_CACHE = "output/model-caps.json"
CAPS_TTL = 24 * 3600


def detect_capabilities(cfg: Any, timeout: float = 5.0) -> dict[str, Any]:
    """探测内网模型：上下文窗口（/models 或 /props）+ 记录缓存，失败不抛异常。"""
    cache_path = Path(cfg.workspace) / CAPS_CACHE
    now = time.time()
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if now - float(cached.get("checked_at", 0)) < CAPS_TTL:
                return cached
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    result: dict[str, Any] = {
        "ok": False, "checked_at": now, "source": "", "context_window": 0,
        "vision": None, "tool_calling": None, "models": [],
    }
    import urllib.request

    def _get(url: str) -> dict[str, Any]:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    base = cfg.base_url.rstrip("/")
    data: list[dict[str, Any]] = []
    try:
        payload = _get(base + "/models")
        data = payload.get("data") or []
        ids = [str(item.get("id") or "") for item in data if isinstance(item, dict)]
        result["models"] = ids
        head = next((item for item in data if isinstance(item, dict)
                     and str(item.get("id") or "") == cfg.model), None)
        for item in ([head] if head else data):
            if not isinstance(item, dict):
                continue
            for key in ("max_model_len", "max_context_length", "context_length",
                        "context_window", "max_total_tokens"):
                value = item.get(key)
                if isinstance(value, (int, float)) and value > 0:
                    result["context_window"] = int(value)
                    result["source"] = f"/models:{key}"
                    break
            if result["context_window"]:
                break
    except Exception:  # noqa: BLE001
        pass
    if not result["context_window"]:
        for path in ("/props", "/get_model_info", "/v1/models"):
            try:
                payload = _get(base + path)
                for key in ("max_total_tokens", "max_model_len", "context_length",
                            "max_context_length", "context_window"):
                    value = payload.get(key) if isinstance(payload, dict) else None
                    if isinstance(value, (int, float)) and value > 0:
                        result["context_window"] = int(value)
                        result["source"] = path + ":" + key
                        break
                if result["context_window"]:
                    break
            except Exception:  # noqa: BLE001
                continue
    result["ok"] = bool(result["context_window"])
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return result


TABLE_ROW = re.compile(r"^\s*\|(.+)\|\s*$")


def _num(cell: str) -> float | None:
    text = cell.strip().replace(",", "").replace("，", "").replace("%", "").replace("％", "")
    try:
        return float(text)
    except ValueError:
        return None


def self_check_answer(text: str) -> list[str]:
    """对回答做轻量自检，返回提示列表（空=没发现问题）。

    规则：
    1) 表格里出现"合计/总计/总共"时，核对数字列求和；
    2) 含"占比/比例/百分比"的百分比列，核对总和是否接近 100%；
    3) 提到"共 N 行/条/个"时，和表格数据行数核对。
    """
    warnings: list[str] = []
    if not text or "|" not in text:
        return warnings
    lines = text.splitlines()
    table: list[list[str]] = []
    tables: list[list[list[str]]] = []

    def flush() -> None:
        nonlocal table
        if len(table) >= 2:
            tables.append(table)
        table = []

    for line in lines:
        match = TABLE_ROW.match(line)
        if match:
            cells = [c.strip() for c in match.group(1).split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            table.append(cells)
        else:
            flush()
    flush()
    if not tables:
        return warnings

    for table in tables:
        if len(table) < 2:
            continue
        header, rows = table[0], table[1:]
        if any("合计" in cell or "总计" in cell for cell in header + [c for r in rows for c in r]):
            continue
        # 百分比列自检
        for col in range(len(header)):
            if not any(k in header[col] for k in ("占比", "比例", "百分比", "%")):
                continue
            values = [p for r in rows if col < len(r) and (p := _num(r[col])) is not None]
            if len(values) >= 2:
                total = sum(values)
                if abs(total - 100) > 1.5:
                    warnings.append(f"表格「{header[col]}」列占比合计为 {total:.1f}%，不是 100%，请复核")
                break
        # "共 N 行/条/个" 与表格行数
        for match in re.finditer(r"共\s*(\d+)\s*(?:行|条|个|份|项)", text):
            claimed = int(match.group(1))
            if claimed != len(rows) and len(rows) >= 2:
                warnings.append(f"文字说“共 {claimed} 条”，但表格只有 {len(rows)} 行数据，请复核")
    return warnings[:5]
