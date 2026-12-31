"""i18n.py - 国际化核心（纯 core，不依赖 Qt）。

职责：
  1. 维护支持的语言列表与偏好值（system / zh-CN / zh-TW / en / ja）；
  2. 解析「跟随系统」为具体语言（Windows 读用户界面语言，失败回退环境变量）；
  3. 通过 `tr()` 查翻译目录，未命中的文案原样返回简体中文，避免出现空字符串；
  4. 提供 `translate_text()` 供界面层对整段静态文案（含多行 tooltip）做翻译。

约定：翻译目录的键是简体中文源文案，zh-CN 不需要登记；新增文案先在
`i18n_catalog.py` 登记译文，再在界面里正常写中文即可，默认语言下零行为变化。
"""

from __future__ import annotations

import locale
import os
import re
import string
import sys
from typing import Dict, Iterable, List, Optional, Tuple

from .i18n_catalog import CATALOG

SOURCE_LOCALE = "zh-CN"
SUPPORTED_LOCALES: Tuple[str, ...] = ("zh-CN", "zh-TW", "en", "ja")
LANGUAGE_CHOICES: Tuple[str, ...] = ("system",) + SUPPORTED_LOCALES
DEFAULT_PREFERENCE = "system"

# 语言选择框里的原生名称（不随界面语言变化，方便用户找回自己的语言）
NATIVE_LANGUAGE_LABELS = {
    "system": "跟随系统",
    "zh-CN": "简体中文",
    "zh-TW": "繁體中文",
    "en": "English",
    "ja": "日本語",
}

_preference = DEFAULT_PREFERENCE
_current = SOURCE_LOCALE
_system_override: Optional[str] = None


def normalize_preference(value: object) -> str:
    """把配置值归一成合法语言偏好；非法值回退为「跟随系统」。"""
    text = str(value or "").strip()
    for choice in LANGUAGE_CHOICES:
        if text.lower() == choice.lower():
            return (
                "system"
                if choice == "system"
                else next(item for item in SUPPORTED_LOCALES if item.lower() == choice.lower())
            )
    return DEFAULT_PREFERENCE


def _windows_ui_locale() -> str:
    """Windows 用户界面语言（主线程 / 服务均可调用，失败返回空串）。"""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except Exception:  # noqa: BLE001 - 取不到语言就按环境变量回退
        return ""
    primary = lang_id & 0x3FF
    sublang = (lang_id >> 10) & 0x3F
    if primary == 0x04:  # LANG_CHINESE
        # SUBLANG_CHINESE_TRADITIONAL=1 / HONGKONG=3 / MACAU=5
        return "zh-TW" if sublang in (1, 3, 5) else "zh-CN"
    if primary == 0x11:  # LANG_JAPANESE
        return "ja"
    return "en"


def detect_system_locale() -> str:
    """探测当前系统语言；无法识别时回退英文，保证非中文系统不是满屏中文。"""
    override = _system_override
    if override:
        return _match_locale(override)
    win = _windows_ui_locale()
    if win:
        return win
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(key, "").strip()
        if value:
            return _match_locale(value)
    try:
        tag = locale.getlocale()[0] or ""
    except Exception:  # noqa: BLE001 - 某些精简环境 locale 不可用
        tag = ""
    return _match_locale(tag)


def _match_locale(tag: str) -> str:
    """把 `zh_TW` / `zh-Hant-HK` / `en_US` / `ja_JP` 归一成支持的语言代码。"""
    raw = str(tag or "").strip().lower().replace("_", "-")
    if not raw:
        return "en"
    if raw.startswith(("zh-tw", "zh-hk", "zh-mo", "zh-hant")):
        return "zh-TW"
    if raw.startswith("zh"):
        return "zh-CN"
    if raw.startswith("ja"):
        return "ja"
    if raw.startswith("en"):
        return "en"
    return "en"


def resolve_locale(preference: object = None, system_locale: Optional[str] = None) -> str:
    """把语言偏好解析成实际生效语言。"""
    pref = normalize_preference(_preference if preference is None else preference)
    if pref in SUPPORTED_LOCALES:
        return pref
    if system_locale is not None:
        return _match_locale(system_locale)
    return detect_system_locale()


