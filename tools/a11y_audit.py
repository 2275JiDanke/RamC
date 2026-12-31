"""a11y_audit.py - 主题对比度无障碍审计 CLI（AP92）。

用法：
    python tools/a11y_audit.py            # 人类可读摘要
    python tools/a11y_audit.py --json     # 机器可读 JSON（失败退出码 1）

审计浅色 / 深色下全部内置主色预设，以及强制高对比模式的主题令牌；
任何文本对比度低于 4.5:1 或非文本（边框 / 焦点环）低于 3.0:1 均判失败。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.a11y_audit import build_report  # noqa: E402
from app.ui import tokens as tk  # noqa: E402


class _ConfigStub:
    """只提供 Tokens 读取的配置键，不触碰用户真实配置文件。"""

    def __init__(self, values: Dict[str, Any]) -> None:
        self._values = values

    def get(self, key: str, default: Any = None) -> Any:
        return self._values.get(key, default)


def build_audit_report() -> Dict[str, Any]:
    """在离屏 QApplication 下构造代表性主题令牌并汇总审计。"""
    app = QApplication.instance()
    created = app is None
    if created:
        app = QApplication([])
    try:
        reports: List[Dict[str, Any]] = []
        from app.core.a11y_audit import audit_tokens

        for mode in ("light", "dark"):
            for preset in tk.ACCENT_PRESETS:
                config = _ConfigStub(
                    {
                        "ui.theme_mode": mode,
                        "ui.accent": preset["hex"],
                        "ui.high_contrast": "off",
                        "ui.font_scale": 100,
                    }
                )
                reports.append(audit_tokens(tk.Tokens(config)))
        # 高对比固定黑底黄字，与用户主色 / 系统明暗无关
        hc_config = _ConfigStub(
            {
                "ui.theme_mode": "light",
                "ui.accent": tk.MONO_ACCENT,
                "ui.high_contrast": "on",
                "ui.font_scale": 100,
            }
        )
        reports.append(audit_tokens(tk.Tokens(hc_config)))
        return build_report(reports)
    finally:
        if created and app is not None:
            app.quit()


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RamC 无障碍对比度审计")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    report = build_audit_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        summary = report["summary"]
        state = "OK" if report["passed"] else "FAIL"
        print(f"RamC a11y audit: {state}")
        print(
            f"palettes: {summary['palettes']} | checks: {summary['checks']} | failures: {summary['failures']}"
        )
        for failure in report["failures"][:20]:
            print(
                f"  - [{failure['mode']}{'/hc' if failure['high_contrast'] else ''}] "
                f"{failure['foreground_role']}/{failure['background_role']} "
                f"{failure['ratio']:.2f} < {failure['required']:.2f}"
            )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
