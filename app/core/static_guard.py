"""AP94：安全变体静态检查核心。

把 AP73 的几类静态守卫扩展为可复用、可用合成代码片段自测的扫描器：

- PATH：裸工具名、`shell=True`、`os.system`、`shutil.which` 查找受管工具，
  以及通过局部变量 / 拼接 / f-string 隐藏的裸工具名；
- AutoText：局部变量或属性形式的 QLabel 动态 `setText` 未显式 `Qt.PlainText`，
  以及显式 `Qt.AutoText`；
- JSON：`json.load` 与“先读文件到变量、再 `json.loads`”的绕过写法；
- 文件写入跟随链接：敏感持久化模块中的直接路径写入 / 拷贝 / 移动、
  `open(..., "w")` 与未带 `O_NOFOLLOW` 的 `os.open`；
- 环境变量根未校验与权限错误吞没（AP109）：TEMP / APPDATA / PROGRAMDATA 等
  环境变量未经白名单校验直接进入路径构造或文件系统调用，以及
  `try: path.exists() except OSError: pass` 把无权限误判为不存在。

本模块只做静态分析，不执行被扫描代码。`tools/static_guard.py` 为 CLI。
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]

BANNED_TOOLS = {
    "powershell",
    "powershell.exe",
    "cmd",
    "cmd.exe",
    "nvidia-smi",
    "nvidia-smi.exe",
    "icacls",
    "icacls.exe",
    "schtasks",
    "schtasks.exe",
    "signtool",
    "signtool.exe",
}

SUBPROCESS_FUNCS = {
    "run",
    "Popen",
    "call",
    "check_call",
    "check_output",
    "system",
    "start",
    "popen",
    "getoutput",
    "getstatusoutput",
    "create_subprocess_exec",
    "create_subprocess_shell",
}

# 这些模块负责写持久化状态 / 策略 / 备份 / 配置，写入必须走临时文件 + os.replace
# 或带 O_NOFOLLOW 的显式打开，不能直接跟随路径写入或拷贝。
SENSITIVE_WRITE_MODULES = (
    "installer/setup_app.py",
    "app/core/update.py",
    "app/core/backup.py",
    "app/core/rule_pack.py",
    "app/core/policy.py",
    "app/core/config/store.py",
    "app/core/config/rules_store.py",
    "app/core/peaks.py",
    "app/core/settle.py",
    "app/core/notifications.py",
    "app/core/single_instance.py",
    "app/core/stability.py",
    "app/core/diagnostic.py",
    "app/core/scene_snapshot.py",
    "app/core/safe_fs.py",
    "tools/key_guard.py",
    "tools/policy_sign.py",
    "tools/update_sign.py",
    "tools/rule_pack_sign.py",
)


@dataclass(frozen=True)
class GuardIssue:
    rule: str
    path: str
    line: int
    detail: str

    def format(self) -> str:
        return f"[{self.rule}] {self.path}:{self.line}: {self.detail}"


def _call_name(node: ast.AST) -> str:
    if not isinstance(node, ast.Call):
        return ""
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _attr_chain(node: ast.AST) -> str:
    """返回点号分隔的属性/名称链，例如 `shutil.which` / `self.lbl.setText`。"""
    parts: List[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return ""


def _target_root(target: ast.AST) -> str:
    """赋值目标的可比较名称：Name → `x`；Attribute → `self.x`；其余返回空。"""
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        parent = _attr_chain(target.value)
        return f"{parent}.{target.attr}" if parent else target.attr
    return ""


def _function_units(tree: ast.Module) -> List[ast.AST]:
    """返回模块级语句单元 + 每个函数（含方法）各一次，避免重复报告。"""
    units: List[ast.AST] = []
    top = ast.Module(
        body=[
            stmt
            for stmt in tree.body
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ],
        type_ignores=[],
    )
    units.append(top)
    units.extend(
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    )
    return units


def _collect_constant_strings(tree: ast.AST) -> Dict[str, List[str]]:
    """收集模块级与函数内简单字符串赋值，用于识别 `exe = "cmd"` 变体。"""
    env: Dict[str, List[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            values = _literal_strings(node.value, env)
            if not values:
                continue
            for target in node.targets:
                name = _target_root(target)
                if name:
                    env.setdefault(name, []).extend(values)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            name = _target_root(node.target)
            ann_values = _literal_strings(node.value, env)
            if name and ann_values:
                env.setdefault(name, []).extend(ann_values)
    # 多轮传播：a = "cmd"; b = a；args = ["cmd"]; args.append("x")；self.exe = "cmd"
    for _ in range(4):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                values = _literal_strings(node.value, env)
                if not values:
                    continue
                for target in node.targets:
                    name = _target_root(target)
                    if name and not set(values).issubset(env.get(name, [])):
                        env.setdefault(name, []).extend(values)
                        changed = True
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                method = node.func.attr
                if method not in {"append", "extend", "insert"}:
                    continue
                name = _target_root(node.func.value)
                if not name:
                    continue
                extra_values: List[str] = []
                if method == "append" and node.args or method == "extend" and node.args:
                    extra_values = _literal_strings(node.args[0], env)
                elif method == "insert" and len(node.args) >= 2:
                    extra_values = _literal_strings(node.args[1], env)
                if extra_values and not set(extra_values).issubset(env.get(name, [])):
                    env.setdefault(name, []).extend(values[:32])
                    changed = True
        if not changed:
            break
    return env


def _literal_strings(node: ast.AST, env: Dict[str, List[str]]) -> List[str]:
    """把表达式尽量解析为字符串字面量候选；只用于静态匹配，不追求完备。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.Name):
        return list(env.get(node.id, []))
    if isinstance(node, ast.Attribute):
        return list(env.get(_target_root(node), []))
    if isinstance(node, ast.JoinedStr):
        parts: List[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append(" ")
        return ["".join(parts)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _literal_strings(node.left, env)
        right = _literal_strings(node.right, env)
        if left and right:
            return [a + b for a in left for b in right][:16]
        return left or right
    if isinstance(node, ast.Call):
        name = _call_name(node)
        if name in {"strip", "lower", "upper", "casefold"} and isinstance(node.func, ast.Attribute):
            return _literal_strings(node.func.value, env)
        if name in {"str", "Path"} and node.args:
            return _literal_strings(node.args[0], env)
        if name == "which" and node.args:
            # shutil.which("powershell")：把参数当工具名暴露
            return _literal_strings(node.args[0], env)
    if isinstance(node, (ast.List, ast.Tuple)):
        out: List[str] = []
        for elt in node.elts:
            out.extend(_literal_strings(elt, env))
            if len(out) >= 32:
                break
        return out
    return []


def _first_token_predicates(strings: Sequence[str]) -> Tuple[List[str], List[str]]:
    """返回 (裸受管工具调用, 字符串命令候选)。

    字符串命令候选 = 常量字符串里含有受管工具名，或首段不是绝对路径且看起来像命令。
    这里宁严勿漏：subprocess 接受纯字符串命令本身就是 PATH 搜索风险。
    """
    bare: List[str] = []
    string_cmd: List[str] = []
    for raw in strings:
        text = raw.strip().strip('"').strip("'")
        if not text:
            continue
        low = text.lower()
        head = low.split()[0] if low.split() else low
        head = head.strip('"').strip("'")
        if head in BANNED_TOOLS or any(
            low == tool or low.startswith(tool + " ") for tool in BANNED_TOOLS
        ):
            bare.append(raw)
            continue
        # 绝对路径（盘符 / 正斜杠 / 反斜杠）是安全的；否则纯字符串命令走 PATH
        if " " in text and not (len(text) >= 2 and text[1] == ":" or text.startswith(("/", "\\"))):
            string_cmd.append(raw)
    return bare, string_cmd


# ---------------------------------------------------------------------------
# PATH
# ---------------------------------------------------------------------------
def _shell_value_enabled(node: ast.AST) -> bool:
    """shell 参数是否可能为真：只接受字面量 False / None / 0。"""
    if isinstance(node, ast.Constant):
        value = node.value
        if value is False or value is None:
            return False
        return not (isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0)
    return True


def _command_head_expr(first: ast.AST) -> ast.AST:
    if isinstance(first, ast.Starred):
        first = first.value
    if isinstance(first, (ast.List, ast.Tuple)) and first.elts:
        head = first.elts[0]
        if isinstance(head, ast.Starred):
            head = head.value
            if isinstance(head, (ast.List, ast.Tuple)) and head.elts:
                return head.elts[0]
        return head
    return first


def scan_path_tools(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("PATH_SYNTAX", filename, exc.lineno or 0, str(exc))]
    env = _collect_constant_strings(tree)
    issues: List[GuardIssue] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        chain = _attr_chain(node.func)
        name = _call_name(node)
        module = chain.rsplit(".", 1)[0] if "." in chain else ""
        allowed_module = module in {
            "subprocess",
            "os",
            "asyncio",
            "asyncio.subprocess",
        } or module.endswith(".subprocess")

        if name == "system" and chain in {"os.system", "subprocess.system"}:
            issues.append(
                GuardIssue(
                    "PATH_OS_SYSTEM",
                    filename,
                    node.lineno,
                    "禁止 os.system，改用参数列表 + 绝对路径",
                )
            )
            continue

        if name == "which" and module.endswith("shutil") and node.args:
            strings = _literal_strings(node.args[0], env)
            hits = [s for s in strings if s.strip().lower() in BANNED_TOOLS]
            if hits:
                issues.append(
                    GuardIssue(
                        "PATH_WHICH_BANNED",
                        filename,
                        node.lineno,
                        f"禁止通过 PATH 查找受管工具：{hits[0]!r}",
                    )
                )

        if name in SUBPROCESS_FUNCS and allowed_module:
            if name == "create_subprocess_shell":
                issues.append(
                    GuardIssue(
                        "PATH_SHELL_TRUE",
                        filename,
                        node.lineno,
                        "禁止 asyncio.create_subprocess_shell（隐式 shell）",
                    )
                )
            for kw in node.keywords:
                if kw.arg == "shell" and _shell_value_enabled(kw.value):
                    issues.append(
                        GuardIssue(
                            "PATH_SHELL_TRUE",
                            filename,
                            node.lineno,
                            "禁止 subprocess/asyncio shell=True/shell=1",
                        )
                    )
            if not node.args:
                continue
            first = node.args[0]
            command_expr = _command_head_expr(first)
            strings = _literal_strings(command_expr, env)
            is_plain_string_command = not isinstance(first, (ast.List, ast.Tuple))
            bare, string_cmd = _first_token_predicates(strings)
            if bare:
                issues.append(
                    GuardIssue(
                        "PATH_BARE_TOOL",
                        filename,
                        node.lineno,
                        f"裸工具名调用：{bare[0]!r}",
                    )
                )
            elif string_cmd and is_plain_string_command:
                issues.append(
                    GuardIssue(
                        "PATH_STRING_COMMAND",
                        filename,
                        node.lineno,
                        f"字符串命令走 PATH：{string_cmd[0][:60]!r}",
                    )
                )
            elif isinstance(command_expr, ast.Constant) and isinstance(command_expr.value, str):
                # 字符串不是绝对路径也没有空格，例如 "cmd" 已由上面命中；其余如
                # "tool" 同样应走显式路径，这里只记录不以盘符/斜杠开头的情况
                text = command_expr.value.strip()
                if text and not (len(text) >= 2 and text[1] == ":" or text.startswith(("/", "\\"))):
                    issues.append(
                        GuardIssue(
                            "PATH_BARE_TOOL",
                            filename,
                            node.lineno,
                            f"subprocess 使用非绝对路径命令：{text!r}",
                        )
                    )
    return issues


# ---------------------------------------------------------------------------
# AutoText
# ---------------------------------------------------------------------------
_SAFE_QT_WRAPPERS = {"escape_qt_text", "_html_escape", "escaped_next_step", "escape"}
_MSGBOX_STATIC_METHODS = {"information", "warning", "critical", "question"}


def _is_constant_scalar(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(
        node.value, (str, int, float, bool, type(None))
    )


def _is_safe_autotext_expr(node: Optional[ast.AST]) -> bool:
    """判断表达式是否已经适合进入 Qt AutoText（字面量或显式转义后）。"""
    if node is None:
        return True
    if _is_constant_scalar(node):
        return True
    if isinstance(node, ast.Call):
        name = _call_name(node) or _attr_chain(node.func)
        last = name.rsplit(".", 1)[-1]
        if last in _SAFE_QT_WRAPPERS:
            return True
        if last in {"tr", "translate_text"}:
            if (
                not node.args
                or not isinstance(node.args[0], ast.Constant)
                or not isinstance(node.args[0].value, str)
            ):
                return False
            return all(_is_constant_scalar(arg) for arg in node.args[1:]) and all(
                _is_constant_scalar(kw.value) for kw in node.keywords
            )
        if last == "with_next_step":
            return (
                bool(node.args)
                and _is_safe_autotext_expr(node.args[0])
                and all(_is_constant_scalar(arg) for arg in node.args[1:])
                and all(_is_constant_scalar(kw.value) for kw in node.keywords)
            )
        return False
    if isinstance(node, ast.BinOp):
        return _is_safe_autotext_expr(node.left) and _is_safe_autotext_expr(node.right)
    if isinstance(node, ast.IfExp):
        return _is_safe_autotext_expr(node.body) and _is_safe_autotext_expr(node.orelse)
    if isinstance(node, ast.BoolOp):
        return all(_is_safe_autotext_expr(value) for value in node.values)
    if isinstance(node, ast.JoinedStr):
        return all(
            isinstance(value, ast.Constant)
            or (isinstance(value, ast.FormattedValue) and _is_constant_scalar(value.value))
            for value in node.values
        )
    return False


def _is_safe_richtext_expr(node: Optional[ast.AST]) -> bool:
    """显式 RichText 的动态内容必须逐段转义，不能把未转义外部文本拼入 HTML。"""
    if node is None:
        return True
    if _is_constant_scalar(node):
        return True
    if isinstance(node, ast.Call):
        last = (_attr_chain(node.func) or _call_name(node)).rsplit(".", 1)[-1]
        if last in {"escape", "escape_qt_text", "_html_escape", "escaped_next_step"}:
            return True
        if last in {"tr", "translate_text"}:
            return (
                bool(node.args)
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and all(_is_constant_scalar(arg) for arg in node.args[1:])
                and all(_is_constant_scalar(kw.value) for kw in node.keywords)
            )
        return False
    if isinstance(node, ast.BinOp):
        return _is_safe_richtext_expr(node.left) and _is_safe_richtext_expr(node.right)
    if isinstance(node, ast.IfExp):
        return _is_safe_richtext_expr(node.body) and _is_safe_richtext_expr(node.orelse)
    if isinstance(node, ast.BoolOp):
        return all(_is_safe_richtext_expr(value) for value in node.values)
    if isinstance(node, ast.JoinedStr):
        for value in node.values:
            if isinstance(value, ast.Constant):
                continue
            if isinstance(value, ast.FormattedValue):
                if _is_constant_scalar(value.value) or _is_safe_richtext_expr(value.value):
                    continue
                return False
            return False
        return True
    return False


def scan_autotext(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("AUTOTEXT_SYNTAX", filename, exc.lineno or 0, str(exc))]
    issues: List[GuardIssue] = []

    assigned_label_calls: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if value is not None and isinstance(value, ast.Call) and _call_name(value) == "QLabel":
                assigned_label_calls.add(id(value))

    for unit in _function_units(tree):
        labels: Set[str] = set()
        dynamic_labels: Dict[str, int] = {}
        plain_labels: Set[str] = set()
        rich_labels: Set[str] = set()

        for node in ast.walk(unit):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                value = node.value
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if (
                    value is not None
                    and isinstance(value, ast.Call)
                    and _call_name(value) == "QLabel"
                ):
                    first = value.args[0] if value.args else None
                    dynamic = first is not None and not (
                        isinstance(first, ast.Constant) and isinstance(first.value, str)
                    )
                    for target in targets:
                        name = _target_root(target)
                        if not name:
                            continue
                        labels.add(name)
                        if dynamic:
                            dynamic_labels.setdefault(name, value.lineno)
                # 常见变体：文本来自局部变量、返回值或表达式
                if (
                    value is not None
                    and isinstance(value, ast.Call)
                    and _call_name(value) == "QLabel"
                ):
                    continue
            if isinstance(node, ast.Call):
                call_name = _call_name(node)
                last = call_name.rsplit(".", 1)[-1] if isinstance(call_name, str) else ""
                if call_name == "QLabel" and node.args and id(node) not in assigned_label_calls:
                    first = node.args[0]
                    if not _is_safe_autotext_expr(first):
                        issues.append(
                            GuardIssue(
                                "AUTOTEXT_DYNAMIC_CONSTRUCTOR",
                                filename,
                                node.lineno,
                                "动态 QLabel 构造未先赋给可追踪变量并 setTextFormat(Qt.PlainText)",
                            )
                        )
                if last == "setToolTip" and node.args:
                    arg = node.args[1] if len(node.args) == 2 else node.args[0]
                    if not _is_safe_autotext_expr(arg):
                        issues.append(
                            GuardIssue(
                                "AUTOTEXT_DYNAMIC_TOOLTIP",
                                filename,
                                node.lineno,
                                "动态 tooltip 未用 escape_qt_text 转义",
                            )
                        )
                if (
                    last in {"setInformativeText", "setDetailedText"}
                    and node.args
                    and not _is_safe_autotext_expr(node.args[0])
                ):
                    issues.append(
                        GuardIssue(
                            "AUTOTEXT_DYNAMIC_MSGBOX_TEXT",
                            filename,
                            node.lineno,
                            "动态消息框文本未显式转义或 PlainText",
                        )
                    )
            if isinstance(node, ast.Call):
                full_name = _attr_chain(node.func) or _call_name(node)
                if full_name in {f"QMessageBox.{method}" for method in _MSGBOX_STATIC_METHODS}:
                    for idx in (1, 2):
                        if len(node.args) > idx and not _is_safe_autotext_expr(node.args[idx]):
                            issues.append(
                                GuardIssue(
                                    "AUTOTEXT_DYNAMIC_MSGBOX",
                                    filename,
                                    node.lineno,
                                    "QMessageBox 动态标题/正文未用 escape_qt_text 转义",
                                )
                            )
                            break
                if full_name == "QMessageBox" and len(node.args) >= 3:
                    for idx in (1, 2):
                        if not _is_safe_autotext_expr(node.args[idx]):
                            issues.append(
                                GuardIssue(
                                    "AUTOTEXT_DYNAMIC_CONSTRUCTOR",
                                    filename,
                                    node.lineno,
                                    "QMessageBox 构造参数含动态富文本字段，请显式转义或使用 setTextFormat(Qt.PlainText)",
                                )
                            )
                            break

        for node in ast.walk(unit):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            receiver = _attr_chain(node.func.value)
            method = node.func.attr
            if method == "setTextFormat" and node.args:
                arg_text = ast.unparse(node.args[0])
                if "AutoText" in arg_text:
                    issues.append(
                        GuardIssue(
                            "AUTOTEXT_EXPLICIT",
                            filename,
                            node.lineno,
                            f"{receiver} 显式使用 Qt.AutoText，外部/动态文本必须 Qt.PlainText",
                        )
                    )
                elif "PlainText" in arg_text:
                    plain_labels.add(receiver)
                elif "RichText" in arg_text:
                    rich_labels.add(receiver)
            elif method == "setText" and node.args:
                is_static = isinstance(node.args[0], ast.Constant) and isinstance(
                    node.args[0].value, str
                )
                if not is_static and receiver in labels:
                    dynamic_labels.setdefault(receiver, node.lineno)

        for label, line in sorted(dynamic_labels.items(), key=lambda kv: kv[1]):
            # 显式 RichText 是调用方有意使用富文本，仍需逐段转义动态内容
            if label not in plain_labels and label not in rich_labels:
                issues.append(
                    GuardIssue(
                        "AUTOTEXT_DYNAMIC_QLABEL",
                        filename,
                        line,
                        f"{label} 动态文本未显式 setTextFormat(Qt.PlainText)",
                    )
                )

        for node in ast.walk(unit):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr != "setText" or not node.args:
                continue
            receiver = _attr_chain(node.func.value)
            if receiver not in rich_labels:
                continue
            if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                continue
            if not _is_safe_richtext_expr(node.args[0]):
                issues.append(
                    GuardIssue(
                        "AUTOTEXT_DYNAMIC_RICHTEXT",
                        filename,
                        node.lineno,
                        f"{receiver} 显式 RichText 拼入未转义动态内容，请用 html.escape / escape_qt_text",
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
def _is_file_read_expr(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call):
            continue
        name = _call_name(sub)
        if name in {"read_text", "read_bytes"}:
            return True
        if name == "read" and isinstance(sub.func, ast.Attribute):
            owner = sub.func.value
            # path.open(...).read() / open(...).read()
            for inner in ast.walk(owner):
                if isinstance(inner, ast.Call) and _call_name(inner) == "open":
                    return True
        if name == "open":
            return True
    return False


def scan_unbounded_json(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("JSON_SYNTAX", filename, exc.lineno or 0, str(exc))]
    issues: List[GuardIssue] = []

    for unit in _function_units(tree):
        tainted: Set[str] = set()
        for _ in range(3):
            changed = False
            for node in ast.walk(unit):
                if isinstance(node, ast.Assign):
                    if (
                        _is_file_read_expr(node.value)
                        or (isinstance(node.value, ast.Name) and node.value.id in tainted)
                        or any(
                            isinstance(sub, ast.Name) and sub.id in tainted
                            for sub in ast.walk(node.value)
                        )
                    ):
                        for target in node.targets:
                            name = _target_root(target)
                            if name and name not in tainted:
                                tainted.add(name)
                                changed = True
                elif (
                    isinstance(node, ast.AnnAssign)
                    and node.value is not None
                    and (
                        _is_file_read_expr(node.value)
                        or (isinstance(node.value, ast.Name) and node.value.id in tainted)
                        or any(
                            isinstance(sub, ast.Name) and sub.id in tainted
                            for sub in ast.walk(node.value)
                        )
                    )
                ):
                    name = _target_root(node.target)
                    if name and name not in tainted:
                        tainted.add(name)
                        changed = True
            if not changed:
                break

        for node in ast.walk(unit):
            if not isinstance(node, ast.Call) or _call_name(node) not in {"load", "loads"}:
                continue
            func = node.func
            if not (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "json"
            ):
                continue
            if func.attr == "load":
                issues.append(
                    GuardIssue(
                        "JSON_LOAD_FILE",
                        filename,
                        node.lineno,
                        "禁止 json.load(文件句柄)，改用 safe_json.load_json_file",
                    )
                )
                continue
            if not node.args:
                continue
            arg = node.args[0]
            direct = _is_file_read_expr(arg)
            indirect = any(isinstance(sub, ast.Name) and sub.id in tainted for sub in ast.walk(arg))
            if direct or indirect:
                issues.append(
                    GuardIssue(
                        "JSON_UNBOUNDED_LOAD",
                        filename,
                        node.lineno,
                        "读取文件后直接 json.loads，改用 safe_json.load_json_file / parse_json_text",
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# 文件写入跟随链接
# ---------------------------------------------------------------------------
WRITE_METHODS = {"write_text", "write_bytes", "copy2", "copy", "copyfile", "move"}


def _mode_is_write(node: Optional[ast.AST]) -> bool:
    if node is None:
        return False
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return any(ch in node.value for ch in "wax+")
    # 变量模式无法确认，按写处理（保守）
    return True


def scan_following_writes(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("WRITE_SYNTAX", filename, exc.lineno or 0, str(exc))]
    issues: List[GuardIssue] = []
    no_follow_names: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if value is not None and "O_NOFOLLOW" in ast.unparse(value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    name = _target_root(target)
                    if name:
                        no_follow_names.add(name)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        chain = _attr_chain(node.func)
        name = _call_name(node)
        if name == "open" and chain == "os.open":
            text = ast.unparse(node)
            names = {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}
            if "O_NOFOLLOW" not in text and not (names & no_follow_names):
                issues.append(
                    GuardIssue(
                        "WRITE_OS_OPEN_NO_NOFOLLOW",
                        filename,
                        node.lineno,
                        "敏感模块 os.open 写入缺少 O_NOFOLLOW",
                    )
                )
            continue
        if name in WRITE_METHODS and isinstance(node.func, ast.Attribute):
            issues.append(
                GuardIssue(
                    "WRITE_DIRECT_PATH",
                    filename,
                    node.lineno,
                    f"敏感模块直接使用 .{name}，应走临时文件 + os.replace 或链接安全写入",
                )
            )
        elif name == "open" and chain in {"open", "io.open"}:
            mode = (
                node.args[1]
                if len(node.args) > 1
                else next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
            )
            if _mode_is_write(mode):
                issues.append(
                    GuardIssue(
                        "WRITE_OPEN_FOLLOW",
                        filename,
                        node.lineno,
                        "敏感模块直接 open(..., 写模式) 会跟随符号链接/重解析点",
                    )
                )
        elif (
            name == "open"
            and isinstance(node.func, ast.Attribute)
            and chain.startswith("self.") is False
        ):
            # Path.open(mode)
            mode = (
                node.args[0]
                if node.args
                else next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
            )
            if chain.endswith(".open") and _mode_is_write(mode):
                issues.append(
                    GuardIssue(
                        "WRITE_PATH_OPEN_FOLLOW",
                        filename,
                        node.lineno,
                        f"{chain}(写模式) 会跟随符号链接/重解析点",
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# resolve() + 原子替换 / 写盘（L-4）
# ---------------------------------------------------------------------------
def _contains_resolve(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr in {"resolve", "absolute"}
        ):
            return True
    return False


def scan_resolved_writes(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    """禁止先 Path.resolve() 再作为写入 / os.replace 目标。

    resolve() 会跟随符号链接 / 重解析点，把目标变成真实路径后再替换，
    会绕过无跟随校验；改用 safe_fs.absolute_local_path / ensure_plain_dir。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("RESOLVE_SYNTAX", filename, exc.lineno or 0, str(exc))]
    resolved_names: Set[str] = set()
    for _ in range(3):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                value = node.value
                if value is None:
                    continue
                is_resolved = _contains_resolve(value) or any(
                    isinstance(sub, ast.Name) and sub.id in resolved_names
                    for sub in ast.walk(value)
                )
                if not is_resolved:
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    name = _target_root(target)
                    if name and name not in resolved_names:
                        resolved_names.add(name)
                        changed = True
        if not changed:
            break

    def _is_resolved(expr: ast.AST) -> bool:
        if _contains_resolve(expr):
            return True
        return any(isinstance(sub, ast.Name) and sub.id in resolved_names for sub in ast.walk(expr))

    issues: List[GuardIssue] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        chain = _attr_chain(node.func)
        name = _call_name(node)
        if chain in {"os.replace", "os.rename"}:
            bad = next((arg for arg in node.args if _is_resolved(arg)), None)
            if bad is not None:
                issues.append(
                    GuardIssue(
                        "WRITE_RESOLVE_REPLACE",
                        filename,
                        node.lineno,
                        f"{chain} 目标来自 resolve()，会跟随符号链接 / 重解析点",
                    )
                )
        elif (
            name in {"write_text", "write_bytes", "open"}
            and isinstance(node.func, ast.Attribute)
            and _is_resolved(node.func.value)
        ):
            issues.append(
                GuardIssue(
                    "WRITE_RESOLVE_TARGET",
                    filename,
                    node.lineno,
                    f"{name} 目标来自 resolve()，改用 safe_fs 无跟随写入",
                )
            )
    return issues


def _write_target_exprs(call: ast.Call) -> List[ast.AST]:
    chain = _attr_chain(call.func)
    name = _call_name(call)
    if chain in {"os.replace", "os.rename"}:
        return list(call.args[1:2])
    if chain in {"shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.move"}:
        return list(call.args[1:2])
    if name == "open" and chain in {"open", "io.open"}:
        mode = (
            call.args[1]
            if len(call.args) > 1
            else next((kw.value for kw in call.keywords if kw.arg == "mode"), None)
        )
        return list(call.args[:1]) if _mode_is_write(mode) else []
    if isinstance(call.func, ast.Attribute) and name in {"write_text", "write_bytes"}:
        return [call.func.value]
    if isinstance(call.func, ast.Attribute) and name == "open" and chain.endswith(".open"):
        mode = (
            call.args[0]
            if call.args
            else next((kw.value for kw in call.keywords if kw.arg == "mode"), None)
        )
        return [call.func.value] if _mode_is_write(mode) else []
    if chain.startswith(("safe_fs.", "key_guard.", "winpath.")) and name in {
        "write_new_atomic_no_follow",
        "ensure_plain_dir",
        "ensure_private_dir",
        "write_private_bytes",
        "write_private_text",
    }:
        return list(call.args[:1])
    return []


def _unresolvable_path_expr(expr: ast.AST) -> bool:
    text = ast.unparse(expr)
    if "os.environ" in text or "getenv(" in text or "environ.get" in text:
        return True
    for match in re.findall(r"['\"]([^'\"]*)['\"]", text):
        if match.startswith(("\\\\", "//", "\\\\?\\", "\\\\.\\")):
            return True
        if ":" in match:
            if len(match) >= 2 and match[1] == ":":
                rest = match[2:]
                if not rest.startswith("\\") or ":" in rest:
                    return True
            else:
                return True
    return False


def scan_unresolvable_writes(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    """禁止把环境变量派生、UNC/设备/ADS/相对字面量写入目标传入写操作。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("UNRESOLVABLE_SYNTAX", filename, exc.lineno or 0, str(exc))]
    tainted: Set[str] = set()
    for _ in range(3):
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                value = node.value
                if value is None:
                    continue
                bad = _unresolvable_path_expr(value) or any(
                    isinstance(sub, ast.Name) and sub.id in tainted for sub in ast.walk(value)
                )
                if not bad:
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    name = _target_root(target)
                    if name and name not in tainted:
                        tainted.add(name)
                        changed = True
        if not changed:
            break
    issues: List[GuardIssue] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for expr_target in _write_target_exprs(node):
            uses_tainted = any(
                isinstance(sub, ast.Name) and sub.id in tainted for sub in ast.walk(expr_target)
            )
            if uses_tainted or _unresolvable_path_expr(expr_target):
                issues.append(
                    GuardIssue(
                        "WRITE_UNRESOLVABLE_PATH",
                        filename,
                        node.lineno,
                        "写入目标来自环境变量或非本地绝对路径字面量，无法保证不跟随链接 / 不访问远程",
                    )
                )
                break
    return issues


# ---------------------------------------------------------------------------
# 破坏性 sink（AP135 / L-1）
# ---------------------------------------------------------------------------
DESTRUCTIVE_FUNCS = {"unlink", "remove", "rmtree", "rename", "rmdir", "removedirs"}


def _destructive_target_exprs(call: ast.Call) -> List[ast.AST]:
    chain = _attr_chain(call.func)
    name = _call_name(call)
    if chain in {
        "os.unlink",
        "os.remove",
        "os.rmdir",
        "os.removedirs",
        "shutil.rmtree",
    }:
        return list(call.args[:1])
    if chain in {"os.rename", "os.renames", "shutil.move"}:
        return list(call.args[:2])
    if isinstance(call.func, ast.Attribute) and name in {"unlink", "rmdir"}:
        if isinstance(call.func.value, ast.Name) and call.func.value.id in {"os", "shutil"}:
            return []
        return [call.func.value]
    return []


def scan_destructive_paths(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    """破坏性删除/重命名目标不得来自环境变量、非本地路径或 resolve()。"""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("DESTRUCTIVE_SYNTAX", filename, exc.lineno or 0, str(exc))]
    consts = _collect_constant_strings(tree)
    issues: List[GuardIssue] = []
    for unit in _function_units(tree):
        env_aliases: Set[str] = set()
        for _ in range(3):
            changed_alias = False
            for node in ast.walk(unit):
                alias_value: Optional[ast.AST] = None
                alias_targets: List[ast.AST] = []
                if isinstance(node, ast.Assign):
                    alias_value = node.value
                    alias_targets = list(node.targets)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    alias_value = node.value
                    alias_targets = [node.target]
                if alias_value is None:
                    continue
                if _is_environ_alias_expr(alias_value) or (
                    isinstance(alias_value, ast.Name) and alias_value.id in env_aliases
                ):
                    for target in alias_targets:
                        name = _target_root(target)
                        if name and name not in env_aliases:
                            env_aliases.add(name)
                            changed_alias = True
            if not changed_alias:
                break
        tainted: Set[str] = set()
        for _ in range(4):
            changed = False
            for node in ast.walk(unit):
                value: Optional[ast.AST] = None
                targets: List[ast.AST] = []
                if isinstance(node, ast.Assign):
                    value = node.value
                    targets = list(node.targets)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    value = node.value
                    targets = [node.target]
                if value is None:
                    continue
                bad = (
                    _unresolvable_path_expr(value)
                    or _contains_resolve(value)
                    or _expr_has_env_root(value, tainted, env_aliases, consts)
                    or any(
                        isinstance(sub, ast.Name) and sub.id in tainted for sub in ast.walk(value)
                    )
                )
                if not bad:
                    continue
                for target in targets:
                    name = _target_root(target)
                    if name and name not in tainted:
                        tainted.add(name)
                        changed = True
            if not changed:
                break
        seen_call_lines: Set[int] = set()
        for node in ast.walk(unit):
            if not isinstance(node, ast.Call):
                continue
            if _call_name(node) not in DESTRUCTIVE_FUNCS:
                continue
            exprs = _destructive_target_exprs(node)
            if not exprs:
                continue
            unsafe = False
            for expr in exprs:
                if (
                    _unresolvable_path_expr(expr)
                    or _contains_resolve(expr)
                    or _expr_has_env_root(expr, tainted, env_aliases, consts)
                    or any(
                        isinstance(sub, ast.Name) and sub.id in tainted for sub in ast.walk(expr)
                    )
                ):
                    unsafe = True
                    break
            if unsafe and node.lineno not in seen_call_lines:
                seen_call_lines.add(node.lineno)
                issues.append(
                    GuardIssue(
                        "DESTRUCTIVE_UNSAFE_TARGET",
                        filename,
                        node.lineno,
                        "破坏性删除/重命名目标来自环境变量、非本地路径或 resolve()，请改用 safe_fs 校验后的本地路径",
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# PowerShell 脚本：裸工具 / PATH 优先解析签名工具
# ---------------------------------------------------------------------------
_PS_MANAGED = r"(?:icacls|schtasks|signtool|powershell|cmd|nvidia-smi)"
_PS_BARE_TOOL = re.compile(r"(?i)&\s*" + _PS_MANAGED + r"(?:\.exe)?\b")
_PS_BARE_COMMAND = re.compile(r"(?i)(?<![\w\\/.-])" + _PS_MANAGED + r"(?:\.exe)?\b")
_PS_GET_COMMAND = re.compile(r"(?i)Get-Command\s+(?:-Name\s+)?['\"]?([A-Za-z0-9_.-]+)")
_PS_START_PROCESS = re.compile(r"(?i)Start-Process\b")
_PS_START_FILEPATH = re.compile(
    r"(?i)-FilePath\s+(?:'([^']*)'|\"([^\"]*)\"|(\$[A-Za-z_]\w*)|([^\s]+))"
)
_PS_VAR_AMP = re.compile(r"(?i)&\s*\$([A-Za-z_]\w*)")
_PS_ASSIGN = re.compile(r"(?m)^\s*\$([A-Za-z_]\w*)\s*=\s*(.+?)\s*$")
_PS_CMD_SLASH_C = re.compile(r"(?i)(?<![\w\\/.-])cmd(?:\.exe)?\b[^\r\n]*?\s/c\b")


def _strip_script_comments(source: str, is_batch: bool) -> str:
    """保留行号的去注释；PowerShell 处理 <# #> 与 #，批处理处理 rem / ::。"""
    if is_batch:
        batch_out: List[str] = []
        for line in source.splitlines(keepends=True):
            stripped = line.lstrip()
            if stripped.lower().startswith(("rem ", "rem\t", "::")):
                batch_out.append("\n" if line.endswith("\n") else "")
            else:
                batch_out.append(line)
        return "".join(batch_out)
    out: List[str] = []
    i = 0
    n = len(source)
    in_block = False
    quote = ""
    while i < n:
        ch = source[i]
        if in_block:
            if ch == "\n":
                out.append(ch)
            elif ch == "#" and i + 1 < n and source[i + 1] == ">":
                in_block = False
                i += 2
                continue
            i += 1
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                if i + 1 < n and source[i + 1] == quote:
                    out.append(source[i + 1])
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "<" and i + 1 < n and source[i + 1] == "#":
            in_block = True
            i += 2
            continue
        if ch == "#":
            while i < n and source[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _ps_trusted_assignments(cleaned: str) -> Tuple[Set[str], Set[str]]:
    """返回 (受信工具变量, 可疑受管工具变量)。"""
    trusted: Set[str] = set()
    untrusted: Set[str] = set()
    for match in _PS_ASSIGN.finditer(cleaned):
        name = match.group(1)
        value = match.group(2)
        lower = value.lower()
        if not re.search(_PS_MANAGED, lower):
            continue
        name_lower = name.lower()
        if (
            "resolve-" in lower
            or "trusted" in lower
            or "getfolderpath" in lower
            or name_lower.startswith("trusted")
            or "trusted_system_tool" in lower
            or "trusted_powershell_path" in lower
        ):
            trusted.add(name)
        else:
            untrusted.add(name)
    return trusted, untrusted


def scan_script_tools(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    """扫描 PowerShell / cmd / bat 的裸工具、间接调用与 PATH 优先解析。

    AP135：识别 `& $icacls` 变量间接调用、Start-Process、`cmd /c`、
    任意受管工具 / python 的 Get-Command，并覆盖 installer/ 与 .cmd/.bat。
    """
    is_batch = filename.lower().endswith((".cmd", ".bat"))
    cleaned = _strip_script_comments(source, is_batch)
    trusted_vars, untrusted_vars = _ps_trusted_assignments(cleaned)
    issues: List[GuardIssue] = []
    lines = cleaned.splitlines()

    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        if _PS_BARE_TOOL.search(line) or (
            is_batch
            and not re.search(r"(?i)(?:[A-Za-z]:[\\/]|\\(?:System32|Windows)[\\/])", line)
            and _PS_BARE_COMMAND.search(line)
        ):
            issues.append(
                GuardIssue(
                    "SCRIPT_BARE_TOOL",
                    filename,
                    lineno,
                    "脚本裸调用 icacls / schtasks / signtool / powershell / cmd，应使用受信绝对路径",
                )
            )
        for match in _PS_VAR_AMP.finditer(line):
            var = match.group(1)
            lower = var.lower()
            if var in trusted_vars:
                continue
            if var in untrusted_vars or any(
                tool in lower
                for tool in ("icacls", "schtasks", "signtool", "powershell", "cmd", "nvidia")
            ):
                issues.append(
                    GuardIssue(
                        "SCRIPT_VARIABLE_TOOL",
                        filename,
                        lineno,
                        f"脚本通过未受信变量 ${var} 间接调用受管工具，应使用 Resolve-TrustedSysTool 等受信解析器",
                    )
                )
        for match in _PS_GET_COMMAND.finditer(line):
            target = match.group(1).lower()
            if target == "get-filehash":
                continue
            if (
                target in BANNED_TOOLS
                or target
                in {
                    "python",
                    "pythonw",
                    "py",
                    "pip",
                    "pip3",
                }
                or target
                not in {
                    "get-command",
                    "get-item",
                    "get-filehash",
                }
            ):
                rule = (
                    "SCRIPT_SIGNTOOL_PATH_FIRST"
                    if "signtool" in target
                    else "SCRIPT_GET_COMMAND_PATH"
                )
                issues.append(
                    GuardIssue(
                        rule,
                        filename,
                        lineno,
                        f"禁止用 Get-Command 从 PATH 解析命令：{match.group(1)!r}",
                    )
                )
        if _PS_START_PROCESS.search(line):
            file_match = _PS_START_FILEPATH.search(line)
            if not file_match:
                # 同一行没有 -FilePath 时，向后查看少量续行
                lookahead = " ".join(lines[lineno - 1 : lineno + 3])
                file_match = _PS_START_FILEPATH.search(lookahead)
            if file_match:
                literal = file_match.group(1) or file_match.group(2) or ""
                var = (file_match.group(3) or "").lstrip("$")
                raw = literal or var
                low = raw.lower().strip()
                is_bare = bool(literal) and not re.match(
                    r"^(?:[A-Za-z]:[\\/]|\\\\|/|\$env:|%[A-Za-z_]+%)", raw
                )
                if is_bare and (
                    any(
                        tool in low
                        for tool in (
                            "icacls",
                            "schtasks",
                            "signtool",
                            "powershell",
                            "cmd",
                            "nvidia",
                        )
                    )
                ):
                    issues.append(
                        GuardIssue(
                            "SCRIPT_START_PROCESS_BARE",
                            filename,
                            lineno,
                            f"Start-Process 使用裸工具名：{literal!r}",
                        )
                    )
                if (
                    var
                    and (
                        var in untrusted_vars
                        or any(
                            tool in low
                            for tool in (
                                "icacls",
                                "schtasks",
                                "signtool",
                                "powershell",
                                "cmd",
                                "nvidia",
                            )
                        )
                    )
                    and var not in trusted_vars
                ):
                    issues.append(
                        GuardIssue(
                            "SCRIPT_START_PROCESS_VARIABLE",
                            filename,
                            lineno,
                            f"Start-Process 通过未受信变量 ${var} 启动受管工具",
                        )
                    )
        if _PS_CMD_SLASH_C.search(line):
            issues.append(
                GuardIssue(
                    "SCRIPT_CMD_SHELL",
                    filename,
                    lineno,
                    "禁止 cmd /c 间接调用；改用受信绝对路径 + 参数列表",
                )
            )
    return issues


# ---------------------------------------------------------------------------
# 环境变量根未校验（AP109）
# ---------------------------------------------------------------------------
ROOT_ENV_NAMES = {
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "WINDIR",
    "SYSTEMROOT",
    "USERPROFILE",
    "HOME",
    "SYSTEMDRIVE",
    "RAMC_DATA_DIR",
    "RAMC_POLICY_FILE",
}

_ENV_ROOT_SANITIZERS = {
    "absolute_local_path",
    "_validated_env_root",
    "_env_path",
    "_safe_abspath",
    "known_folder_path",
}

_PATH_SINK_FUNCS = {
    "Path",
    "PurePath",
    "WindowsPath",
    "join",
    "abspath",
    "normpath",
    "realpath",
    "expandvars",
    "expanduser",
    "isdir",
    "isfile",
    "exists",
    "lexists",
    "scandir",
    "listdir",
    "stat",
    "lstat",
    "mkdir",
    "makedirs",
    "walk",
    "open",
}

_PATH_SINK_METHODS = {
    "is_dir",
    "is_file",
    "exists",
    "is_symlink",
    "iterdir",
    "glob",
    "rglob",
    "mkdir",
    "open",
    "read_text",
    "read_bytes",
    "write_text",
    "write_bytes",
    "stat",
    "lstat",
}


def _env_key_matches(key: ast.AST, consts: Optional[Dict[str, List[str]]] = None) -> bool:
    """环境变量键是否属于受管根路径；无法静态解析的键按保守处理。"""
    texts: List[str] = []
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        texts = [key.value]
    elif isinstance(key, ast.Name) and consts is not None:
        texts = list(consts.get(key.id, []))
    elif isinstance(key, ast.Attribute) and consts is not None:
        texts = list(consts.get(_target_root(key), []))
    elif key is None:
        return True
    else:
        # 循环变量 / 表达式键无法证明安全，保守视为可能读到根路径
        return True
    return any(text.upper() in ROOT_ENV_NAMES for text in texts)


def _is_environ_alias_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute) and _attr_chain(node) in {"os.environ", "environ"}:
        return True
    if isinstance(node, ast.Call):
        chain = _attr_chain(node.func)
        if chain in {"os.environ.copy", "environ.copy"}:
            return True
        if _call_name(node) == "dict" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Attribute) and _attr_chain(arg) in {"os.environ", "environ"}:
                return True
    return False


def _env_root_reference(
    node: ast.AST,
    env_aliases: Optional[Set[str]] = None,
    consts: Optional[Dict[str, List[str]]] = None,
) -> bool:
    """表达式是否直接读取受管根路径环境变量（含 env.copy()/dict(os.environ) 别名）。"""
    aliases = env_aliases or set()
    if isinstance(node, ast.Call):
        chain = _attr_chain(node.func)
        if chain in {"os.environ.get", "environ.get", "os.getenv", "getenv"} and node.args:
            return _env_key_matches(node.args[0], consts)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            receiver = _target_root(node.func.value)
            if receiver in aliases and node.args:
                return _env_key_matches(node.args[0], consts)
            if _is_environ_alias_expr(node.func.value) and node.args:
                return _env_key_matches(node.args[0], consts)
        return bool(_is_environ_alias_expr(node))
    if isinstance(node, ast.Subscript):
        key = node.slice
        if _attr_chain(node.value) in {"os.environ", "environ"}:
            return _env_key_matches(key, consts)
        receiver = _target_root(node.value)
        if receiver in aliases or _is_environ_alias_expr(node.value):
            return _env_key_matches(key, consts)
    return False


def _expr_has_env_root(
    node: ast.AST,
    tainted: Set[str],
    env_aliases: Optional[Set[str]] = None,
    consts: Optional[Dict[str, List[str]]] = None,
) -> bool:
    """表达式是否携带未校验的环境变量根；白名单校验函数包裹视为已净化。"""
    aliases = env_aliases or set()
    if isinstance(node, ast.Call):
        last = _call_name(node)
        if (
            last in _ENV_ROOT_SANITIZERS
            or _attr_chain(node.func).rsplit(".", 1)[-1] in _ENV_ROOT_SANITIZERS
        ):
            return False
        if _env_root_reference(node, aliases, consts):
            return True
        return any(_expr_has_env_root(arg, tainted, aliases, consts) for arg in node.args) or any(
            _expr_has_env_root(kw.value, tainted, aliases, consts) for kw in node.keywords
        )
    if isinstance(node, ast.Name):
        return node.id in tainted
    if isinstance(node, ast.Subscript):
        if _env_root_reference(node, aliases, consts):
            return True
        return _expr_has_env_root(node.value, tainted, aliases, consts) or _expr_has_env_root(
            node.slice, tainted, aliases, consts
        )
    if isinstance(node, ast.Attribute):
        return _expr_has_env_root(node.value, tainted, aliases, consts)
    if isinstance(node, ast.BinOp):
        return _expr_has_env_root(node.left, tainted, aliases, consts) or _expr_has_env_root(
            node.right, tainted, aliases, consts
        )
    if isinstance(node, ast.BoolOp):
        return any(_expr_has_env_root(value, tainted, aliases, consts) for value in node.values)
    if isinstance(node, ast.IfExp):
        return (
            _expr_has_env_root(node.body, tainted, aliases, consts)
            or _expr_has_env_root(node.orelse, tainted, aliases, consts)
            or _expr_has_env_root(node.test, tainted, aliases, consts)
        )
    if isinstance(node, ast.JoinedStr):
        return any(
            isinstance(part, ast.FormattedValue)
            and _expr_has_env_root(part.value, tainted, aliases, consts)
            for part in node.values
        )
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return any(_expr_has_env_root(elt, tainted, aliases, consts) for elt in node.elts)
    return False


def scan_env_roots(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    """禁止把 TEMP / APPDATA / PROGRAMDATA 等环境变量直接当作文件系统根。

    环境变量只能经 `safe_fs.absolute_local_path` / `_validated_env_root` 等
    白名单函数校验后再使用；Known Folder 优先，读取失败才回退到已校验值。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("ENV_SYNTAX", filename, exc.lineno or 0, str(exc))]
    issues: List[GuardIssue] = []
    seen_lines: Set[int] = set()
    consts = _collect_constant_strings(tree)
    for unit in _function_units(tree):
        env_aliases: Set[str] = set()
        for _ in range(3):
            changed_alias = False
            for node in ast.walk(unit):
                alias_value: Optional[ast.AST] = None
                alias_targets: List[ast.AST] = []
                if isinstance(node, ast.Assign):
                    alias_value = node.value
                    alias_targets = list(node.targets)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    alias_value = node.value
                    alias_targets = [node.target]
                if alias_value is None:
                    continue
                if _is_environ_alias_expr(alias_value) or (
                    isinstance(alias_value, ast.Name) and alias_value.id in env_aliases
                ):
                    for target in alias_targets:
                        name = _target_root(target)
                        if name and name not in env_aliases:
                            env_aliases.add(name)
                            changed_alias = True
            if not changed_alias:
                break
        tainted: Set[str] = set()
        for _ in range(3):
            changed = False
            for node in ast.walk(unit):
                value: Optional[ast.AST] = None
                targets: List[ast.AST] = []
                if isinstance(node, ast.Assign):
                    value = node.value
                    targets = list(node.targets)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    value = node.value
                    targets = [node.target]
                if value is None or not _expr_has_env_root(value, tainted, env_aliases, consts):
                    continue
                for target in targets:
                    name = _target_root(target)
                    if name and name not in tainted:
                        tainted.add(name)
                        changed = True
            if not changed:
                break

        for node in ast.walk(unit):
            if not isinstance(node, ast.Call):
                continue
            chain = _attr_chain(node.func)
            is_sink = chain in {
                "os.path.join",
                "os.path.abspath",
                "os.path.normpath",
                "os.path.realpath",
                "os.path.expandvars",
                "os.path.expanduser",
                "os.path.isdir",
                "os.path.isfile",
                "os.path.exists",
                "os.path.lexists",
                "os.scandir",
                "os.listdir",
                "os.stat",
                "os.lstat",
                "os.mkdir",
                "os.makedirs",
                "os.walk",
                "os.open",
                "Path",
                "PurePath",
                "WindowsPath",
                "io.open",
                "open",
            }
            receiver: Optional[ast.AST] = None
            if isinstance(node.func, ast.Attribute) and node.func.attr in _PATH_SINK_METHODS:
                receiver = node.func.value
                is_sink = True
            if not is_sink:
                continue
            args: List[ast.AST] = []
            args.extend(node.args)
            args.extend(kw.value for kw in node.keywords)
            if receiver is not None:
                args.append(receiver)
            if not any(_expr_has_env_root(arg, tainted, env_aliases, consts) for arg in args):
                continue
            if node.lineno not in seen_lines:
                seen_lines.add(node.lineno)
                issues.append(
                    GuardIssue(
                        "ENV_ROOT_UNVALIDATED",
                        filename,
                        node.lineno,
                        "环境变量根路径未经 safe_fs.absolute_local_path / _validated_env_root 校验",
                    )
                )
    return issues


# ---------------------------------------------------------------------------
# 权限错误吞没（AP109）
# ---------------------------------------------------------------------------
def _handler_swallows_permission(handler: ast.ExceptHandler, func_name: str) -> bool:
    """处理器是否把 PermissionError / OSError 静默当作不存在。"""
    type_text = ast.unparse(handler.type) if handler.type is not None else ""
    catches_permission = handler.type is None or any(
        token in type_text for token in ("OSError", "PermissionError", "Exception")
    )
    if not catches_permission:
        return False
    if not handler.body:
        return False
    for stmt in handler.body:
        if isinstance(stmt, (ast.Raise, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr)):
            if isinstance(stmt, ast.Raise):
                return False
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                # 日志 / 报告调用说明不是静默吞没
                return False
            if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                return False
        elif isinstance(stmt, ast.Pass):
            continue
        elif isinstance(stmt, ast.Return):
            value = stmt.value
            if value is None or (isinstance(value, ast.Constant) and value.value in (None, "")):
                continue
            if isinstance(value, (ast.List, ast.Set, ast.Tuple)) and not value.elts:
                continue
            if isinstance(value, ast.Dict) and not value.keys:
                continue
            if isinstance(value, ast.Constant) and value.value is False:
                lowered = func_name.lower()
                # 仅针对“存在性 / 是否可用”命名的函数；is_plain_* 等可信校验
                # 返回 False 属于 fail-closed，不在此列。
                if "exists" in lowered or lowered.startswith(("has_", "present")):
                    continue
            return False
        else:
            return False
    return True


def scan_swallowed_permission(source: str, filename: str = "<memory>") -> List[GuardIssue]:
    """检测 `try: path.is_file()/exists() except OSError: pass/return None` 模式。

    AP135：支持同模块存在性辅助函数（跨方法）和 `check = os.path.exists` 别名。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [GuardIssue("PERM_SYNTAX", filename, exc.lineno or 0, str(exc))]
    issues: List[GuardIssue] = []
    exists_names = {"is_file", "is_dir", "exists", "is_symlink", "isfile", "isdir", "lexists"}
    helper_names: Set[str] = set()
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        returns_bool = any(isinstance(n, ast.Return) and n.value is not None for n in ast.walk(fn))
        if not returns_bool:
            continue
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Call) and _call_name(sub) in exists_names:
                helper_names.add(fn.name)
                break
    alias_names: Set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr in exists_names
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    alias_names.add(target.id)
    known_existence = exists_names | helper_names | alias_names
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for node in ast.walk(fn):
            if not isinstance(node, ast.Try):
                continue
            checks_existence = False
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and _call_name(sub) in known_existence:
                    checks_existence = True
                    break
            if not checks_existence:
                continue
            for handler in node.handlers:
                if _handler_swallows_permission(handler, fn.name):
                    issues.append(
                        GuardIssue(
                            "PERMISSION_SWALLOWED",
                            filename,
                            handler.lineno if hasattr(handler, "lineno") else node.lineno,
                            "路径存在性检查吞掉 PermissionError / OSError，会把无权限误判为不存在",
                        )
                    )
    return issues


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def iter_prod_py(root: Path = ROOT) -> Iterable[Path]:
    for base in ("app", "tools", "installer"):
        directory = root / base
        if directory.is_dir():
            yield from sorted(directory.rglob("*.py"))
    main_py = root / "main.py"
    if main_py.is_file():
        yield main_py


def scan_tree(root: Path = ROOT) -> List[GuardIssue]:
    issues: List[GuardIssue] = []
    sensitive = set(SENSITIVE_WRITE_MODULES)
    for path in iter_prod_py(root):
        rel = path.relative_to(root).as_posix()
        source = path.read_text(encoding="utf-8")
        issues.extend(scan_path_tools(source, rel))
        issues.extend(scan_env_roots(source, rel))
        issues.extend(scan_swallowed_permission(source, rel))
        issues.extend(scan_destructive_paths(source, rel))
        if rel.startswith("app/ui/"):
            issues.extend(scan_autotext(source, rel))
        issues.extend(scan_unbounded_json(source, rel))
        if rel in sensitive:
            issues.extend(scan_following_writes(source, rel))
            issues.extend(scan_resolved_writes(source, rel))
            issues.extend(scan_unresolvable_writes(source, rel))
    for base in ("tools", "installer"):
        directory = root / base
        if not directory.is_dir():
            continue
        for pattern in ("*.ps1", "*.cmd", "*.bat"):
            for script in sorted(directory.rglob(pattern)):
                rel = script.relative_to(root).as_posix()
                issues.extend(scan_script_tools(script.read_text(encoding="utf-8"), rel))
    for script in sorted(root.glob("*.cmd")) + sorted(root.glob("*.bat")):
        rel = script.relative_to(root).as_posix()
        issues.extend(scan_script_tools(script.read_text(encoding="utf-8"), rel))
    return issues
