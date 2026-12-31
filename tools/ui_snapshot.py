"""AP94：UI 截图回归 CLI。

用法：
    python tools/ui_snapshot.py                       # 渲染并对比基线
    python tools/ui_snapshot.py --update-baseline     # 重新生成基线
    python tools/ui_snapshot.py --out build_check/ui_snapshots

离屏渲染一张包含卡片、标题、说明、标签、主/次按钮的固定样例，覆盖
浅色、深色、高对比三套主题；对比 tests/baselines/ui_snapshots/*.png。
出现尺寸变化、空白页、整体色差或区域色差超限时退出码 1。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.screenshot_regression import compare_files  # noqa: E402

DEFAULT_BASELINE = ROOT / "tests" / "baselines" / "ui_snapshots"
SIZE = (720, 440)
CASES = ("light", "dark", "high_contrast")


class _StubConfig:
    def __init__(self, values: dict) -> None:
        self._values = values

    def get(self, key: str, default=None):
        return self._values.get(key, default)


def _build_window(app: QApplication, mode: str) -> QWidget:
    from app.resources import vector
    from app.ui import tokens as tk
    from app.ui.components.base import Card
    from app.ui.theme import build_stylesheet

    stub = _StubConfig(
        {
            "ui.theme_mode": "light" if mode == "light" else "dark",
            "ui.accent": "#18181B",
            "ui.density": "standard",
            "ui.font_scale": 100,
            "ui.motion_level": "off",
            "ui.show_animations": False,
            "ui.high_contrast": "on" if mode == "high_contrast" else "off",
        }
    )
    token = tk.Tokens(stub)
    tk.set_current(token)
    app.setStyleSheet(build_stylesheet(token))

    root = QWidget()
    root.setObjectName("AppRoot")
    root.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    root.resize(*SIZE)
    outer = QVBoxLayout(root)
    outer.setContentsMargins(28, 24, 28, 24)
    outer.setSpacing(14)

    title = QLabel("RamC 界面快照回归")
    title.setObjectName("PageTitle")
    title.setTextFormat(Qt.TextFormat.PlainText)
    outer.addWidget(title)

    subtitle = QLabel("固定样例：卡片 / 说明 / 标签 / 按钮，用于拦截主题与布局退化")
    subtitle.setObjectName("PageSubtitle")
    subtitle.setTextFormat(Qt.TextFormat.PlainText)
    outer.addWidget(subtitle)

    card = Card(padding=20, spacing=12)
    head_row = QHBoxLayout()
    head_row.setSpacing(10)
    chip = QLabel("AP94")
    chip.setObjectName("Chip")
    chip.setTextFormat(Qt.TextFormat.PlainText)
    chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
    chip.setFixedWidth(64)
    head_row.addWidget(chip)
    heading = QLabel("控制台概览")
    heading.setObjectName("CardTitle")
    heading.setTextFormat(Qt.TextFormat.PlainText)
    head_row.addWidget(heading, 1)
    card.body.addLayout(head_row)

    desc = QLabel(
        "本样例不读取真实配置、不启动扫描线程，只渲染固定文案与按钮状态，"
        "保证截图可以稳定复现并用于回归对比。"
    )
    desc.setObjectName("FieldDesc")
    desc.setTextFormat(Qt.TextFormat.PlainText)
    desc.setWordWrap(True)
    card.body.addWidget(desc)

    value_row = QHBoxLayout()
    value_row.setSpacing(10)
    for caption, value in (("已释放", "128 MB"), ("活跃 Agent", "3"), ("内存趋势", "平稳")):
        box = QWidget()
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(2)
        val = QLabel(value)
        val.setObjectName("Mono")
        val.setTextFormat(Qt.TextFormat.PlainText)
        box_layout.addWidget(val)
        cap = QLabel(caption)
        cap.setObjectName("Hint")
        cap.setTextFormat(Qt.TextFormat.PlainText)
        box_layout.addWidget(cap)
        value_row.addWidget(box, 1)
    card.body.addLayout(value_row)

    action_row = QHBoxLayout()
    action_row.setSpacing(10)
    primary = QPushButton("立即扫描")
    primary.setObjectName("ConsolePrimary")
    secondary = QPushButton("打开设置")
    secondary.setObjectName("ConsoleSecondary")
    ghost = QPushButton("导出报告")
    ghost.setObjectName("ConsoleGhost")
    icon = QPushButton()
    icon.setObjectName("ConsoleIcon")
    icon.setIcon(vector.icon("shield", token.text_dim, 18))
    icon.setFixedSize(34, 34)
    action_row.addWidget(primary)
    action_row.addWidget(secondary)
    action_row.addWidget(ghost)
    action_row.addWidget(icon)
    action_row.addStretch(1)
    card.body.addLayout(action_row)
    outer.addWidget(card, 1)
    return root


def render_current(out_dir: Path) -> list[Path]:
    from PySide6.QtWidgets import QApplication

    out_dir.mkdir(parents=True, exist_ok=True)
    inst = QApplication.instance()
    app = inst if isinstance(inst, QApplication) else QApplication(sys.argv[:1])
    saved: list[Path] = []
    for mode in CASES:
        widget = _build_window(app, mode)
        widget.show()
        app.processEvents()
        pixmap = widget.grab()
        path = out_dir / f"card_{mode}.png"
        if not pixmap.save(str(path), "PNG"):
            raise RuntimeError(f"截图保存失败：{path}")
        saved.append(path)
        widget.close()
        app.processEvents()
    return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument("--out", default=str(ROOT / "build_check" / "ui_snapshots"))
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    baseline_dir = Path(args.baseline)
    saved = render_current(out_dir)
    if args.update_baseline:
        baseline_dir.mkdir(parents=True, exist_ok=True)
        for path in saved:
            target = baseline_dir / path.name
            target.write_bytes(path.read_bytes())
            print(f"baseline updated: {target}")
        return 0

    failed = False
    for path in saved:
        baseline = baseline_dir / path.name
        if not baseline.is_file():
            print(f"MISSING {path.name}（基线 {baseline} 不存在）")
            failed = True
            continue
        result = compare_files(baseline, path)
        if result.ok:
            print(f"OK      {path.name}")
        else:
            failed = True
            print(f"CHANGED {path.name}: {'; '.join(result.reasons)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
