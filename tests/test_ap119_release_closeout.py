"""AP119：beta0.0.2 版本收口、上手卡纯文本与发布文档回归。"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from app.core.constants import APP_VERSION
from installer._build_version import VERSION

ROOT = Path(__file__).resolve().parents[1]


def test_beta002_versions_and_release_docs_are_aligned(tmp_path, monkeypatch) -> None:
    from tools import version_info

    assert APP_VERSION == "beta0.1.0"
    assert VERSION == APP_VERSION
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^version = "0\.1\.0"$', pyproject, flags=re.M)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [beta0.1.0] - 2026-12-31" in changelog
    notes = (ROOT / "docs" / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    assert notes.startswith("# RamC beta0.1.0 发布说明")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "`beta0.1.0`" in readme
    assert "RamC-beta0.1.0.exe" in readme and "RamC-beta0.0.1.exe" not in readme
    # version_info.txt 是 .gitignore 中的构建生成物，干净 checkout 上不存在；
    # 直接验证生成器输出，而不是依赖本地打包残留。
    monkeypatch.setattr(version_info, "ROOT", tmp_path)
    generated = version_info.build().read_text(encoding="utf-8")
    assert "FileVersion', 'beta0.1.0'" in generated


def test_onboarding_steps_render_plain_text_without_markup(config, qapp) -> None:
    from app.core import i18n
    from app.core.scanner import AgentScanner
    from app.ui.accessibility import apply_ui_support
    from app.ui.dashboard import DashboardPage

    expected = {
        "zh-CN": "自动扫描默认开着",
        "zh-TW": "自動掃描預設開著",
        "en": "Auto scan is on by default",
        "ja": "自動スキャンは既定でオン",
    }
    page = DashboardPage(config, AgentScanner(config))
    try:
        for locale, headline in expected.items():
            i18n.set_language(locale)
            page.retranslate_dynamic()
            apply_ui_support(page)
            labels = page.findChildren(QLabel)
            matches = [label for label in labels if headline in label.text()]
            assert matches, locale
            for label in matches:
                assert "<b>" not in label.text() and "</b>" not in label.text()
                assert label.textFormat() == Qt.PlainText
            assert not any("<b>" in label.text() for label in labels)
    finally:
        i18n.set_language("zh-CN")
