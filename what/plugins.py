"""v68 Tier-0 声明式插件（借鉴 desktop-cc-gui 插件三层信任模型里的 Tier-0）。

参考项目把插件分成三层：Tier-0 声明式（JSON+CSS，零 JS）/ Tier-1 市场 JS / Tier-2 个人 JS。
内网场景我们只做 **Tier-0**：插件就是一个 ``plugin.json``，只能声明
设置区块/命令/状态栏项/面板和 ``configSchema``，**不允许任何可执行代码**。
前端（后续）按 manifest 渲染设置表单；后端负责发现、校验、暴露给 API。

目录：
    <workspace>/plugins/<插件 id>/plugin.json
    <项目根>/plugins/<插件 id>/plugin.json

manifest 示例::

    {
      "id": "token-meter",
      "name": "Token 用量",
      "version": "1.0.0",
      "description": "显示 token 用量",
      "permissions": ["ui:statusBar"],
      "contributes": {"statusBarItems": [{"id": "tokens", "label": "Token"}]},
      "configSchema": {"type": "object", "properties": {"show": {"type": "boolean"}}}
    }

校验规则（安全边界，对齐参考项目的"诚实声明"）：
- id 必须匹配 ``^[a-z0-9][a-z0-9._-]{0,63}$``，version 必填；
- 只允许 ``contributes`` 里声明的四种扩展点；
- 出现 ``main/entry/script/scripts/exec/eval`` 等可执行字段直接拒绝；
- manifest 大小上限 200KB。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_MANIFEST_BYTES = 200_000
PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
ALLOWED_CONTRIBUTES = frozenset({
    "settingsSections", "commands", "statusBarItems", "panels",
})
FORBIDDEN_KEYS = frozenset({
    "main", "entry", "script", "scripts", "exec", "eval", "code", "module",
})
MANIFEST_NAME = "plugin.json"
CONFIG_DIRNAME = Path("output") / "plugin-config"


@dataclass
class Plugin:
    id: str
    name: str
    version: str
    description: str
    permissions: list[str] = field(default_factory=list)
    contributes: dict[str, Any] = field(default_factory=dict)
    config_schema: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "permissions": list(self.permissions),
            "contributes": self.contributes,
            "configSchema": self.config_schema,
            "path": str(self.path or ""),
        }


def _find_forbidden_key(data: Any, path: str = "") -> str:
    """递归找可执行字段（只看 key，不看 value；value 里出现 main 是合法的）。"""
    if isinstance(data, dict):
        for key, value in data.items():
            name = str(key).lower()
            if name in FORBIDDEN_KEYS:
                return f"{path}{key}"
            found = _find_forbidden_key(value, f"{path}{key}.")
            if found:
                return found
    elif isinstance(data, list):
        for index, item in enumerate(data):
            found = _find_forbidden_key(item, f"{path}[{index}].")
            if found:
                return found
    return ""


def validate_manifest(data: Any) -> tuple[bool, str]:
    """校验 Tier-0 插件 manifest；返回 (是否合法, 错误说明)。"""
    if not isinstance(data, dict):
        return False, "manifest 必须是 JSON 对象"
    plugin_id = str(data.get("id") or "").strip()
    if not plugin_id:
        return False, "缺少 id"
    if not PLUGIN_ID_RE.match(plugin_id):
        return False, f"id 不合法（小写字母/数字/._-，≤64）：{plugin_id!r}"
    version = str(data.get("version") or "").strip()
    if not version:
        return False, "缺少 version"
    permissions = data.get("permissions") or []
    if not isinstance(permissions, list) or not all(isinstance(item, str) for item in permissions):
        return False, "permissions 必须是字符串数组"
    contributes = data.get("contributes") or {}
    if not isinstance(contributes, dict):
        return False, "contributes 必须是对象"
    unknown = set(contributes) - ALLOWED_CONTRIBUTES
    if unknown:
        return False, f"contributes 含不支持的扩展点：{', '.join(sorted(unknown))}"
    config_schema = data.get("configSchema") or {}
    if not isinstance(config_schema, dict):
        return False, "configSchema 必须是对象（JSON Schema）"
    forbidden = _find_forbidden_key(data)
    if forbidden:
        return False, f"Tier-0 声明式插件不允许可执行字段：{forbidden}"
    return True, ""


def _load_plugin_file(path: Path) -> tuple[Plugin | None, str]:
    try:
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            return None, f"{path.name} 超过 {MAX_MANIFEST_BYTES} 字节"
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        return None, f"{path}: {exc}"
    ok, error = validate_manifest(data)
    if not ok:
        return None, f"{path}: {error}"
    return (
        Plugin(
            id=str(data["id"]),
            name=str(data.get("name") or data["id"]),
            version=str(data["version"]),
            description=str(data.get("description") or ""),
            permissions=[str(item) for item in data.get("permissions") or []],
            contributes=dict(data.get("contributes") or {}),
            config_schema=dict(data.get("configSchema") or {}),
            path=path,
        ),
        "",
    )


def discover_plugins(*roots: Path | str | None) -> dict[str, Plugin]:
    """按顺序扫描插件目录（后面的同名覆盖前面的），返回 id → Plugin。"""
    found: dict[str, Plugin] = {}
    for root in roots:
        if not root:
            continue
        base = Path(root)
        if not base.is_dir():
            continue
        candidates: list[Path] = []
        try:
            candidates.extend(sorted(base.glob(f"*/{MANIFEST_NAME}")))
            candidates.extend(sorted(base.glob("*.json")))
        except OSError:
            continue
        for manifest in candidates:
            plugin, _error = _load_plugin_file(manifest)
            if plugin is not None:
                found[plugin.id] = plugin
    return found


def default_plugin_roots(workspace: Path | str | None = None) -> list[Path]:
    roots: list[Path] = []
    if workspace:
        roots.append(Path(workspace) / "plugins")
    project_plugins = Path(__file__).resolve().parent.parent / "plugins"
    if project_plugins.is_dir():
        roots.append(project_plugins)
    return roots


def plugins_payload(plugins: dict[str, Plugin]) -> list[dict[str, Any]]:
    return [plugin.to_dict() for plugin in sorted(plugins.values(), key=lambda item: item.id)]


# ============================================================== 插件配置（Tier-0 表单）
def config_path(workspace: Path | str, plugin_id: str) -> Path:
    """插件配置落盘位置：<workspace>/output/plugin-config/<id>.json（不写回插件目录）。"""
    return Path(workspace) / CONFIG_DIRNAME / f"{plugin_id}.json"


def schema_defaults(plugin: Plugin) -> dict[str, Any]:
    """按 configSchema 生成默认值。"""
    properties = (plugin.config_schema or {}).get("properties") or {}
    defaults: dict[str, Any] = {}
    for key, spec in properties.items():
        if not isinstance(spec, dict):
            continue
        if "default" in spec:
            defaults[key] = spec["default"]
        elif spec.get("type") == "boolean":
            defaults[key] = False
        elif spec.get("type") in ("integer", "number"):
            defaults[key] = 0
        elif spec.get("type") == "array":
            defaults[key] = []
        elif spec.get("type") == "object":
            defaults[key] = {}
        else:
            defaults[key] = ""
    return defaults


def _manual_validate(plugin: Plugin, config: dict[str, Any]) -> str:
    """不依赖 jsonschema 的最小校验（类型/枚举/必填）。"""
    schema = plugin.config_schema or {}
    properties = schema.get("properties") or {}
    for key in schema.get("required") or []:
        if key not in config:
            return f"缺少必填项：{key}"
    for key, value in config.items():
        spec = properties.get(key)
        if not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        if expected == "boolean" and not isinstance(value, bool):
            return f"{key} 必须是布尔值"
        if expected in ("integer", "number") and (
            isinstance(value, bool) or not isinstance(value, (int, float))
        ):
            return f"{key} 必须是数字"
        if expected == "string" and not isinstance(value, str):
            return f"{key} 必须是字符串"
        if expected == "array" and not isinstance(value, list):
            return f"{key} 必须是数组"
        if expected == "object" and not isinstance(value, dict):
            return f"{key} 必须是对象"
        enum = spec.get("enum")
        if enum and value not in enum:
            return f"{key} 只能是：{enum}"
    return ""


def validate_plugin_config(plugin: Plugin, config: Any) -> tuple[bool, str]:
    """按插件 configSchema 校验配置；返回 (是否合法, 错误说明)。"""
    if not isinstance(config, dict):
        return False, "config 必须是 JSON 对象"
    try:
        import jsonschema  # 项目依赖里已有

        if plugin.config_schema:
            try:
                jsonschema.validate(config, plugin.config_schema)
            except jsonschema.ValidationError as exc:
                path = "/".join(str(item) for item in exc.absolute_path) or "(root)"
                return False, f"配置不符合 schema（{path}）：{exc.message}"
            return True, ""
    except ImportError:
        pass
    error = _manual_validate(plugin, config)
    return (False, error) if error else (True, "")


def load_plugin_config(workspace: Path | str, plugin: Plugin) -> dict[str, Any]:
    """读取插件配置；没有配置时返回 defaults（只保留 schema 里声明的字段）。"""
    defaults = schema_defaults(plugin)
    path = config_path(workspace, plugin.id)
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return defaults
    if not isinstance(raw, dict):
        return defaults
    known = set((plugin.config_schema or {}).get("properties") or {})
    merged = dict(defaults)
    for key, value in raw.items():
        if key in known:
            merged[key] = value
    return merged


def save_plugin_config(
    workspace: Path | str, plugin: Plugin, config: Any
) -> tuple[bool, str, dict[str, Any]]:
    """校验并保存插件配置，返回 (是否成功, 错误说明, 生效配置)。"""
    ok, error = validate_plugin_config(plugin, config)
    if not ok:
        return False, error, load_plugin_config(workspace, plugin)
    known = set((plugin.config_schema or {}).get("properties") or {})
    effective = {key: value for key, value in dict(config).items() if key in known}
    path = config_path(workspace, plugin.id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(effective, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        return False, f"写配置失败：{exc}", load_plugin_config(workspace, plugin)
    return True, "", effective


def plugins_payload_with_config(
    plugins: dict[str, Plugin], workspace: Path | str | None = None
) -> list[dict[str, Any]]:
    """API 用：插件列表 + 当前配置（有 workspace 时附带 config/defaults）。"""
    payload = plugins_payload(plugins)
    if not workspace:
        return payload
    for item in payload:
        plugin = plugins.get(item["id"])
        if plugin is None:
            continue
        item["config"] = load_plugin_config(workspace, plugin)
        item["defaults"] = schema_defaults(plugin)
    return payload
