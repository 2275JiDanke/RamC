"""beta0.0.19 Phase Q：代码自查发现缺陷的回归测试。

覆盖：设置搜索高亮不再命中 HTML 实体、超长查询截断、配置列表字段加载/写入有界、
首启保护失败回滚自建规则、MCP 守护目标保存失败回滚、本机发现对话框忽略过期扫描结果。
"""

from __future__ import annotations

import json

from app.core import mcp_service, onboarding
from app.core.app_discovery import DiscoveredApp, DiscoveryScanResult
from app.core.config import Config, rules_store, schema
from app.core.constants import CONFIG_VERSION
from app.core.settings_search import (
    MAX_QUERY_CHARS,
    SettingsSearchEntry,
    SettingsSearchIndex,
    query_variants,
)
from app.ui.app_discovery_dialog import AppDiscoveryDialog
from app.ui.settings_search import SettingsSearchMixin


def test_search_highlight_escapes_original_text_not_html_entities() -> None:
    title = "A & B <tag>"
    assert SettingsSearchMixin._highlight_search_text(title, "amp") == "A &amp; B &lt;tag&gt;"
    assert SettingsSearchMixin._highlight_search_text(title, "lt") == "A &amp; B &lt;tag&gt;"
    highlighted = SettingsSearchMixin._highlight_search_text("主题 & 外观", "主题")
    assert highlighted == "<b>主题</b> &amp; <b>外观</b>"


def test_search_highlight_switching_target_clears_previous_highlight(qapp, tmp_path) -> None:
    from PySide6.QtWidgets import QLabel

    from app.ui.settings import SettingsPage

    page = SettingsPage(Config(str(tmp_path / "config.json")))
    try:
        first = QLabel("First", page)
        second = QLabel("Second", page)
        page._reveal_search_target(first)
        assert "background-color" in first.styleSheet()

        # 连续跳到另一个目标时，旧目标必须立刻清掉，而不是等旧定时器因 token 不匹配直接退出。
        page._reveal_search_target(second)
        assert first.styleSheet() == ""
        assert "background-color" in second.styleSheet()

        page._clear_search_highlight()
        assert second.styleSheet() == ""
    finally:
        page.deleteLater()


def test_search_query_and_variants_are_bounded() -> None:
    index = SettingsSearchIndex(
        [SettingsSearchEntry(id="a", section="运行", card="常规", row="清理系统缓存")]
    )
    long_query = "清理" + ("x" * (MAX_QUERY_CHARS * 20))
    capped = long_query[:MAX_QUERY_CHARS]
    assert [hit.entry.id for hit in index.search(long_query)] == [
        hit.entry.id for hit in index.search(capped)
    ]
    assert query_variants(long_query) == query_variants(capped)
    assert index.top_categories(long_query + "缓存") == index.top_categories(
        (long_query + "缓存")[:MAX_QUERY_CHARS]
    )


