"""ignore_rules.py - 未识别进程忽略名单的范围解析。

早期忽略名单只存进程名，点一次「忽略」就把所有同名进程一起藏掉。
对 python.exe、node.exe 这类宿主来说，这等于把整类程序都从候选里删了。
现在一条忽略项可以限定三种范围：

    name:python.exe                 所有同名进程（兼容旧格式：裸进程名）
    path:C:\\work\\venv\\python.exe  只忽略这个可执行文件
    cmdline:my-agent serve          只忽略命令行包含该关键字的进程

旧的裸字符串仍然有效，读取时按 name 处理；写回时统一成带前缀的格式。
匹配在扫描线程里执行，这里只做纯字符串判断，不碰配置也不依赖 Qt。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

KIND_NAME = "name"
KIND_PATH = "path"
KIND_CMDLINE = "cmdline"
KINDS = (KIND_NAME, KIND_PATH, KIND_CMDLINE)
KIND_LABELS = {
    KIND_NAME: "进程名",
    KIND_PATH: "路径",
    KIND_CMDLINE: "命令行",
}
PREFIXES = {
    KIND_NAME: "name:",
    KIND_PATH: "path:",
    KIND_CMDLINE: "cmdline:",
}
MAX_IGNORE_ENTRIES = 100


def _split(raw: str) -> Tuple[str, str]:
    text = str(raw or "").strip()
    if not text:
        return KIND_NAME, ""
    lowered = text.lower()
    for kind in KINDS:
        prefix = PREFIXES[kind]
        if lowered.startswith(prefix):
            return kind, text[len(prefix):].strip()
    # 没有前缀但明显是绝对路径（C:\... 或 \\server\...）时按路径处理，
    # 手改配置或旧脚本直接写路径也能得到正确语义。
    if (len(text) >= 3 and text[1] == ":" and text[2] in "\\/") or text.startswith("\\\\"):
        return KIND_PATH, text
    return KIND_NAME, text


def _path_norm(value: str) -> str:
    text = str(value or "").strip().strip('"')
    if not text:
        return ""
    return os.path.normcase(os.path.normpath(os.path.expandvars(text)))


def make_entry(kind: str, value: str) -> Optional[str]:
    """把用户输入洗成规范条目；空值或未知类型返回 None。"""
    kind = kind if kind in KINDS else KIND_NAME
    text = str(value or "").strip().strip('"')
    if not text:
        return None
    if kind == KIND_NAME:
        return f"{PREFIXES[kind]}{text.lower()}"
    if kind == KIND_PATH:
        return f"{PREFIXES[kind]}{_path_norm(text)}"
    return f"{PREFIXES[kind]}{text.lower()}"


def normalize_entry(raw: str) -> Optional[str]:
    kind, value = _split(raw)
    return make_entry(kind, value)


def normalize_entries(items: Iterable[object]) -> List[str]:
    """规范化并去重（按范围 + 值），最多保留 MAX_IGNORE_ENTRIES 条。"""
    result: List[str] = []
    seen = set()
    for item in items:
        entry = normalize_entry(str(item))
        if entry is None:
            continue
        key = entry.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
        if len(result) >= MAX_IGNORE_ENTRIES:
            break
    return result


@dataclass(frozen=True)
class IgnoreRule:
    kind: str
    value: str

    @property
    def entry(self) -> str:
        if self.kind == KIND_NAME:
            return f"name:{self.value}"
        if self.kind == KIND_PATH:
            return f"path:{self.value}"
        return f"cmdline:{self.value}"

    @property
    def label(self) -> str:
        if self.kind == KIND_PATH:
            name = os.path.basename(self.value) or self.value
            return f"{name}（仅此路径）"
        if self.kind == KIND_CMDLINE:
            return f"命令行含「{self.value}」"
        return self.value

    def matches(self, name_lower: str, exe_path: str, cmdline: str) -> bool:
        if self.kind == KIND_NAME:
            return name_lower == self.value
        if self.kind == KIND_PATH:
            return bool(exe_path) and _path_norm(exe_path) == self.value
        return bool(self.value) and self.value in (cmdline or "").lower()


def parse_entries(entries: Optional[Sequence[object]]) -> List[IgnoreRule]:
    rules: List[IgnoreRule] = []
    for raw in entries or []:
        kind, value = _split(str(raw))
        if not value:
            continue
        if kind == KIND_PATH:
            value = _path_norm(value)
            if not value:
                continue
        else:
            value = value.lower()
        rules.append(IgnoreRule(kind, value))
    return rules


def describe_entry(entry: str) -> str:
    kind, value = _split(entry)
    if kind == KIND_PATH:
        return f"路径 · {value}"
    if kind == KIND_CMDLINE:
        return f"命令行 · {value}"
    return f"进程名 · {value}"


def split_entry(entry: str) -> Tuple[str, str]:
    """给 UI 编辑用：返回 (kind, 原始值)。"""
    return _split(entry)


def is_legacy_bare_entry(raw: object) -> bool:
    """判断一条忽略项是否是 v0.14 之前的裸进程名。

    只用于升级提示：带前缀的条目和手写的绝对路径都不算旧格式。
    """
    text = str(raw or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if any(lowered.startswith(prefix) for prefix in PREFIXES.values()):
        return False
    is_path = (
        len(text) >= 3 and text[1] == ":" and text[2] in "\\/"
    ) or text.startswith("\\\\")
    return not is_path
