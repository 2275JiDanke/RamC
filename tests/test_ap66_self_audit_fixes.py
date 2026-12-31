"""AP66 回归测试：入口延迟回调上下文与静态回归守卫。

AP65 的统一延迟回调检查只扫描了 app/ui，漏掉了入口 main.py 的 4 处
QTimer.singleShot。这里把扫描范围扩到 app/、tools/ 与 main.py，并锁定
“必须传入 QObject 上下文（第 2 个参数）”的约束，避免以后回退。
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _single_shot_offenders(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders: list[str] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "singleShot"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "QTimer"
        ):
            continue
        if len(node.args) < 3:
            offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return offenders


def test_all_single_shot_calls_pass_a_context_object():
    offenders: list[str] = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        offenders.extend(_single_shot_offenders(path))
    for extra in (ROOT / "main.py", *(ROOT / "tools").rglob("*.py")):
        offenders.extend(_single_shot_offenders(extra))
    assert offenders == [], f"QTimer.singleShot 缺少 QObject 上下文：{offenders}"