def set_language(preference: object, system_locale: Optional[str] = None) -> str:
    """设置当前语言偏好并返回实际生效语言。线程安全读取由 GIL 保证。"""
    global _preference, _current
    _preference = normalize_preference(preference)
    _current = resolve_locale(_preference, system_locale)
    return _current


def current_locale() -> str:
    return _current


def current_preference() -> str:
    return _preference


def set_system_locale_override(value: Optional[str]) -> None:
    """测试 / 诊断用：固定「系统语言」探测结果，传 None 恢复真实探测。"""
    global _system_override
    _system_override = str(value) if value else None


def reset() -> None:
    """恢复默认（跟随系统、简体中文生效）；供测试夹具调用。"""
    global _preference, _current
    _preference = DEFAULT_PREFERENCE
    _current = SOURCE_LOCALE


def tr(text: str, **fmt: object) -> str:
    """翻译单条文案；未登记的语言或文案回退到源文案。"""
    return _format(translate_text(text), fmt)


_FORMATTER = string.Formatter()
_TEMPLATE_CACHE: Dict[str, List[Tuple[re.Pattern[str], str, Tuple[str, ...]]]] = {}


def _template_entries(locale_code: str) -> List[Tuple[re.Pattern[str], str, Tuple[str, ...]]]:
    """编译带占位符的目录条目，用于翻译运行期拼接出的动态中文文案。"""
    cached = _TEMPLATE_CACHE.get(locale_code)
    if cached is not None:
        return cached
    entries: List[Tuple[re.Pattern[str], str, Tuple[str, ...]]] = []
    for key, row in CATALOG.items():
        target = row.get(locale_code) or ""
        if not target or "{" not in key or target == key:
            continue
        parts: List[str] = []
        fields: List[str] = []
        literal_len = 0
        valid = True
        try:
            parsed = list(_FORMATTER.parse(key))
        except ValueError:
            continue
        for literal, field_name, format_spec, conversion in parsed:
            if literal:
                parts.append(re.escape(literal))
                literal_len += len(literal)
            if field_name is not None:
                if format_spec or conversion or not field_name or field_name in fields:
                    valid = False
                    break
                group = f"f{len(fields)}"
                parts.append(f"(?P<{group}>.*?)")
                fields.append(field_name)
        if not valid or not fields or literal_len < 2:
            continue
        try:
            pattern = re.compile("^" + "".join(parts) + "$", re.DOTALL)
        except re.error:
            continue
        entries.append((pattern, target, tuple(fields)))
    entries.sort(key=lambda item: len(item[0].pattern), reverse=True)
    _TEMPLATE_CACHE[locale_code] = entries
    return entries


def _translate_template(text: str, code: str, depth: int = 0) -> str:
    """按已登记的模板反查动态文案；只处理含占位符的键，避免误译用户输入。"""
    for pattern, target, fields in _template_entries(code):
        match = pattern.match(text)
        if match is None:
            continue
        values = {}
        for index, name in enumerate(fields):
            value = match.group(f"f{index}")
            if depth < 2:
                nested = translate_text(value, code, _depth=depth + 1)
                if nested != value:
                    value = nested
            values[name] = value
        try:
            return target.format(**values)
        except (KeyError, ValueError, IndexError):
            continue
    return text


def translate_text(text: str, locale_code: Optional[str] = None, _depth: int = 0) -> str:
    """翻译可能包含多行的静态文案：先查整段，未命中再按模板 / 逐行查。"""
    if not text:
        return text
    code = locale_code or _current
    if code == SOURCE_LOCALE:
        return text
    entry = CATALOG.get(text)
    if entry is not None:
        return entry.get(code) or text
    templated = _translate_template(text, code, _depth)
    if templated != text:
        return templated
    if "\n" in text:
        lines = text.split("\n")
        changed = False
        translated: List[str] = []
        for line in lines:
            line_entry = CATALOG.get(line)
            if line_entry is not None and line_entry.get(code):
                translated.append(line_entry[code])
                changed = True
            else:
                line_tpl = _translate_template(line, code)
                translated.append(line_tpl)
                if line_tpl != line:
                    changed = True
        if changed:
            return "\n".join(translated)
    return text


