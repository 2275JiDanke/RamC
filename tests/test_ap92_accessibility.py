"""AP92：无障碍偏好、高对比 / 减少动效、对比度审计与键盘走查。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QWidget

from app.core import a11y_prefs
from app.core.a11y_audit import audit_tokens, build_report


class _FakeConfig:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture(autouse=True)
def _reset_a11y_cache():
    a11y_prefs.reset_cache()
    yield
    a11y_prefs.reset_cache()


def test_a11y_prefs_override_and_env(monkeypatch):
    with a11y_prefs.override_preferences(high_contrast=True, reduce_motion=True):
        prefs = a11y_prefs.system_preferences()
        assert prefs.high_contrast and prefs.reduce_motion
        assert prefs.source == "override"
        assert a11y_prefs.high_contrast_active("auto") is True
        assert a11y_prefs.high_contrast_active("off") is False
        assert a11y_prefs.high_contrast_active("on") is True
        assert a11y_prefs.reduce_motion_active() is True
    # 离开 override 后缓存可能仍是 override 结果：清缓存后验证环境变量覆盖
    a11y_prefs.reset_cache()
    monkeypatch.setenv("RAMC_A11Y_HIGH_CONTRAST", "1")
    monkeypatch.setenv("RAMC_A11Y_REDUCE_MOTION", "0")
    prefs = a11y_prefs.system_preferences(force=True)
    assert prefs.source == "env"
    assert prefs.high_contrast is True
    assert prefs.reduce_motion is False
    assert a11y_prefs.normalize_high_contrast_mode("invalid") == "auto"


def test_high_contrast_tokens_and_reduced_motion():
    from app.ui import tokens as tk

    with a11y_prefs.override_preferences(high_contrast=False, reduce_motion=False):
        normal = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "auto"}))
        assert normal.high_contrast is False
        assert normal.motion_level == "full"
        assert normal.animations is True
        assert normal.focus

        forced = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "on"}))
        assert forced.high_contrast is True
        assert forced.is_dark is True
        assert (forced.bg, forced.surface, forced.text) == ("#000000", "#000000", "#FFFFFF")
        assert forced.accent == "#FFFF00" and forced.focus == "#FFFF00"
        assert forced.motion_level == "off" and forced.animations is False
        assert forced.on_accent == "#000000"

        ignored = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "dark", "ui.high_contrast": "off"}))
        assert ignored.high_contrast is False
        assert ignored.bg != "#000000"

    with a11y_prefs.override_preferences(high_contrast=True, reduce_motion=False):
        auto = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "auto"}))
        assert auto.high_contrast is True
        off = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
        assert off.high_contrast is False

    with a11y_prefs.override_preferences(high_contrast=False, reduce_motion=True):
        reduced = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.motion_level": "full"}))
        assert reduced.high_contrast is False
        assert reduced.motion_level == "off"
        assert reduced.animations is False
        assert reduced.motion_reduced_by_system is True
        # 用户本就选 off 时不误报「被系统关闭」
        already_off = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.motion_level": "off"}))
        assert already_off.motion_reduced_by_system is False


def test_theme_contrast_audit_all_palettes():
    from app.ui import tokens as tk

    with a11y_prefs.override_preferences(high_contrast=False, reduce_motion=False):
        palettes = []
        for mode in ("light", "dark"):
            for accent in ("#18181B", "#22D3EE", "#F97316", "#8B5CF6"):
                token = tk.Tokens(
                    _FakeConfig(
                        **{
                            "ui.theme_mode": mode,
                            "ui.accent": accent,
                            "ui.high_contrast": "off",
                        }
                    )
                )
                result = audit_tokens(token)
                assert result["passed"], (mode, accent, result["failures"])
                palettes.append(result)
                assert all(check["ratio"] >= check["required"] for check in result["checks"])
                if mode == "light" and accent == "#22D3EE":
                    # 旧实现浅色极光青焦点与白底仅 1.81:1，现必须达到 3:1
                    assert tk.contrast_ratio(token.focus, token.surface) >= 3.0
                    assert token.focus != accent
                if accent == "#F97316":
                    # 旧实现橙色主按钮白字只有 2.8:1
                    assert tk.contrast_ratio(token.on_accent, accent) >= 4.5

        hc = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "on"}))
        hc_result = audit_tokens(hc)
        assert hc_result["passed"], hc_result["failures"]
        palettes.append(hc_result)

    report = build_report(palettes)
    assert report["schema"] == "ramc/a11y-audit"
    assert report["passed"] is True and report["summary"]["failures"] == 0

    # CLI 独立进程验证 JSON 输出与退出码
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, str(root / "tools" / "a11y_audit.py"), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["passed"] is True
    # 2 种明暗模式 × 7 个主色预设 + 1 套高对比 = 15；beta0.0.22 已移除电光蓝预设
    assert payload["summary"]["palettes"] >= 15
    assert payload["summary"]["failures"] == 0


def test_focus_stylesheet_visible_in_normal_and_high_contrast():
    from app.ui import tokens as tk
    from app.ui.theme import build_stylesheet

    with a11y_prefs.override_preferences(high_contrast=False, reduce_motion=False):
        normal = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "off"}))
        css = build_stylesheet(normal)
        assert "QCheckBox:focus, QRadioButton:focus" in css
        assert f"2px solid {normal.focus};" in css
        start = css.find("QPushButton#NavItem:checked:focus {")
        block = css[start : css.find("}", start)]
        assert "transparent" not in block
        assert normal.on_accent in block

        hc = tk.Tokens(_FakeConfig(**{"ui.theme_mode": "light", "ui.high_contrast": "on"}))
        hc_css = build_stylesheet(hc)
        assert "3px solid #FFFF00;" in hc_css
        assert "QCheckBox:focus, QRadioButton:focus" in hc_css


def test_accessibility_snapshot_and_missing_name_detection(qtbot):
    from app.ui.accessibility import (
        accessibility_snapshot,
        audit_accessible_names,
        ensure_accessible_names,
        preview_tab_order,
    )

    root = QWidget()
    qtbot.addWidget(root)
    icon = QPushButton(root)
    icon.setToolTip("刷新列表")
    named = QPushButton("保存", root)
    hidden = QPushButton(root)
    hidden.hide()
    ensure_accessible_names(root)
    assert icon.accessibleName() == "刷新列表"
    assert named.accessibleName() == "保存"
    assert audit_accessible_names(root) == []
    snapshot = accessibility_snapshot(root)
    assert snapshot["passed"] is True
    assert snapshot["interactive"] >= 2
    assert snapshot["missing_count"] == 0
    assert snapshot["tab_order_count"] >= 2
    # 焦点链预览顺序必须与创建顺序一致，且名称齐全
    order = preview_tab_order(root)
    assert order[:2] == [icon, named]
    assert all(item.accessibleName().strip() for item in order)
    # 人为清空名称后审计必须报出，而不是假通过
    named.setAccessibleName("")
    assert audit_accessible_names(root)
    assert accessibility_snapshot(root)["passed"] is False


def test_settings_high_contrast_control_and_status(qtbot, config, main_window):
    window = main_window
    window._build_settings_page()
    page = window._settings_page
    assert page is not None
    assert page.seg_high_contrast.currentIndex() == 0
    assert page.seg_high_contrast.accessibleName().strip()

    with a11y_prefs.override_preferences(high_contrast=False, reduce_motion=False):
        page._on_high_contrast_changed(1)
        assert page._apply_appearance_draft() is True
        assert config.get("ui.high_contrast") == "on"
        qtbot.wait(120)
        from app.ui import tokens as tk

        forced = tk.Tokens(config)
        assert forced.high_contrast is True
        assert tk.current().high_contrast is True
        page._refresh_appearance_preview()
        assert "高对比模式" in page.lbl_a11y_state.text()

        page._on_high_contrast_changed(2)
        assert page._apply_appearance_draft() is True
        qtbot.wait(120)
        assert config.get("ui.high_contrast") == "off"
        page._refresh_appearance_preview()
        assert page.lbl_a11y_state.text().strip()

        page._on_high_contrast_changed(0)
        assert page._apply_appearance_draft() is True
        qtbot.wait(120)
        assert config.get("ui.high_contrast") == "auto"

    with a11y_prefs.override_preferences(high_contrast=False, reduce_motion=True):
        window._apply_theme()
        page._refresh_appearance_preview()
        assert "减少动效" in page.lbl_a11y_state.text()


def test_dashboard_tree_items_expose_accessible_text(main_window):
    """真实 UIA 探针发现第 0 / 7 列单元格无名称；这里锁定修复。"""
    from app.core.scanner import AgentStatus, ProcessMatch

    dash = main_window.dashboard
    dash.set_statuses(
        [
            AgentStatus(
                rule_id="doubao",
                name="豆包",
                running=True,
                total_memory_mb=120.0,
                processes=[
                    ProcessMatch(pid=1234, name="doubao.exe", memory_mb=100.0, private_mb=80.0)
                ],
            )
        ]
    )
    assert dash.tree.topLevelItemCount() >= 1
    item = dash.tree.topLevelItem(0)
    assert item is not None
    assert item.data(0, Qt.AccessibleTextRole) == "豆包"
    action_name = str(item.data(7, Qt.AccessibleTextRole) or "")
    assert "豆包" in action_name and "清理" in action_name
    # AP115：行内清理按钮改为 delegate 自绘，不再为每行创建真实按钮控件；
    # 操作列的单元格名称与说明仍必须包含 Agent 名称，供读屏器朗读。
    assert dash.tree.itemWidget(item, 7) is None
    assert item.toolTip(7).strip()
    assert "豆包" in item.toolTip(7)
    description = str(item.data(7, Qt.AccessibleDescriptionRole) or "")
    assert "豆包" in description and description.strip()
    child = item.child(0)
    assert child is not None
    assert child.data(0, Qt.AccessibleTextRole) == "doubao.exe (PID 1234)"


def test_keyboard_tab_walkthrough_and_accessible_tree(qtbot, config, main_window):
    from app.ui.accessibility import accessibility_snapshot

    window = main_window
    window.show()
    qtbot.wait(30)
    window._switch_page(0, focus_page=True)
    qtbot.wait(30)
    assert window.focusWidget() is window.dashboard.search

    seen: list[int] = []
    labels: list[str] = []
    for _ in range(24):
        current = window.focusWidget() or window
        QTest.keyClick(current, Qt.Key.Key_Tab)
        qtbot.wait(5)
        focused = window.focusWidget()
        assert focused is not None
        name = focused.accessibleName().strip()
        assert name, f"Tab 焦点控件缺少无障碍名称：{type(focused).__name__}"
        if id(focused) not in seen:
            seen.append(id(focused))
            labels.append(name)
    assert len(seen) >= 5, labels
    # 可以只验证可访问性树；不把具体控件顺序写死，避免布局调整导致脆性
    snapshot = accessibility_snapshot(window, visible_only=True)
    assert snapshot["missing_count"] == 0, snapshot["missing"][:5]
    assert snapshot["tab_order_count"] >= 5
