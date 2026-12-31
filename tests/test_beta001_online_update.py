"""beta0.0.1 新功能：在线更新、安装版识别、社区入口与首启欢迎弹窗。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any, Dict

import pytest

from app.core import github_update, i18n, install_info, project_links
from app.core.constants import APP_VERSION


class _FakeResponse:
    def __init__(self, data: bytes, url: str) -> None:
        self._data = data
        self._url = url
        self._stream = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_args: Any) -> None:
        return None


def _release(
    tag: str, *, prerelease: bool = False, asset_suffix: str = "Setup.exe"
) -> Dict[str, Any]:
    version = tag.lstrip("v")
    if version.startswith("beta"):
        version = version[4:]
    name = f"RamC-{tag.lstrip('v')}-{asset_suffix}"
    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": prerelease,
        "name": tag,
        "body": "release notes",
        "html_url": f"https://github.com/acme/ramc/releases/tag/{tag}",
        "published_at": "2026-12-21T00:00:00Z",
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://github.com/acme/ramc/releases/download/{tag}/{name}",
                "size": 123,
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": f"https://github.com/acme/ramc/releases/download/{tag}/SHA256SUMS.txt",
                "size": 100,
            },
        ],
    }


def test_project_links_placeholder_and_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RAMC_GITHUB_REPO", raising=False)
    assert project_links.repo_configured() is True
    assert project_links.github_repo_url() == "https://github.com/2275JiDanke/RamC"
    monkeypatch.setenv("RAMC_GITHUB_REPO", "OWNER/REPO")
    assert project_links.repo_configured() is False
    assert "OWNER/REPO" in project_links.github_repo_url()
    monkeypatch.setenv("RAMC_GITHUB_REPO", "acme/ramc")
    assert project_links.repo_configured() is True
    assert project_links.github_repo_url() == "https://github.com/acme/ramc"
    assert project_links.github_releases_url().endswith("/releases")
    assert project_links.github_issues_url().endswith("/issues")
    assert project_links.github_donate_url().endswith("#打赏支持")
    monkeypatch.delenv("RAMC_FEEDBACK_QQ_GROUP", raising=False)
    assert project_links.feedback_qq_group() == "121280571"
    monkeypatch.setenv("RAMC_FEEDBACK_QQ_GROUP", "https://qm.qq.com/q/demo")
    assert project_links.feedback_qq_group() == "https://qm.qq.com/q/demo"
    monkeypatch.delenv("RAMC_FEEDBACK_TELEGRAM_URL", raising=False)
    assert project_links.feedback_telegram_url() == "https://t.me/RamC_11223"
    monkeypatch.setenv("RAMC_FEEDBACK_TELEGRAM_URL", "https://t.me/demo")
    assert project_links.feedback_telegram_url() == "https://t.me/demo"


def test_install_info_distinguishes_installed_portable_and_source(tmp_path: Path) -> None:
    installed_dir = tmp_path / "installed"
    installed_dir.mkdir()
    installed_exe = installed_dir / "RamC.exe"
    installed_exe.write_bytes(b"exe")
    (installed_dir / "uninstall.ps1").write_text("x", encoding="utf-8")
    (installed_dir / "Uninstall.cmd").write_text("x", encoding="utf-8")
    assert (
        install_info.detect_build_kind(installed_exe, registered_dirs=[])
        == install_info.BUILD_INSTALLED
    )
    assert install_info.install_dir_for(installed_exe) == installed_dir.resolve()

    portable_dir = tmp_path / "portable"
    portable_dir.mkdir()
    portable_exe = portable_dir / "RamC.exe"
    portable_exe.write_bytes(b"exe")
    assert (
        install_info.detect_build_kind(portable_exe, registered_dirs=[])
        == install_info.BUILD_PORTABLE
    )
    assert (
        install_info.detect_build_kind(portable_exe, registered_dirs=[portable_dir])
        == install_info.BUILD_INSTALLED
    )
    assert install_info.detect_build_kind(None) == install_info.BUILD_SOURCE


def test_check_latest_selects_highest_compatible_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = [
        _release("vbeta0.1.2", prerelease=True, asset_suffix="Setup.zip"),
        _release("vbeta0.0.2", prerelease=True),
        _release("v0.1.3", prerelease=False),
        {
            "tag_name": "v9.9.9",
            "draft": True,
            "prerelease": False,
            "assets": [],
        },
    ]
    import json

    raw = json.dumps(payload).encode("utf-8")
    seen = []

    def fake_urlopen(request, timeout=0.0):
        url = request.full_url
        seen.append(url)
        return _FakeResponse(raw, url)

    monkeypatch.setattr(github_update, "_urlopen", fake_urlopen)
    assert APP_VERSION == "beta0.1.0"

    beta = github_update.check_latest("beta", repository="acme/ramc")
    assert beta.ok and beta.status == "update_available"
    assert beta.version == "0.1.3"  # 最高版本且 beta 通道接收稳定版
    assert beta.asset_name == "RamC-0.1.3-Setup.exe"
    assert beta.checksum_url.endswith("SHA256SUMS.txt")
    assert seen and seen[0].startswith("https://api.github.com/repos/acme/ramc/releases")

    # 稳定通道对 beta 构建：没有稳定版时回退到测试版（0.1.0 > 0.0.2）
    payload_no_stable = [it for it in payload if it["tag_name"] != "v0.1.3"]
    raw = json.dumps(payload_no_stable).encode("utf-8")
    stable = github_update.check_latest("stable", repository="acme/ramc")
    assert stable.status == "update_available" and stable.version == "0.1.2"

    # 已是最新
    payload_old = [_release("vbeta0.0.1", prerelease=True)]
    raw = json.dumps(payload_old).encode("utf-8")
    uptodate = github_update.check_latest("beta", repository="acme/ramc")
    assert uptodate.ok and uptodate.status == "up_to_date"

    # 稳定通道下当前 beta 构建遇到同版本/更旧 beta 发布，应判定为已是最新而非没有发布
    stable_uptodate = github_update.check_latest("stable", repository="acme/ramc")
    assert stable_uptodate.ok and stable_uptodate.status == "up_to_date"


def test_check_latest_unconfigured_and_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAMC_GITHUB_REPO", "OWNER/REPO")
    info = github_update.check_latest("beta")
    assert info.ok is False and info.status == "unconfigured"

    def fail(request, timeout=0.0):
        raise OSError("offline")

    monkeypatch.setattr(github_update, "_urlopen", fail)
    info = github_update.check_latest("beta", repository="acme/ramc")
    assert info.ok is False and info.status == "network_error"
    assert "offline" in info.error


def test_download_and_prepare_verifies_sha256_and_extracts_setup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    exe_bytes = b"fake-installer-content"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("RamC-beta0.1.2-Setup.exe", exe_bytes)
    zip_bytes = buf.getvalue()
    asset_name = "RamC-beta0.1.2-Setup.zip"
    digest = hashlib.sha256(zip_bytes).hexdigest()
    checksum_text = f"{digest}  {asset_name}\n".encode()
    base = "https://github.com/acme/ramc/releases/download/vbeta0.1.2/"
    responses = {
        base + "SHA256SUMS.txt": checksum_text,
        base + asset_name: zip_bytes,
    }

    def fake_urlopen(request, timeout=0.0):
        url = request.full_url
        return _FakeResponse(responses[url], url)

    monkeypatch.setattr(github_update, "_urlopen", fake_urlopen)
    info = github_update.OnlineUpdateInfo(
        ok=True,
        status="update_available",
        channel="beta",
        current_version=APP_VERSION,
        version="0.1.2",
        asset_name=asset_name,
        asset_url=base + asset_name,
        asset_size=len(zip_bytes),
        checksum_url=base + "SHA256SUMS.txt",
    )
    prepared = github_update.download_and_prepare(info, tmp_path / "online")
    assert prepared.ok is True, prepared.error
    assert prepared.sha256 == digest
    installer = Path(prepared.installer_path)
    assert installer.name == "RamC-beta0.1.2-Setup.exe"
    assert installer.read_bytes() == exe_bytes

    # 校验值不一致：拒绝并删除下载包
    responses[base + "SHA256SUMS.txt"] = ("0" * 64 + f"  {asset_name}\n").encode("utf-8")
    bad = github_update.download_and_prepare(info, tmp_path / "online_bad")
    assert bad.ok is False
    assert "SHA-256" in bad.error
    assert not (tmp_path / "online_bad" / asset_name).exists()


def test_apply_prepared_update_rejects_portable_and_writes_helper(
    tmp_path: Path,
) -> None:
    installer_bytes = b"installer"
    installer_sha = hashlib.sha256(installer_bytes).hexdigest()
    prepared = github_update.PreparedUpdate(
        ok=True,
        installer_path=str(tmp_path / "RamC-beta0.0.11-Setup.exe"),
        asset_name="RamC-beta0.0.11-Setup.exe",
        sha256=installer_sha,
        size=len(installer_bytes),
        version="0.0.11",
    )
    Path(prepared.installer_path).write_bytes(installer_bytes)

    portable_dir = tmp_path / "portable"
    portable_dir.mkdir()
    portable_exe = portable_dir / "RamC.exe"
    portable_exe.write_bytes(b"exe")
    pid, error = github_update.apply_prepared_update(
        prepared, portable_exe, wait_pid=123, helper_dir=tmp_path / "helpers", launch=False
    )
    assert pid is None
    assert "便携版" in error

    installed_dir = tmp_path / "installed"
    installed_dir.mkdir()
    installed_exe = installed_dir / "RamC.exe"
    installed_exe.write_bytes(b"exe")
    (installed_dir / "uninstall.ps1").write_text("x", encoding="utf-8")
    (installed_dir / "Uninstall.cmd").write_text("x", encoding="utf-8")
    monkeypatch_helpers = tmp_path / "helpers"
    pid, error = github_update.apply_prepared_update(
        prepared, installed_exe, wait_pid=123, helper_dir=monkeypatch_helpers, launch=False
    )
    assert pid is None and error == ""
    script = monkeypatch_helpers / "apply_online_update.ps1"
    assert script.is_file()
    text = script.read_text(encoding="utf-8-sig")
    assert "--silent" in text and str(installed_dir) in text
    assert "WaitForExit" in text
    assert installer_sha in text.lower()


def test_online_update_settings_async_and_external_links(
    config, qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ui.settings import SettingsPage

    i18n.set_language("zh-CN")
    assert config.set("update.auto_update", True)
    info = github_update.OnlineUpdateInfo(
        ok=True,
        status="update_available",
        channel="beta",
        current_version=APP_VERSION,
        version="0.1.2",
        asset_name="RamC-beta0.1.2-Setup.exe",
        asset_url="https://github.com/acme/ramc/releases/download/vbeta0.1.2/RamC-beta0.1.2-Setup.exe",
        asset_size=1024,
        release_url="https://github.com/acme/ramc/releases/tag/vbeta0.1.2",
    )
    monkeypatch.setattr(github_update, "check_latest", lambda channel="beta", **_kw: info)
    page = SettingsPage(config)
    qtbot.addWidget(page)
    page._online_build_kind = install_info.BUILD_INSTALLED
    page.btn_online_update_check.click()
    assert page._online_check_running is True
    qtbot.waitUntil(lambda: not page._online_check_running, timeout=5000)
    assert "0.1.2" in page.lbl_online_update_state.text()
    assert page.btn_online_update_install.isEnabled() is True

    # 便携版：发现更新时不允许点击软件内安装
    page._online_build_kind = install_info.BUILD_PORTABLE
    page._refresh_online_state()
    assert "便携版" in page.lbl_online_update_state.text()
    assert page.btn_online_update_install.isEnabled() is False

    opened = []
    shown = []
    monkeypatch.setattr(page, "_open_external_url", lambda url: opened.append(url) or True)
    monkeypatch.setattr(page, "_show_update_info", lambda title, body: shown.append((title, body)))
    monkeypatch.delenv("RAMC_GITHUB_REPO", raising=False)
    monkeypatch.delenv("RAMC_FEEDBACK_QQ_GROUP", raising=False)
    monkeypatch.delenv("RAMC_FEEDBACK_TELEGRAM_URL", raising=False)
    page.btn_project_github.click()
    page.btn_project_feedback.click()
    page.btn_project_donate.click()
    page.btn_project_qq.click()
    page.btn_project_telegram.click()
    assert opened[0].endswith("/2275JiDanke/RamC")
    assert opened[1].endswith("/2275JiDanke/RamC/issues")
    assert opened[2].endswith("#打赏支持")
    assert opened[3] == "https://t.me/RamC_11223"
    assert shown and "121280571" in shown[0][1]


def test_welcome_dialog_two_exit_choices_and_persistence(config, qtbot) -> None:
    from app.ui.welcome_dialog import WelcomeDialog, should_show_welcome

    i18n.set_language("zh-CN")
    assert should_show_welcome(config) is True
    first = WelcomeDialog(config)
    qtbot.addWidget(first)
    first.btn_close_once.click()
    assert first.dismissed_forever is False
    assert config.get("meta.welcome_notice_dismissed") is False
    assert should_show_welcome(config) is True
    first.close()

    second = WelcomeDialog(config)
    qtbot.addWidget(second)
    second.btn_never.click()
    assert second.dismissed_forever is True
    assert config.get("meta.welcome_notice_dismissed") is True
    assert should_show_welcome(config) is False


def test_mainwindow_online_auto_check_only_notifies(
    config, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from app.ui.main_window import MainWindow

    monkeypatch.delenv("RAMC_GITHUB_REPO", raising=False)
    monkeypatch.setenv("RAMC_GITHUB_REPO", "acme/ramc")
    assert config.set("update.feed_dir", "")
    assert config.set("update.auto_update", True)
    info = github_update.OnlineUpdateInfo(
        ok=True,
        status="update_available",
        channel="beta",
        current_version=APP_VERSION,
        version="0.1.2",
        asset_name="RamC-beta0.1.2-Setup.zip",
        asset_url="https://github.com/acme/ramc/releases/download/vbeta0.1.2/RamC-beta0.1.2-Setup.zip",
    )
    monkeypatch.setattr(github_update, "check_latest", lambda channel="beta", **_kw: info)
    messages = []
    notifications = []
    fake = SimpleNamespace(
        _quitting=False,
        config=config,
        _update_checked=False,
        _last_online_result=None,
        _last_online_notified="",
        _update_check_running=False,
        _update_check_generation=0,
        _online_check_bridge=None,
        _settings_page=None,
        status_strip=SimpleNamespace(show_message=lambda text, ms=0: messages.append(text)),
        _notify=lambda *args, **kwargs: notifications.append(args),
    )

    def forbid(*_args, **_kwargs):
        raise AssertionError("自动在线检查不应下载或安装")

    monkeypatch.setattr(github_update, "download_and_prepare", forbid)
    monkeypatch.setattr(github_update, "apply_prepared_update", forbid)
    MainWindow._auto_check_update(fake)  # type: ignore[arg-type]
    assert fake._update_checked is True
    assert fake._last_online_result is info
    assert messages and "0.1.2" in messages[0]
    assert notifications and notifications[0][1] == "发现可用更新"
    MainWindow._auto_check_update(fake)  # type: ignore[arg-type]
    assert len(messages) == 1 and len(notifications) == 1


def test_new_online_catalog_strings_translated_to_all_locales() -> None:
    samples = [
        "检查在线更新",
        "下载并安装更新…",
        "仅关闭这次弹窗",
        "以后不再弹出",
        "发现新版本 v{version}（{channel} 通道）：点击「下载并安装更新…」下载并校验后自动安装",
    ]
    try:
        for locale in ("zh-TW", "en", "ja"):
            i18n.set_language(locale)
            for text in samples:
                translated = i18n.tr(text, version="0.1.0", channel="beta")
                assert translated and translated != text
    finally:
        i18n.set_language("zh-CN")