_STANDARD_BUTTONS = {
    "OK": {"zh-CN": "确定", "zh-TW": "確定", "en": "OK", "ja": "OK"},
    "Cancel": {"zh-CN": "取消", "zh-TW": "取消", "en": "Cancel", "ja": "キャンセル"},
    "Yes": {"zh-CN": "是", "zh-TW": "是", "en": "Yes", "ja": "はい"},
    "No": {"zh-CN": "否", "zh-TW": "否", "en": "No", "ja": "いいえ"},
    "Close": {"zh-CN": "关闭", "zh-TW": "關閉", "en": "Close", "ja": "閉じる"},
    "Save": {"zh-CN": "保存", "zh-TW": "儲存", "en": "Save", "ja": "保存"},
    "Apply": {"zh-CN": "应用", "zh-TW": "套用", "en": "Apply", "ja": "適用"},
    "Reset": {"zh-CN": "重置", "zh-TW": "重設", "en": "Reset", "ja": "リセット"},
    "Discard": {"zh-CN": "放弃", "zh-TW": "捨棄", "en": "Discard", "ja": "破棄"},
    "Help": {"zh-CN": "帮助", "zh-TW": "說明", "en": "Help", "ja": "ヘルプ"},
    "Open": {"zh-CN": "打开", "zh-TW": "開啟", "en": "Open", "ja": "開く"},
}

_SPIN_TEXT = {
    "关闭": {"zh-CN": "关闭", "zh-TW": "關閉", "en": "Off", "ja": "オフ"},
    "不延迟": {"zh-CN": "不延迟", "zh-TW": "不延遲", "en": "No delay", "ja": "遅延なし"},
    "跟随默认": {"zh-CN": "跟随默认", "zh-TW": "跟隨預設", "en": "Use default", "ja": "既定に従う"},
}


_LIST_SEPARATORS = {"zh-CN": "、", "zh-TW": "、", "en": ", ", "ja": "、"}


def list_separator(locale_code: Optional[str] = None) -> str:
    """列表连接分隔符：中文/日文用顿号，英文用逗号加空格。"""
    code = locale_code or _current
    return _LIST_SEPARATORS.get(code, ", ")


def join_list(items: Iterable[object], locale_code: Optional[str] = None) -> str:
    """按当前界面语言连接用户可见的列表项。"""
    return list_separator(locale_code).join(str(item) for item in items)


def translate_button_text(text: str, locale_code: Optional[str] = None) -> str:
    """把 Qt 标准按钮英文（OK / Cancel / Yes / No…）映射到当前语言。"""
    if not text:
        return text
    code = locale_code or _current
    if code == SOURCE_LOCALE:
        return text
    raw = text.replace("&", "").strip()
    entry = _STANDARD_BUTTONS.get(raw)
    if entry:
        label = entry.get(code) or raw
        return text.replace(raw, label) if raw in text else label
    return translate_text(text, code)


def translate_spin_text(text: str, locale_code: Optional[str] = None) -> str:
    """数值框特殊值（关闭 / 不延迟 / 跟随默认）按控件语境翻译，区别于按钮的 Close。"""
    if not text:
        return text
    code = locale_code or _current
    if code == SOURCE_LOCALE:
        return text
    entry = _SPIN_TEXT.get(text)
    if entry:
        return entry.get(code) or text
    return translate_text(text, code)


def _format(text: str, fmt: dict) -> str:
    if not fmt:
        return text
    try:
        return text.format(**fmt)
    except (KeyError, ValueError, IndexError):
        return text


def language_options(locale_code: Optional[str] = None) -> List[Tuple[str, str]]:
    """返回 [(偏好值, 显示名称)]；只有「跟随系统」随界面语言翻译，其余用原生名称。"""
    code = locale_code or _current
    result: List[Tuple[str, str]] = []
    for choice in LANGUAGE_CHOICES:
        label = NATIVE_LANGUAGE_LABELS[choice]
        if choice == "system":
            entry = CATALOG.get(label)
            if entry and entry.get(code):
                label = entry[code]
        result.append((choice, label))
    return result


def catalog_locales() -> Iterable[str]:
    return SUPPORTED_LOCALES


def catalog_missing_locales() -> List[str]:
    """返回目录中缺少某语言译文的键对应语言（供测试做完整性护栏）。"""
    missing: List[str] = []
    for key, entry in CATALOG.items():
        for code in SUPPORTED_LOCALES:
            if code == SOURCE_LOCALE:
                continue
            if not str(entry.get(code, "")).strip():
                missing.append(f"{code}:{key}")
    return missing
