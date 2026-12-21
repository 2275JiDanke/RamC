"""AP99：更新配置反馈、节流与本地有界更新审计日志回归测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import (  # noqa: E402
    i18n,  # noqa: E402
    update_audit,
    update_channel,
)
from app.core import update as upd  # noqa: E402


def _rsa_keypair(bits: int = 2048) -> Tuple[Dict[str, str], Dict[str, str]]:
    from cryptography.hazmat.primitives.asymmetric import rsa

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    numbers = private_key.private_numbers()
    public = numbers.public_numbers
    private = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    pub = {"n": format(public.n, "x"), "e": format(public.e, "x")}
    return private, pub


def _make_case(tmp_path: Path, *, version: str = "9.9.9", channel: str = "stable") -> dict:
    feed = tmp_path / "feed"
    feed.mkdir()
    artifact = feed / f"RamC-{version}.exe"
    artifact.write_bytes(b"MZ-AP99-" + version.encode("ascii") + b"-" + b"x" * 48)
    manifest = upd.build_manifest(
        version,
        upd.assets_from_paths([artifact], ["exe"]),
        channel=channel,
        notes="AP99 测试更新",
    )
    private, public = _rsa_keypair()
    signed = upd.sign_manifest(manifest, private)
    manifest_path = feed / "manifest.json"
    manifest_path.write_text(json.dumps(signed), encoding="utf-8")
    trust = tmp_path / "trust.json"
    key_id, error = upd.trust_key(public, "ap99", path=trust)
    assert not error and key_id == signed["signature"]["key_id"]

    installed = tmp_path / "installed"
    installed.mkdir()
    target = installed / "RamC.exe"
    target.write_bytes(b"OLD-EXE")
    return {
        "feed": feed,
        "artifact": artifact,
        "manifest": manifest_path,
        "trust": trust,
        "target": target,
        "key_id": key_id,
    }


def _fake_result(**overrides: Any) -> SimpleNamespace:
    base: Dict[str, Any] = {
        "ok": True,
        "status": "up_to_date",
        "channel": "stable",
        "feed_dir": r"C:\updates",
        "error": "",
        "preview": None,
        "manifest_path": None,
        "asset_path": None,
        "asset_check": None,
        "checked": "",
        "rejections": [],
        "bytes_verified": 0,
        "elapsed_ms": 5,
        "budget_exceeded": False,
        "can_install": False,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_update_audit_bounded_rotation_bad_lines_and_schema(tmp_path: Path) -> None:
    log = tmp_path / "data" / "update_audit.jsonl"
    first = update_audit.record_update_event(
        "check",
        feed=str(tmp_path / "feed"),
        channel="stable",
        status="up_to_date",
        version="0.68.0",
        bytes_verified=12,
        elapsed_ms=3,
        trigger="manual",
        detail="x" * 1000,
        path=log,
        max_bytes=520,
    )
    assert first is not None
    assert len(first["detail"]) <= update_audit.AUDIT_MAX_DETAIL_CHARS
    second = update_audit.record_update_event(
        "stage",
        feed=str(tmp_path / "feed"),
        channel="stable",
        status="ok",
        version="9.9.9",
        target=str(tmp_path / "RamC.exe"),
        detail=str(tmp_path / "updates" / "pending-9.9.9"),
        path=log,
        max_bytes=520,
    )
    assert second is not None
    assert log.is_file() and log.stat().st_size <= 520
    backup = log.with_name(log.name + ".1")
    assert backup.is_file() and backup.stat().st_size <= 520

    # 追加坏行与截断行：加载器必须跳过坏数据并保留合法记录
    with log.open("ab") as stream:
        stream.write(b"{not-json}\n{\"schema\":\"ramc/update-audit\"")
        stream.write(b"\n{\"schema\":\"other\",\"action\":\"check\"}\n")
    records = update_audit.load_update_audit(log)
    assert [record["action"] for record in records] == ["stage"]
    assert records[0]["version"] == "9.9.9"
    assert update_audit.latest_check(log) is None
    assert len(update_audit.load_update_audit(log, limit=1)) == 1

    # 审计摘要只保留白名单字段，不记录资产内容 / 清单正文
    rec = update_audit.record_check_result(
        _fake_result(status="update_available", can_install=True, preview=SimpleNamespace(version="9.9.9")),
        trigger="auto",
        path=log,
    )
    assert rec is not None
    assert rec["action"] == "check" and rec["trigger"] == "auto"
    assert rec["version"] == "9.9.9" and rec["can_install"] is True
    for forbidden in ("assets", "manifest", "notes", "payload", "content"):
        assert forbidden not in rec
    assert update_audit.latest_check(log) is not None
    assert update_audit.record_update_event("unknown", path=log) is None


def test_update_audit_rejects_link_like_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "update_audit.jsonl"
    log.write_text("KEEP\n", encoding="utf-8")
    real = update_audit._is_link_like

    def fake(path: Path) -> bool:
        if Path(path) == log:
            return True
        return real(path)

    monkeypatch.setattr(update_audit, "_is_link_like", fake)
    assert update_audit.record_update_event("check", status="up_to_date", path=log) is None
    assert log.read_text(encoding="utf-8") == "KEEP\n"
    assert update_audit.load_update_audit(log) == []


def test_settings_no_change_does_not_save_or_emit(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.settings import SettingsPage

    i18n.set_language("zh-CN")
    assert config.set("update.channel", "stable")
    assert config.set("update.feed_dir", str(tmp_path / "feed"))
    page = SettingsPage(config)
    qtbot.addWidget(page)
    emitted: List[int] = []
    page.behaviorChanged.connect(lambda: emitted.append(1))
    calls: List[Tuple[str, Any]] = []
    original_set = config.set

    def tracked_set(key: str, value: Any) -> bool:
        calls.append((key, value))
        return original_set(key, value)

    monkeypatch.setattr(config, "set", tracked_set)
    sentinel = _fake_result(status="update_available", can_install=True)
    page._last_update_result = sentinel

    # 文本未变（含首尾空白差异）不写盘、不 emit，也不清掉已有结果
    page.edt_update_feed.setText(f"  {tmp_path / 'feed'}  ")
    page._on_update_feed_edited()
    assert emitted == [] and calls == []
    assert page._last_update_result is sentinel

    # 通道未变：分段控件被归一化回原值，不写盘、不 emit
    page.seg_update_channel.changed.emit(0)
    assert emitted == [] and calls == []
    assert page._last_update_result is sentinel

    # 实际变化：写盘 + emit 一次，并复位检查结果
    page.edt_update_feed.setText(str(tmp_path / "other-feed"))
    page._on_update_feed_edited()
    assert len(emitted) == 1
    assert calls == [("update.feed_dir", str(tmp_path / "other-feed"))]
    assert page._last_update_result is None

    page.seg_update_channel.changed.emit(1)
    assert len(emitted) == 2
    assert calls[-1] == ("update.channel", "beta")
    assert page._last_update_result is None


def test_settings_check_records_audit_and_shows_last_check_four_languages(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.settings import SettingsPage

    audit_log = tmp_path / "update_audit.jsonl"
    monkeypatch.setattr(update_audit, "audit_path", lambda: audit_log)
    i18n.set_language("zh-CN")
    assert config.set("update.feed_dir", r"C:\updates")
    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert page.lbl_update_last.text() == i18n.tr("尚未检查过更新")

    result = _fake_result(status="up_to_date", elapsed_ms=7)
    page._update_check_generation = 1
    page._update_check_running = True
    page._on_update_check_done(1, result)
    assert page._last_update_result is result
    records = update_audit.load_update_audit(audit_log)
    assert len(records) == 1 and records[0]["action"] == "check"
    assert records[0]["trigger"] == "manual" and records[0]["status"] == "up_to_date"
    assert "上次检查：" in page.lbl_update_last.text()
    assert "已是最新版本" in page.lbl_update_last.text()

    expected_prefix = {
        "zh-CN": "上次检查：",
        "zh-TW": "上次檢查：",
        "en": "Last check:",
        "ja": "前回の確認：",
    }
    try:
        for locale, prefix in expected_prefix.items():
            i18n.set_language(locale)
            page._retranslate_update_card()
            text = page.lbl_update_last.text()
            assert prefix in text and "7" not in text[:0]
            assert i18n.tr("尚未检查过更新") != ""
    finally:
        i18n.set_language("zh-CN")


def test_settings_stage_apply_rollback_record_audit(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from app.ui.settings import SettingsPage

    audit_log = tmp_path / "update_audit.jsonl"
    monkeypatch.setattr(update_audit, "audit_path", lambda: audit_log)
    case = _make_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    assert config.set("update.feed_dir", str(case["feed"]))
    assert config.set("update.channel", "stable")
    page = SettingsPage(config)
    qtbot.addWidget(page)
    page._update_updates_dir_override = tmp_path / "updates"
    monkeypatch.setattr(page, "_current_update_target", lambda: case["target"])
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)

    result = page.check_update_now()
    assert result.can_install
    page._on_update_stage_clicked()
    staged = upd.load_staged_update(case["target"], tmp_path / "updates")
    assert staged is not None

    monkeypatch.setattr(upd, "launch_apply", lambda *args, **kwargs: (4321, ""))
    page._on_update_apply_clicked()

    backups = tmp_path / "updates" / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup_file = backups / "RamC.exe.1.bak"
    backup_file.write_bytes(b"OLD-EXE")
    monkeypatch.setattr(
        upd, "rollback_update", lambda *args, **kwargs: (backup_file, "")
    )
    page._on_update_rollback_clicked()

    records = update_audit.load_update_audit(audit_log)
    actions = [record["action"] for record in records]
    assert actions == ["check", "stage", "apply", "rollback"]
    by_action = {record["action"]: record for record in records}
    assert by_action["check"]["status"] == "update_available"
    assert by_action["stage"]["status"] == "ok" and by_action["stage"]["version"] == "9.9.9"
    assert by_action["apply"]["status"] == "launched" and by_action["apply"]["pid"] == 4321
    assert by_action["rollback"]["status"] == "ok"
    assert Path(by_action["rollback"]["backup"]).name == "RamC.exe.1.bak"
    raw = audit_log.read_text(encoding="utf-8")
    assert "AP99 测试更新" not in raw


def test_mainwindow_config_change_resets_and_debounces(
    main_window, config, qtbot, tmp_path: Path
) -> None:

    feed_a = tmp_path / "feed-a"
    feed_b = tmp_path / "feed-b"
    feed_a.mkdir()
    feed_b.mkdir()
    assert config.set("update.feed_dir", str(feed_a))
    assert config.set("update.auto_update", True)
    assert config.set("update.channel", "stable")
    main_window._update_config_signature = main_window._current_update_config_signature()
    main_window.UPDATE_CONFIG_DEBOUNCE_MS = 30
    calls: List[int] = []
    main_window._auto_check_update = lambda: calls.append(1)

    # 无变化：不重置状态、不排检查
    main_window._update_checked = True
    main_window._last_update_result = _fake_result()
    main_window._last_update_notified = "marker"
    main_window._sync_update_config_after_change()
    assert main_window._update_checked is True
    assert main_window._last_update_result is not None
    assert main_window._last_update_notified == "marker"
    assert calls == []

    # 配置实际变化：复位自动检查状态，并在 2 秒（测试缩短）防抖后触发一次检查
    assert config.set("update.feed_dir", str(feed_b))
    main_window._sync_update_config_after_change()
    assert main_window._update_checked is False
    assert main_window._last_update_result is None
    assert main_window._last_update_notified == ""
    assert main_window._update_debounce_pending is True
    assert calls == []

    # 防抖窗口内再次修改：只有最后一次触发，不能排队两次检查
    assert config.set("update.channel", "beta")
    main_window._sync_update_config_after_change()
    token_after_b = main_window._update_debounce_token
    assert main_window._update_debounce_pending is True
    qtbot.waitUntil(lambda: calls == [1], timeout=1500)
    qtbot.wait(120)
    assert calls == [1]
    assert main_window._update_debounce_pending is False
    # 过期 token 的回调必须被丢弃
    main_window._run_debounced_update_check(token_after_b - 1)
    assert calls == [1]

    # 关闭自动检查：只复位并让待执行防抖失效，不再触发后台检查
    main_window._update_checked = True
    assert config.set("update.auto_update", False)
    main_window._sync_update_config_after_change()
    assert main_window._update_checked is False
    assert main_window._update_debounce_pending is False
    qtbot.wait(80)
    assert calls == [1]
    assert update_channel.auto_check_enabled(config) is False


def test_mainwindow_auto_result_updates_audit_and_settings_card(
    main_window, config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit_log = tmp_path / "update_audit.jsonl"
    monkeypatch.setattr(update_audit, "audit_path", lambda: audit_log)
    assert config.set("update.feed_dir", r"C:\updates")
    i18n.set_language("zh-CN")
    page = main_window.settings_page
    qtbot.addWidget(page)
    main_window._apply_auto_update_result(_fake_result(status="up_to_date", elapsed_ms=9))
    records = update_audit.load_update_audit(audit_log)
    assert len(records) == 1
    assert records[0]["action"] == "check" and records[0]["trigger"] == "auto"
    assert "上次检查：" in page.lbl_update_last.text()
    assert "已是最新版本" in page.lbl_update_last.text()
    assert page._last_update_result is not None


def test_cli_check_update_records_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    from app.core import cli

    case = _make_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    code = cli.handle(
        [
            "RamC",
            "--data-dir",
            str(data_dir),
            "--check-update",
            str(case["feed"]),
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "update_available"
    audit_log = data_dir / "update_audit.jsonl"
    assert audit_log.is_file()
    records = update_audit.load_update_audit(audit_log)
    assert len(records) == 1
    assert records[0]["action"] == "check" and records[0]["trigger"] == "cli"
    assert records[0]["status"] == "update_available"


def test_privacy_docs_and_four_language_update_audit_prompts() -> None:
    privacy = (ROOT / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
    for keyword in ("update_audit.jsonl", "更新审计", "不记录清单", "512 KB"):
        assert keyword in privacy
    expected = {
        "zh-CN": ("上次检查：", "尚未检查过更新"),
        "zh-TW": ("上次檢查：", "尚未檢查過更新"),
        "en": ("Last check:", "No update check has been run yet"),
        "ja": ("前回の確認：", "更新確認はまだ実行されていません"),
    }
    try:
        for locale, (prefix, never) in expected.items():
            i18n.set_language(locale)
            rendered = i18n.tr(
                "上次检查：{time} · {summary}",
                time="2026-12-21 10:00:00",
                summary="summary",
            )
            assert rendered.startswith(prefix) and "2026-12-21" in rendered
            assert i18n.tr("尚未检查过更新") == never
            verified = i18n.tr(
                "发现已验签更新 {version}（{channel} 通道）",
                version="1.2.3",
                channel="stable",
            )
            assert "1.2.3" in verified
    finally:
        i18n.set_language("zh-CN")