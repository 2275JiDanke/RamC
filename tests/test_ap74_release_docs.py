"""AP74 / v0.67.0：发布文档、安全说明与帮助页四语安全方向的回归测试。"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_CJK = re.compile(r"[\u4e00-\u9fff]")


def test_help_security_section_localized_in_four_languages():
    from app.core import i18n
    from app.ui import tokens as tk
    from app.ui.help import build_help_sections

    token = tk.current()
    expected_titles = {
        "zh-CN": "安全与权限",
        "zh-TW": "安全與權限",
        "en": "Security and permissions",
        "ja": "セキュリティと権限",
    }
    try:
        for locale, expected_title in expected_titles.items():
            i18n.set_language(locale)
            sections = build_help_sections(locale, token)
            assert len(sections) == 8, locale
            security = sections[6]
            assert security.title == expected_title
            assert security.icon == "shield"
            assert security.summary.strip() and security.html.strip()
            assert "NotSigned" in security.html or locale in ("zh-CN", "zh-TW")
            if locale == "en":
                assert not _CJK.search(security.title)
                assert not _CJK.search(security.summary)
                assert not _CJK.search(security.html)
                assert "SmartScreen" in security.html
            if locale in ("zh-CN", "zh-TW"):
                assert "SmartScreen" in security.html and "NotSigned" in security.html
            if locale == "ja":
                assert "NotSigned" in security.html and "プロセス" in security.summary
    finally:
        i18n.set_language("zh-CN")


def test_version_files_are_aligned_for_release(tmp_path: Path, monkeypatch) -> None:
    from app.core.constants import APP_NAME, APP_VERSION
    from installer._build_version import VERSION
    from tools import version_info

    assert APP_VERSION == VERSION
    monkeypatch.setattr(version_info, "ROOT", tmp_path)
    generated = version_info.build()
    text = generated.read_text(encoding="utf-8")
    assert text.count(f"'{APP_VERSION}'") >= 2
    assert f"StringStruct('ProductName', '{APP_NAME}')" in text


def test_security_and_threat_model_docs_have_required_boundaries():
    security = _ROOT.joinpath("SECURITY.md").read_text(encoding="utf-8")
    threat = _ROOT.joinpath("docs", "THREAT-MODEL.md").read_text(encoding="utf-8")
    readme = _ROOT.joinpath("README.md").read_text(encoding="utf-8")

    for required in ("NotSigned", "SmartScreen", "SHA256SUMS.txt", "127.0.0.1"):
        assert required in security, required
    for required in ("资产", "信任边界", "剩余风险", "NotSigned", "SmartScreen"):
        assert required in threat, required
    for link in ("SECURITY.md", "docs/THREAT-MODEL.md", "docs/SECURITY_BASELINE.md"):
        assert link in readme, link
    sign_script = _ROOT.joinpath("tools", "sign_release.ps1").read_text(encoding="utf-8")
    assert "exit 2" in sign_script.lower()


def test_readme_disk_cleanup_default_matches_implementation():
    from app.core.disk_clean import AGE_CHOICES, DEFAULT_AGE_DAYS

    readme = _ROOT.joinpath("README.md").read_text(encoding="utf-8")
    disk_row = next(line for line in readme.splitlines() if line.startswith("| 磁盘清理 |"))
    assert "0 天 = 全部" in disk_row
    assert "默认 0 天即全部" in disk_row
    assert "默认 7 天" not in disk_row
    assert DEFAULT_AGE_DAYS == 0 and AGE_CHOICES[0] == 0
