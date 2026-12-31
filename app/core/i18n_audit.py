"""i18n_audit.py - 四语目录与显式本地化表的静态审计（AP91）。

审计覆盖：
- 业务目录 CATALOG：缺失语种、空译文、占位符集合不一致、格式串语法错误；
- UI 分片聚合：同一 key 在不同分片出现冲突译文；
- 源码中的 `i18n.tr("字面量", ...)` / `translate_text("字面量")`：
  key 必须入目录、四语必须齐全、调用传入的占位符必须出现在 key 中；
- 独立四语数据面：error_guidance、help_guides、help_i18n 的通知摘要。

本模块只读本地源码与内存数据，不联网、不写盘、不启动 Qt。
"""

from __future__ import annotations

import ast
import contextlib
import string
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from . import i18n

TARGET_LOCALES: Tuple[str, ...] = ("zh-TW", "en", "ja")
_ALL_LOCALES: Tuple[str, ...] = ("zh-CN", "zh-TW", "en", "ja")
_CATALOG_FILE_PREFIX = "i18n"
_Formatter = string.Formatter()


@dataclass(frozen=True)
class AuditIssue:
    """单条审计问题。"""

    surface: str
    key: str
    locale: str
    code: str
    detail: str

    def as_dict(self) -> Dict[str, str]:
        return asdict(self)


def extract_placeholders(text: str) -> Optional[Tuple[str, ...]]:
    """提取格式串占位符；语法非法返回 None。"""
    found: Set[str] = set()
    try:
        for _, field_name, _, _ in _Formatter.parse(text):
            if field_name:
                head = field_name.split("!", 1)[0].split(":", 1)[0]
                root = head.split(".", 1)[0].split("[", 1)[0]
                if root:
                    found.add(root)
    except ValueError:
        return None
    return tuple(sorted(found))


def _is_empty(value: object) -> bool:
    return not isinstance(value, str) or not value.strip()


def _audit_translation_entry(
    surface: str,
    key: str,
    entry: Mapping[str, object],
    issues: List[AuditIssue],
    *,
    require_source: bool = False,
) -> None:
    if not key.strip():
        issues.append(AuditIssue(surface, key, "zh-CN", "empty_key", "目录 key 为空"))
        return
    base_placeholders = extract_placeholders(key)
    if base_placeholders is None:
        issues.append(AuditIssue(surface, key, "zh-CN", "format_syntax", "key 的格式串语法非法"))
        return
    locales: Sequence[str] = _ALL_LOCALES if require_source else TARGET_LOCALES
    for locale in locales:
        value = entry.get(locale)
        if locale not in entry:
            issues.append(AuditIssue(surface, key, locale, "missing_locale", "缺少语种"))
            continue
        if _is_empty(value):
            issues.append(AuditIssue(surface, key, locale, "empty_value", "译文为空或仅空白"))
            continue
        assert isinstance(value, str)
        placeholders = extract_placeholders(value)
        if placeholders is None:
            issues.append(AuditIssue(surface, key, locale, "format_syntax", "译文的格式串语法非法"))
            continue
        if placeholders != base_placeholders:
            issues.append(
                AuditIssue(
                    surface,
                    key,
                    locale,
                    "placeholder_mismatch",
                    f"期望 {list(base_placeholders)}，实际 {list(placeholders)}",
                )
            )


def audit_catalog(catalog: Optional[Mapping[str, Mapping[str, object]]] = None) -> List[AuditIssue]:
    """审计完整目录的缺失语种、空值与占位符一致性。"""
    data = i18n.CATALOG if catalog is None else catalog
    issues: List[AuditIssue] = []
    for key, entry in data.items():
        _audit_translation_entry("catalog", key, entry, issues)
    return issues


def audit_ui_shard_conflicts(
    rows: Optional[Iterable[Tuple[str, str, str, str]]] = None,
) -> List[AuditIssue]:
    """检查 UI 分片聚合中同一 key 是否存在冲突译文。"""
    if rows is None:
        from . import i18n_catalog_ui as ui_catalog

        rows = getattr(ui_catalog, "_ALL", ())
    issues: List[AuditIssue] = []
    seen: Dict[str, Tuple[str, str, str]] = {}
    for row in rows:
        key, zh_tw, en, ja = row
        current = (zh_tw, en, ja)
        previous = seen.get(key)
        if previous is None:
            seen[key] = current
        elif previous != current:
            issues.append(
                AuditIssue(
                    "ui_catalog",
                    key,
                    "*",
                    "conflicting_duplicate",
                    "同一 key 在多个分片出现不一致译文",
                )
            )
    return issues


