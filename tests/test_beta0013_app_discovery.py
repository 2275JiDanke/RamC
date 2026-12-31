"""beta0.0.13 Phase C：内置应用档案扩容（AP-176）与发现本机大内存应用（AP-177）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from app.core import app_discovery, i18n
from app.core.app_discovery import (
    STATUS_ADDED,
    STATUS_AVAILABLE,
    STATUS_NEEDS_CONFIRM,
    DiscoveredApp,
    InstalledApp,
    ProcessSample,
    add_selected_discoveries,
    aggregate_process_samples,
    clear_discovery_cache,
    load_cached_result,
    match_builtin_profile,
    save_cached_result,
    scan_apps,
    scan_discovery,
)
from app.core.config import Config
from app.core.config.app_profile_data import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    HEAVY_APP_RULES,
)
from app.core.i18n_catalog_ui import UI_CATALOG
from app.core.i18n_catalog_ui_aq import ROWS as AQ_ROWS
from app.ui.app_discovery_dialog import AppDiscoveryDialog
from app.ui.settings import SettingsPage


def test_expanded_profile_library_schema_and_coverage() -> None:
    assert len(HEAVY_APP_RULES) >= 100
    ids = [str(rule["id"]) for rule in HEAVY_APP_RULES]
    assert len(ids) == len(set(ids))
    process_names = [
        str(name).lower() for rule in HEAVY_APP_RULES for name in rule["process_names"]
    ]
    assert len(process_names) == len(set(process_names))
    restricted = {
        "browser",
        "office",
        "communication",
        "gaming",
        "devops",
        "storage",
        "media",
    }
    for rule in HEAVY_APP_RULES:
        assert rule["category"] in CATEGORY_ORDER
        assert rule["category"] in CATEGORY_LABELS
        assert str(rule["id"]).strip()
        assert rule["process_names"]
        assert rule["profile_source"] == "builtin"
        assert rule["profile_version"] == "1"
        assert rule["auto_trim"] is False
        if rule["category"] in restricted:
            assert rule["auto_trim_allowed"] is False, rule["id"]
        if rule["category"] in {"browser", "communication"}:
            assert rule["protected_children"], rule["id"]

    expected = {
        "brave.exe": "brave",
        "telegram.exe": "telegram",
        "studio64.exe": "android-studio",
        "stm32cubeide.exe": "stm32cubeide",
        "x2.exe": "altium-designer",
        "ltspice.exe": "ltspice",
        "soffice.bin": "libreoffice",
        "desktopeditors.exe": "onlyoffice",
        "pikpak.exe": "pikpak",
        "tslgame.exe": "pubg",
        "resolve.exe": "davinci-resolve",
        "unrealeditor.exe": "unreal-engine",
        "vmware.exe": "vmware-workstation",
        "lms.exe": "lm-studio",
        "ollama.exe": "ollama",
    }
    for process_name, profile_id in expected.items():
        profile = match_builtin_profile(process_name)
        assert profile is not None and profile["id"] == profile_id, process_name


def test_scan_matches_running_aggregates_tree_and_respects_existing(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.update_rule("brave", {"enabled": False})
    samples = [
        ProcessSample(
            pid=10, name="brave.exe", exe=r"C:\Apps\Brave\brave.exe", memory_mb=350, current_mb=300
        ),
        ProcessSample(
            pid=11,
            ppid=10,
            name="brave.exe",
            exe=r"C:\Apps\Brave\brave.exe",
            memory_mb=120,
            current_mb=100,
        ),
        ProcessSample(
            pid=20,
            name="chrome.exe",
            exe=r"C:\Apps\Chrome\chrome.exe",
            memory_mb=600,
            current_mb=500,
        ),
        ProcessSample(
            pid=30,
            name="heavyapp.exe",
            exe=r"C:\Apps\Heavy\heavyapp.exe",
            memory_mb=520,
            current_mb=480,
        ),
        ProcessSample(
            pid=31,
            name="smallapp.exe",
            exe=r"C:\Apps\Small\smallapp.exe",
            memory_mb=80,
            current_mb=70,
        ),
        ProcessSample(
            pid=32, name="update.exe", exe=r"C:\Apps\X\update.exe", memory_mb=900, current_mb=800
        ),
        ProcessSample(
            pid=33,
            name="svchost.exe",
            exe=r"C:\Windows\System32\svchost.exe",
            memory_mb=900,
            current_mb=800,
        ),
    ]
    installed = [
        InstalledApp(
            name="Telegram Desktop", exe_name="telegram.exe", install_location=r"C:\Apps\Telegram"
        ),
        InstalledApp(name="Brave", exe_name="brave.exe", install_location=r"C:\Apps\Brave"),
        InstalledApp(
            name="Unknown Tool", exe_name="unknowntool.exe", install_location=r"C:\Apps\Unknown"
        ),
    ]
    agg = aggregate_process_samples(samples[:2])
    assert len(agg) == 1 and agg[0].memory_mb == 470.0 and agg[0].current_mb == 400.0

    result = scan_apps(cfg, process_samples=samples, installed_apps=installed)
    by_key = {item.key: item for item in result.items}
    assert by_key["brave"].memory_mb == 470.0
    assert by_key["brave"].status == STATUS_AVAILABLE
    assert by_key["brave"].default_checked is False  # 共享宿主不默认勾选自动清理
    assert by_key["chrome"].status == STATUS_ADDED
    assert by_key["chrome"].selectable is False
    assert by_key["heavyapp.exe"].status == STATUS_NEEDS_CONFIRM
    assert by_key["heavyapp.exe"].default_checked is False
    assert by_key["heavyapp.exe"].suggested_rule["builtin"] is False
    assert by_key["telegram"].source == "installed"
    assert by_key["telegram"].status == STATUS_ADDED
    assert "smallapp.exe" not in by_key
    assert "update.exe" not in by_key
    assert "svchost.exe" not in by_key
    assert "unknowntool.exe" not in by_key
    # 未添加/未启用项排在前面
    statuses = [item.status for item in result.items]
    assert statuses.index(STATUS_AVAILABLE) < statuses.index(STATUS_ADDED)


def test_add_selected_enables_disabled_adds_custom_and_reports_conflicts(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.update_rule("brave", {"enabled": False})
    before = len(cfg.rules)
    result = scan_apps(
        cfg,
        process_samples=[
            ProcessSample(
                pid=1,
                name="brave.exe",
                exe=r"C:\Apps\Brave\brave.exe",
                memory_mb=450,
                current_mb=400,
            ),
            ProcessSample(
                pid=2,
                name="heavyapp.exe",
                exe=r"C:\Apps\Heavy\heavyapp.exe",
                memory_mb=520,
                current_mb=480,
            ),
        ],
        installed_apps=[],
    )
    selected = [item for item in result.items if item.key in {"brave", "heavyapp.exe"}]
    outcome = add_selected_discoveries(cfg, selected)
    assert outcome.added == 2 and outcome.skipped == 0
    assert len(cfg.rules) == before + 1
    assert cfg.get_rule("brave")["enabled"] is True
    custom = cfg.get_rule("heavyapp")
    assert custom is not None
    assert custom["builtin"] is False and custom["enabled"] is True
    assert custom["process_names"] == ["heavyapp.exe"]

    # 与现有规则进程名重叠时跳过并给出冲突说明
    duplicate = DiscoveredApp(
        key="dup",
        name="Dup",
        source="running",
        category="other",
        process_names=["brave.exe"],
        status=STATUS_NEEDS_CONFIRM,
        suggested_rule={
            "id": "dup-rule",
            "name": "Dup",
            "process_names": ["brave.exe"],
            "auto_trim_allowed": True,
        },
    )
    conflict_outcome = add_selected_discoveries(cfg, [duplicate])
    assert conflict_outcome.added == 0
    assert conflict_outcome.skipped == 1
    assert conflict_outcome.conflicts


def test_cache_roundtrip_ttl_cancel_and_corrupt(tmp_path: Path) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    samples = [
        ProcessSample(
            pid=1,
            name="ollama.exe",
            exe=r"C:\Apps\Ollama\ollama.exe",
            memory_mb=800,
            current_mb=700,
        )
    ]
    result = scan_discovery(
        cfg,
        process_samples=samples,
        installed_apps=[],
        now=1000.0,
        force=True,
    )
    assert not result.from_cache
    assert any(item.key == "ollama" for item in result.items)
    cached = load_cached_result(cfg, now=1060.0)
    assert cached is not None and any(item.key == "ollama" for item in cached.items)
    assert load_cached_result(cfg, now=1000.0 + 2 * app_discovery.DISCOVERY_CACHE_TTL_SEC) is None
    # 缓存命中时不重新扫描
    hit = scan_discovery(
        cfg,
        process_samples=[],
        installed_apps=[],
        now=1060.0,
        force=False,
    )
    assert hit.from_cache and len(hit.items) == len(result.items)
    cache_file = app_discovery.discovery_cache_path(cfg)
    cache_file.write_text("{not-json", encoding="utf-8")
    assert load_cached_result(cfg, now=1060.0) is None
    assert clear_discovery_cache(cfg)
    assert not cache_file.exists()
    # 可取消：立即返回 cancelled 且不落缓存
    cancelled = scan_apps(
        cfg, process_samples=samples, installed_apps=[], should_cancel=lambda: True
    )
    assert cancelled.cancelled and not cancelled.items
    saved = save_cached_result(cfg, result)
    assert saved and load_cached_result(cfg, now=1001.0) is not None


def test_four_language_catalog_has_discovery_rows() -> None:
    assert len(AQ_ROWS) >= 30
    for row in AQ_ROWS:
        assert len(row) == 4 and all(part.strip() for part in row)
        assert row[0] in UI_CATALOG
    for text in (
        "发现本机大内存应用",
        "应用名称",
        "全选可添加",
        "重新扫描",
        "添加所选",
        "已添加",
        "仅识别观测",
    ):
        assert i18n.tr(text)


def test_discovery_dialog_filters_selection_and_adds(
    tmp_path: Path, qt_application: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.update_rule("brave", {"enabled": False})
    result = scan_apps(
        cfg,
        process_samples=[
            ProcessSample(
                pid=1,
                name="brave.exe",
                exe=r"C:\Apps\Brave\brave.exe",
                memory_mb=450,
                current_mb=400,
            ),
            ProcessSample(
                pid=2,
                name="heavyapp.exe",
                exe=r"C:\Apps\Heavy\heavyapp.exe",
                memory_mb=520,
                current_mb=480,
            ),
            ProcessSample(
                pid=3,
                name="chrome.exe",
                exe=r"C:\Apps\Chrome\chrome.exe",
                memory_mb=300,
                current_mb=280,
            ),
        ],
        installed_apps=[
            InstalledApp(
                name="Telegram Desktop",
                exe_name="telegram.exe",
                install_location=r"C:\Apps\Telegram",
            )
        ],
    )
    dialog = AppDiscoveryDialog(cfg, scan_fn=lambda *args, **kwargs: result)
    added_signals: list[int] = []
    dialog.rulesAdded.connect(added_signals.append)
    dialog._on_scan_done(result)
    assert dialog.table.rowCount() == len(result.items)
    assert dialog._items_by_key["brave"].status == STATUS_AVAILABLE
    assert "brave" not in dialog._checked_keys  # 共享宿主不默认勾选
    assert "heavyapp.exe" not in dialog._checked_keys
    assert "chrome" not in dialog._checked_keys  # 已添加不可选

    # 分类筛选
    index = dialog.cmb_category.findData("communication")
    dialog.cmb_category.setCurrentIndex(index)
    names = [dialog.table.item(row, 1).text() for row in range(dialog.table.rowCount())]
    assert names == ["Telegram Desktop"]

    dialog.cmb_category.setCurrentIndex(dialog.cmb_category.findData("all"))
    dialog._select_all_addable()
    assert "brave" in dialog._checked_keys
    dialog._clear_selection()
    assert not dialog._checked_keys
    # 勾选自定义候选与禁用规则
    heavy = next(item for item in result.items if item.key == "heavyapp.exe")
    brave = dialog._items_by_key["brave"]
    dialog._checked_keys.update({heavy.key, brave.key})
    dialog._populate_table()

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    dialog._add_selected()
    assert added_signals == [2]
    assert cfg.get_rule("brave")["enabled"] is True
    assert cfg.get_rule("heavyapp") is not None
    assert cfg.get_rule("heavyapp")["builtin"] is False


def test_settings_page_exposes_discovery_entry(tmp_path: Path, qt_application: Any) -> None:
    cfg = Config(str(tmp_path / "config.json"))
    page = SettingsPage(cfg)
    assert hasattr(page, "btn_discover_apps")
    assert hasattr(page, "_open_app_discovery")
    assert page.btn_discover_apps.text()
