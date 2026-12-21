"""AP96（P0）：更新检查异步化与总资源预算回归测试。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Dict, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import cli, i18n, update_channel  # noqa: E402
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


def _write_signed_manifest(
    feed: Path,
    trust_path: Path,
    *,
    version: str,
    private: Dict[str, str],
    public: Dict[str, str],
    manifest_name: str,
    corrupt: bool = False,
    trusted: bool = True,
) -> Tuple[Path, Path]:
    artifact = feed / f"RamC-{version}.exe"
    artifact.write_bytes(b"MZ-AP96-" + version.encode("ascii") + b"-" + b"x" * 32)
    manifest = upd.build_manifest(
        version,
        upd.assets_from_paths([artifact], ["exe"]),
        channel="stable",
        notes="AP96 测试",
    )
    signed = upd.sign_manifest(manifest, private)
    manifest_path = feed / manifest_name
    manifest_path.write_text(json.dumps(signed), encoding="utf-8")
    if trusted and not trust_path.exists():
        key_id, error = upd.trust_key(public, "ap96", path=trust_path)
        assert not error and key_id == signed["signature"]["key_id"]
    if corrupt:
        data = bytearray(artifact.read_bytes())
        data[-1] ^= 0xFF
        artifact.write_bytes(bytes(data))
    return manifest_path, artifact


def _single_case(tmp_path: Path) -> dict:
    feed = tmp_path / "feed"
    feed.mkdir()
    trust = tmp_path / "trust.json"
    private, public = _rsa_keypair()
    manifest, artifact = _write_signed_manifest(
        feed,
        trust,
        version="9.9.9",
        private=private,
        public=public,
        manifest_name="manifest.json",
    )
    return {
        "feed": feed,
        "trust": trust,
        "manifest": manifest,
        "artifact": artifact,
        "private": private,
        "public": public,
    }


def test_check_feed_reports_budget_usage_and_payload_fields(tmp_path: Path) -> None:
    case = _single_case(tmp_path)
    result = update_channel.check_feed(
        case["feed"], "stable", trust_path=case["trust"]
    )
    assert result.status == "update_available" and result.can_install
    assert result.budget_exceeded is False
    assert result.bytes_verified == case["artifact"].stat().st_size
    assert result.elapsed_ms >= 0
    payload = result.to_payload()
    assert payload["bytes_verified"] == result.bytes_verified
    assert payload["elapsed_ms"] == result.elapsed_ms
    assert payload["budget_exceeded"] is False


def test_check_feed_byte_budget_stops_before_hashing(tmp_path: Path) -> None:
    case = _single_case(tmp_path)
    result = update_channel.check_feed(
        case["feed"],
        "stable",
        trust_path=case["trust"],
        max_bytes_verified=4,
    )
    assert result.status == "budget_exceeded"
    assert result.budget_exceeded is True
    assert not result.ok and not result.can_install
    assert result.preview is None and result.asset_check is None
    assert result.bytes_verified == 0
    assert any(item["status"] == "budget_exceeded" for item in result.rejections)


def test_check_feed_candidate_budget_prevents_partial_result(tmp_path: Path) -> None:
    feed = tmp_path / "feed"
    feed.mkdir()
    trust = tmp_path / "trust.json"
    private, public = _rsa_keypair()
    # 最高版本资产被篡改，次高版本有效；默认只允许验证 1 个候选时不能
    # 悄悄退回到另一个候选并给出可安装结果。
    _write_signed_manifest(
        feed,
        trust,
        version="9.9.10",
        private=private,
        public=public,
        manifest_name="a-highest.json",
        corrupt=True,
    )
    _write_signed_manifest(
        feed,
        trust,
        version="9.9.9",
        private=private,
        public=public,
        manifest_name="b-lower.json",
    )

    limited = update_channel.check_feed(
        feed, "stable", trust_path=trust, max_candidates_verified=1
    )
    assert limited.status == "budget_exceeded"
    assert limited.budget_exceeded is True
    assert not limited.can_install and limited.preview is None
    statuses = [item["status"] for item in limited.rejections]
    assert "asset_invalid" in statuses and "budget_exceeded" in statuses
    assert limited.bytes_verified > 0

    allowed = update_channel.check_feed(
        feed, "stable", trust_path=trust, max_candidates_verified=2
    )
    assert allowed.status == "update_available" and allowed.can_install
    assert allowed.preview is not None and allowed.preview.version == "9.9.9"


def test_check_feed_deadline_budget_stops_after_slow_verify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _single_case(tmp_path)
    original = upd.verify_asset

    def slow_verify(preview, asset_path, asset_name=None):
        time.sleep(0.25)
        return original(preview, asset_path, asset_name)

    monkeypatch.setattr(upd, "verify_asset", slow_verify)
    result = update_channel.check_feed(
        case["feed"], "stable", trust_path=case["trust"], deadline_s=0.1
    )
    assert result.status == "budget_exceeded"
    assert result.budget_exceeded is True
    assert not result.can_install and result.preview is None
    assert result.elapsed_ms >= 150
    assert any(item["status"] == "budget_exceeded" for item in result.rejections)


def test_verify_asset_deadline_context_aborts_read(tmp_path: Path) -> None:
    case = _single_case(tmp_path)
    preview = upd.load_manifest(case["manifest"], trust_path=case["trust"])
    assert preview.can_apply
    with upd.verify_deadline(time.monotonic() - 1.0):
        check = upd.verify_asset(preview, case["artifact"], case["artifact"].name)
    assert not check.ok
    assert check.budget_exceeded is True
    assert "时间预算" in check.error


def test_cli_check_update_json_includes_budget_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    case = _single_case(tmp_path)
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
    assert payload["bytes_verified"] == case["artifact"].stat().st_size
    assert isinstance(payload["elapsed_ms"], int)
    assert payload["budget_exceeded"] is False


def test_budget_status_text_localized_in_four_languages() -> None:
    result = update_channel.UpdateFeedResult(
        ok=False,
        status="budget_exceeded",
        bytes_verified=12,
        elapsed_ms=34,
        budget_exceeded=True,
        error=update_channel.BUDGET_ERROR,
    )
    try:
        for locale in ("zh-CN", "zh-TW", "en", "ja"):
            i18n.set_language(locale)
            text = i18n.tr(
                "更新检查超出资源预算，已停止并拒绝安装（已校验 {bytes} B，耗时 {elapsed} ms）",
                bytes=result.bytes_verified,
                elapsed=result.elapsed_ms,
            )
            assert "12" in text and "34" in text
            assert "资源预算" not in text or locale in ("zh-CN", "zh-TW")
    finally:
        i18n.set_language("zh-CN")


def test_settings_check_click_runs_in_background_and_updates_when_done(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.settings import SettingsPage

    i18n.set_language("zh-CN")
    case = _single_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    assert config.set("update.feed_dir", str(case["feed"]))
    original = upd.verify_asset

    def slow_verify(preview, asset_path, asset_name=None):
        time.sleep(0.35)
        return original(preview, asset_path, asset_name)

    monkeypatch.setattr(upd, "verify_asset", slow_verify)
    page = SettingsPage(config)
    qtbot.addWidget(page)

    started = time.monotonic()
    page.btn_update_check.click()
    click_elapsed = time.monotonic() - started
    assert click_elapsed < 0.2  # 慢资产校验不能阻塞 GUI 线程
    assert page._update_check_running is True
    assert page.btn_update_check.isEnabled() is False
    assert page.btn_update_check.text() == i18n.tr("正在检查…")
    assert page.lbl_update_state.text() == i18n.tr("正在检查本地更新源…")

    qtbot.waitUntil(lambda: not page._update_check_running, timeout=5000)
    assert page._last_update_result is not None
    assert page._last_update_result.can_install is True
    assert page.btn_update_check.isEnabled() is True
    assert page.btn_update_check.text() == i18n.tr("检查更新")
    assert "9.9.9" in page.lbl_update_state.text()
    assert not (tmp_path / "updates").exists()


def test_settings_closed_discards_late_async_result(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    from app.ui.settings import SettingsPage

    case = _single_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    assert config.set("update.feed_dir", str(case["feed"]))
    original = upd.verify_asset

    def slow_verify(preview, asset_path, asset_name=None):
        time.sleep(0.25)
        return original(preview, asset_path, asset_name)

    monkeypatch.setattr(upd, "verify_asset", slow_verify)
    page = SettingsPage(config)
    qtbot.addWidget(page)
    page.btn_update_check.click()
    assert page._update_check_running is True
    page.close()
    assert page._update_check_closed is True
    qtbot.wait(400)
    # 迟到结果必须被 generation / closed 守卫丢弃，不能写回已关闭页面
    assert page._last_update_result is None

    # 页面真正销毁后，后台线程 emit 也必须被 emit_if_alive 吞掉而不是抛异常
    other = SettingsPage(config)
    other.btn_update_check.click()
    other.close()
    other.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qtbot.wait(400)


def test_settings_retranslate_updates_dynamic_update_status(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.settings import SettingsPage

    case = _single_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    assert config.set("update.feed_dir", str(case["feed"]))
    page = SettingsPage(config)
    qtbot.addWidget(page)
    try:
        i18n.set_language("zh-CN")
        result = page.check_update_now()
        assert result.can_install
        assert "不会自动安装" in page.lbl_update_state.text()
        i18n.set_language("en")
        page._retranslate_update_card()
        text = page.lbl_update_state.text()
        assert "9.9.9" in text
        assert "will not install automatically" in text
    finally:
        i18n.set_language("zh-CN")


def test_mainwindow_auto_check_runs_in_background_and_drops_stale(
    main_window, config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _single_case(tmp_path)
    monkeypatch.setattr(upd, "trusted_keys_path", lambda: case["trust"])
    assert config.set("update.feed_dir", str(case["feed"]))
    assert config.set("update.auto_update", True)
    assert config.set("update.channel", "stable")
    original = upd.verify_asset

    def slow_verify(preview, asset_path, asset_name=None):
        time.sleep(0.3)
        return original(preview, asset_path, asset_name)

    monkeypatch.setattr(upd, "verify_asset", slow_verify)
    started = time.monotonic()
    main_window._auto_check_update()
    assert time.monotonic() - started < 0.2
    assert main_window._update_check_running is True
    qtbot.waitUntil(lambda: main_window._update_checked, timeout=5000)
    assert main_window._update_check_running is False
    assert main_window._last_update_result is not None
    assert main_window._last_update_result.can_install is True
    assert not (tmp_path / "updates").exists()

    # 新一次检查开始后旧 generation 的结果必须被丢弃
    main_window._update_checked = False
    main_window._last_update_result = None
    main_window._last_update_notified = ""
    main_window._auto_check_update()
    old_generation = main_window._update_check_generation
    main_window._update_check_generation += 1
    main_window._update_check_running = False
    qtbot.wait(400)
    assert main_window._update_checked is False
    assert main_window._last_update_result is None
    assert old_generation < main_window._update_check_generation