def _literal_source_calls(root: Path) -> List[Tuple[Path, int, str, Tuple[str, ...]]]:
    calls: List[Tuple[Path, int, str, Tuple[str, ...]]] = []
    for path in sorted((root / "app").rglob("*.py")):
        if path.name.startswith(_CATALOG_FILE_PREFIX):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in ("tr", "translate_text"):
                continue
            if not node.args:
                continue
            first = node.args[0]
            if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
                continue
            key = first.value
            if not key.strip():
                continue
            kwargs = tuple(sorted(kw.arg for kw in node.keywords if kw.arg))
            calls.append((path, node.lineno, key, kwargs))
    return calls


def audit_source_calls(
    root: Optional[Path] = None,
    catalog: Optional[Mapping[str, Mapping[str, object]]] = None,
) -> Tuple[List[AuditIssue], int]:
    """审计源码内 tr 字面量调用的目录覆盖与占位符参数。"""
    base = Path(__file__).resolve().parents[2] if root is None else root
    data = i18n.CATALOG if catalog is None else catalog
    issues: List[AuditIssue] = []
    calls = _literal_source_calls(base)
    for path, lineno, key, kwargs in calls:
        rel = path.relative_to(base).as_posix()
        surface = f"{rel}:{lineno}"
        entry = data.get(key)
        if entry is None:
            issues.append(AuditIssue(surface, key, "*", "missing_catalog_key", "tr 字面量未入目录"))
            continue
        placeholders = extract_placeholders(key)
        if placeholders is None:
            issues.append(
                AuditIssue(surface, key, "zh-CN", "format_syntax", "key 的格式串语法非法")
            )
            continue
        for keyword in kwargs:
            if keyword not in placeholders:
                issues.append(
                    AuditIssue(
                        surface,
                        key,
                        "zh-CN",
                        "unexpected_kwarg",
                        f"调用传入占位符 {{{keyword}}} 但 key 中不存在",
                    )
                )
    return issues, len(calls)


def _audit_locale_mapping(
    surface: str, key: str, entry: Mapping[str, object], issues: List[AuditIssue]
) -> None:
    for locale in _ALL_LOCALES:
        value = entry.get(locale)
        if locale not in entry:
            issues.append(AuditIssue(surface, key, locale, "missing_locale", "缺少语种"))
        elif _is_empty(value):
            issues.append(AuditIssue(surface, key, locale, "empty_value", "译文为空或仅空白"))


def audit_embedded_surfaces() -> List[AuditIssue]:
    """审计源码内独立承载的四语提示表。"""
    issues: List[AuditIssue] = []

    from ..ui import error_guidance, help_i18n
    from . import help_guides

    for key, entry in error_guidance._STEPS.items():
        _audit_locale_mapping("error_guidance.steps", key, entry, issues)
    _audit_locale_mapping("error_guidance.prefix", "_PREFIX", error_guidance._PREFIX, issues)

    flows_by_locale = help_guides._FLOWS
    for locale in _ALL_LOCALES:
        flows = flows_by_locale.get(locale, ())
        if len(flows) != 4:
            issues.append(
                AuditIssue(
                    "help_guides.flows",
                    locale,
                    locale,
                    "locale_flow_count",
                    f"流程数量为 {len(flows)}",
                )
            )
        for flow in flows:
            if _is_empty(flow.title) or _is_empty(flow.summary):
                issues.append(
                    AuditIssue(
                        "help_guides.flows", flow.key, locale, "empty_value", "流程标题或摘要为空"
                    )
                )
            if len(flow.steps) != 4:
                issues.append(
                    AuditIssue(
                        "help_guides.steps",
                        flow.key,
                        locale,
                        "step_count",
                        f"步骤数量为 {len(flow.steps)}",
                    )
                )
            for step in flow.steps:
                if _is_empty(step.title) or _is_empty(step.detail):
                    issues.append(
                        AuditIssue(
                            "help_guides.steps",
                            flow.key,
                            locale,
                            "empty_value",
                            "步骤标题或说明为空",
                        )
                    )

    notices = getattr(help_i18n, "_NOTICES", {})
    for locale in ("zh-TW", "en", "ja"):
        data = notices.get(locale)
        if not isinstance(data, dict):
            issues.append(
                AuditIssue("help_i18n.notices", locale, locale, "missing_locale", "缺少通知摘要")
            )
            continue
        for field in ("label", "title", "intro"):
            if _is_empty(data.get(field)):
                issues.append(
                    AuditIssue(
                        "help_i18n.notices", f"{locale}.{field}", locale, "empty_value", "字段为空"
                    )
                )
        items = data.get("items")
        if not isinstance(items, list) or len(items) != 8:
            issues.append(
                AuditIssue(
                    "help_i18n.notices",
                    f"{locale}.items",
                    locale,
                    "item_count",
                    "通知摘要不是 8 条",
                )
            )
            continue
        for index, item in enumerate(items):
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                issues.append(
                    AuditIssue(
                        "help_i18n.notices",
                        f"{locale}.items[{index}]",
                        locale,
                        "bad_item",
                        "条目格式错误",
                    )
                )
                continue
            title, body = item
            if _is_empty(title) or _is_empty(body):
                issues.append(
                    AuditIssue(
                        "help_i18n.notices",
                        f"{locale}.items[{index}]",
                        locale,
                        "empty_value",
                        "标题或正文为空",
                    )
                )
    return issues


