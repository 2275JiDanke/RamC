"""静态护栏：app/ui 里不允许把 itemWidget() 取出的控件再塞回 setItemWidget。

v0.40.0 的崩溃根因：`removeItemWidget()` 会对旧 item widget 调 `deleteLater()`；
如果同一个对象被 `setItemWidget` 装回，真实事件循环把它析构后，视图的 editor 表里
仍留着悬空指针，下一次 `updateEditorGeometries → QWidget::show()` 直接 0xC0000005。

本文件用 AST 扫 `app/ui` 每个函数：只要某函数把 `x = ...itemWidget(...)` 的结果
（或它的下标 / 属性）又传回 `setItemWidget`，测试就失败；同时把 `setItemWidget`
的调用点锁在已知位置，出现新用法时需要来这里确认写法和补真事件循环测试。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Set

UI_DIR = Path(__file__).resolve().parents[1] / "app" / "ui"


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute):
            return func.attr
        if isinstance(func, ast.Name):
            return func.id
    return ""


def _root_name(node: ast.AST) -> str:
    """取 Name / Attribute / Subscript 链最底层的变量名。"""
    current = node
    while isinstance(current, (ast.Attribute, ast.Subscript)):
        current = current.value
    return current.id if isinstance(current, ast.Name) else ""


def _offenders(source: str) -> list[str]:
    tree = ast.parse(source)
    bad: list[str] = []
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for fn in functions:
        fetched: Set[str] = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and _call_name(node.value) == "itemWidget":
                for target in node.targets:
                    root = _root_name(target)
                    if root:
                        fetched.add(root)
        if not fetched:
            continue
        for node in ast.walk(fn):
            if _call_name(node) != "setItemWidget":
                continue
            args = list(node.args) + [kw.value for kw in node.keywords]
            for arg in args:
                root = _root_name(arg)
                if root in fetched:
                    bad.append(
                        f"{fn.name}:{getattr(node, 'lineno', 0)}: setItemWidget 复用了 "
                        f"itemWidget() 取出的 `{root}`（应新建控件）"
                    )
    return bad


def test_no_reused_item_widget_in_ui() -> None:
    problems = []
    for path in sorted(UI_DIR.rglob("*.py")):
        problems.extend(f"{path.name}: {item}" for item in _offenders(path.read_text(encoding="utf-8")))
    assert not problems, "疑似复用被 removeItemWidget 安排删除的控件：\n" + "\n".join(problems)


def test_item_widget_call_sites_are_locked_to_dashboard() -> None:
    """仅控制台与启动项列表按行放按钮；其它页面新增 setItemWidget 前先补生命周期回归测试。"""
    sites: list[str] = []
    for path in sorted(UI_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if _call_name(node) == "setItemWidget":
                sites.append(f"{path.name}:{node.lineno}")
    allowed = ("dashboard.py:", "startup_page.py:")
    assert sites and all(site.startswith(allowed) for site in sites), (
        f"app/ui 里出现了控制台/启动项以外的 setItemWidget 调用点：{sites}；"
        "请先确认不会复用旧控件，并在 tests/test_ui_smoke.py 补真实事件循环用例"
    )
    # 控制台 2 处（勾选 / 操作）+ 启动项 2 处（状态胶囊 / 操作按钮），均为每次渲染新建
    assert len(sites) == 4, f"按行放按钮的 setItemWidget 调用点数变了（期望 4 处）：{sites}"