def test_config_load_bounds_large_list_fields(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "version": CONFIG_VERSION,
                "cleanup": {
                    "skip_rule_ids": [f"rule-{i}" for i in range(schema.MAX_SKIP_RULE_IDS + 30)],
                    "protected_process_names": [
                        f"Tool{i}.EXE" for i in range(schema.MAX_PROTECTED_NAMES + 30)
                    ],
                    "skip_until": {
                        f"rule-{i}": 9999999999.0 for i in range(schema.MAX_SKIP_UNTIL_ENTRIES + 20)
                    },
                },
                "meta": {
                    "schedule_log": [
                        {"ts": float(i), "ok": True}
                        for i in range(schema.MAX_SCHEDULE_LOG_ROWS + 25)
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    config = Config(str(path))
    assert len(config.get("cleanup.skip_rule_ids")) == schema.MAX_SKIP_RULE_IDS
    assert len(config.get("cleanup.protected_process_names")) == schema.MAX_PROTECTED_NAMES
    assert all(name == name.lower() for name in config.get("cleanup.protected_process_names"))
    assert len(config.get("cleanup.skip_until")) == schema.MAX_SKIP_UNTIL_ENTRIES
    log = config.get("meta.schedule_log")
    assert len(log) == schema.MAX_SCHEDULE_LOG_ROWS
    assert log[-1]["ts"] == float(schema.MAX_SCHEDULE_LOG_ROWS + 24)

    config.set("cleanup.skip_rule_ids", [f"x{i}" for i in range(1000)])
    assert len(config.get("cleanup.skip_rule_ids")) == schema.MAX_SKIP_RULE_IDS
    config.set("meta.schedule_log", ["bad", {"ts": 1}, {"ts": 2}])
    assert config.get("meta.schedule_log") == [{"ts": 1}, {"ts": 2}]


def test_protect_process_rolls_back_created_rule_on_save_failure(tmp_path, monkeypatch) -> None:
    config = Config(str(tmp_path / "config.json"))
    before_targets = list(config.get("guard.target_rule_ids", []))
    before_enabled = bool(config.get("guard.enabled", False))
    before_mode = config.get("guard.mode")
    monkeypatch.setattr(config, "save", lambda: False)

    ok, _message, _names = onboarding.protect_process(config, process_name="AuditLeakTool.exe")

    assert ok is False
    assert not any(rule.get("id") == "auditleaktool" for rule in config.rules)
    assert config.get("guard.target_rule_ids") == before_targets
    assert bool(config.get("guard.enabled")) == before_enabled
    assert config.get("guard.mode") == before_mode


def test_protect_process_respects_rule_capacity(tmp_path) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.rules[:] = [
        {"id": f"full-{i}", "name": f"Full {i}", "process_names": []}
        for i in range(rules_store.MAX_RULE_ENTRIES)
    ]
    before = len(config.rules)

    ok, _message, _names = onboarding.protect_process(
        config, process_name="OverflowTool.exe", save=False
    )

    assert ok is False
    assert len(config.rules) == before


def test_mcp_set_focus_target_rolls_back_on_save_failure(tmp_path, monkeypatch) -> None:
    config = Config(str(tmp_path / "config.json"))
    config.set("integrations.mcp_enabled", True, autosave=False)
    config.set("integrations.mcp_allow_control", True, autosave=False)
    config.rules.append(
        {
            "id": "noname-rule",
            "name": "No Name Rule",
            "process_names": [],
            "enabled": True,
            "builtin": False,
        }
    )
    config.set("guard.target_rule_ids", [], autosave=False)
    config.set("guard.enabled", False, autosave=False)
    config.set("guard.mode", "guard", autosave=False)
    monkeypatch.setattr(config, "save", lambda: False)

    payload = mcp_service.set_focus_target(config, rule_id="noname-rule")

    assert payload["ok"] is False
    assert payload["code"] == "save_failed"
    assert config.get("guard.target_rule_ids") == []
    assert config.get("guard.enabled") is False
    assert config.get("guard.mode") == "guard"


def test_app_discovery_dialog_ignores_stale_scan_results(qapp, tmp_path) -> None:
    del qapp
    result = DiscoveryScanResult(
        items=[
            DiscoveredApp(
                key="demo.exe",
                name="Demo",
                source="process",
                category="other",
                process_names=["demo.exe"],
                suggested_rule={},
            )
        ],
        generated_at=1.0,
    )
    dialog = AppDiscoveryDialog(
        Config(str(tmp_path / "config.json")),
        scan_fn=lambda *args, **kwargs: result,
    )
    try:
        dialog._scan_generation = 2
        dialog._items = []
        dialog._timeout_timer.start(10000)

        dialog._on_scan_done(result, 1)

        assert dialog._items == []
        assert dialog._timeout_timer.isActive()

        dialog._on_scan_done(result, 2)
        assert len(dialog._items) == 1
        assert not dialog._timeout_timer.isActive()

        before_text = dialog.lbl_status.text()
        dialog.btn_rescan.setEnabled(False)
        dialog._on_scan_failed("OldError", 1)
        assert not dialog.btn_rescan.isEnabled()
        assert dialog.lbl_status.text() == before_text
    finally:
        dialog.close()
    assert dialog._cancel_event.is_set()