def audit_data_surfaces() -> List[AuditIssue]:
    """审计导出表头、原因文本、路径标签等「数据面」文案的目录覆盖（AP113）。"""
    from . import datadir, history_store, matcher, scan_export

    issues: List[AuditIssue] = []
    surfaces: Dict[str, Iterable[str]] = {
        "scan_export.headers": scan_export._HEADERS_CN.values(),
        "history_store.csv_columns": [name for name, _getter in history_store.CSV_COLUMNS],
        "history_store.scopes": [
            "一键优化",
            "定时清理",
            "提醒清理",
            "选中清理",
            "其他来源",
            "{name} 提醒清理",
            "定时清理（计划任务兜底）",
        ],
        "matcher.keep_hints": matcher.KEEP_HINT_NAMES.values(),
    }
    with contextlib.suppress(Exception):
        surfaces["datadir.labels"] = [label for label, _path in datadir.describe()]
    for surface, keys in surfaces.items():
        for key in sorted({str(key) for key in keys if str(key).strip()}):
            entry = i18n.CATALOG.get(key)
            if entry is None:
                issues.append(
                    AuditIssue(surface, key, "*", "missing_catalog_key", "数据面文案未入目录")
                )
                continue
            for locale in TARGET_LOCALES:
                if _is_empty(entry.get(locale)):
                    issues.append(AuditIssue(surface, key, locale, "missing_locale", "缺少语种"))
    return issues


def audit_repository(root: Optional[Path] = None) -> Dict[str, object]:
    """执行完整四语审计并返回可序列化报告。"""
    base = Path(__file__).resolve().parents[2] if root is None else root
    catalog_issues = audit_catalog()
    shard_issues = audit_ui_shard_conflicts()
    call_issues, call_count = audit_source_calls(base)
    embedded_issues = audit_embedded_surfaces()
    data_issues = audit_data_surfaces()
    issues = (
        list(catalog_issues)
        + list(shard_issues)
        + list(call_issues)
        + list(embedded_issues)
        + list(data_issues)
    )
    return {
        "schema": "ramc/i18n-audit",
        "version": 1,
        "ok": not issues,
        "issue_count": len(issues),
        "stats": {
            "catalog_keys": len(i18n.CATALOG),
            "literal_calls": call_count,
            "issues_by_surface": {
                "catalog": len(catalog_issues),
                "ui_catalog": len(shard_issues),
                "source_calls": len(call_issues),
                "embedded": len(embedded_issues),
                "data_surfaces": len(data_issues),
            },
        },
        "issues": [issue.as_dict() for issue in issues],
    }


def format_report(report: Mapping[str, object]) -> str:
    """把审计报告渲染为 CLI 可读文本。"""
    ok = bool(report.get("ok"))
    stats = report.get("stats")
    stats_map: Mapping[str, object] = stats if isinstance(stats, dict) else {}
    lines = [
        f"RamC i18n audit: {'OK' if ok else 'FAILED'}",
        f"catalog keys: {stats_map.get('catalog_keys', 0)} | literal calls: {stats_map.get('literal_calls', 0)}",
        f"issues: {report.get('issue_count', 0)}",
    ]
    issues = report.get("issues")
    if isinstance(issues, list):
        for item in issues[:50]:
            if not isinstance(item, dict):
                continue
            lines.append(
                f"  [{item.get('code')}] {item.get('surface')} ({item.get('locale')}): "
                f"{item.get('key')} - {item.get('detail')}"
            )
        if len(issues) > 50:
            lines.append(f"  ... {len(issues) - 50} more")
    return "\n".join(lines)
