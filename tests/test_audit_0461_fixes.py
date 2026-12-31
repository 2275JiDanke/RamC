"""0.46.0 安全审计与深度回归审查报告的回归用例（R1~R5）。"""

from __future__ import annotations

import zipfile
from typing import Any, List

from app.core import datadir, diagnostic
from app.core.config import Config


# ---------- R1 外观模式 / 密度切换必须真正换肤 ----------
def test_appearance_mode_and_density_emit_theme_changed(main_window) -> None:
    page = main_window.settings_page
    page.config.set("ui.theme_mode", "light")
    page.discard_appearance_draft()
    themes: List[int] = []
    behaviors: List[int] = []
    page.themeChanged.connect(lambda: themes.append(1))
    page.behaviorChanged.connect(lambda: behaviors.append(1))

    # AP-171：切换只进草稿，点击「应用」才写盘并统一换肤
    page._on_mode_changed(0)  # dark
    assert page.config.get("ui.theme_mode") == "light"
    assert not themes and not behaviors
    assert page._apply_appearance_draft() is True
    assert page.config.get("ui.theme_mode") == "dark"
    assert len(themes) == 1 and len(behaviors) == 0

    page._on_density_changed(0)  # compact
    assert page.config.get("ui.density") != "compact"
    assert page._apply_appearance_draft() is True
    assert page.config.get("ui.density") == "compact"
    assert len(themes) == 2 and len(behaviors) == 0


def test_appearance_choice_rolls_back_without_signal_when_save_fails(
    main_window, monkeypatch
) -> None:
    page = main_window.settings_page
    messages: List[str] = []
    themes: List[int] = []
    behaviors: List[int] = []
    page.statusMessage.connect(messages.append)
    page.themeChanged.connect(lambda: themes.append(1))
    page.behaviorChanged.connect(lambda: behaviors.append(1))

    import app.core.config as config_mod

    def fail_save(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(config_mod.store, "save", fail_save)
    old_index = page.seg_mode.currentIndex()
    target = 1 if old_index != 1 else 0

    # 模拟真实点击：控件先切到新档位，再发出 changed → 暂存；点「应用」写盘失败回滚控件。
    page.seg_mode.setCurrentIndex(target, animate=False)
    page._on_mode_changed(target)
    assert page.config.get("ui.theme_mode") != ("dark", "light", "system")[target]
    assert not themes and not behaviors

    assert page._apply_appearance_draft() is False
    assert page.config.get("ui.theme_mode") != ("dark", "light", "system")[target]
    assert page.seg_mode.currentIndex() == old_index
    assert not themes and not behaviors
    assert messages and "失败" in messages[-1]


# ---------- R3 外观页直接 config.set / save 的写盘点失败回滚 ----------
def test_appearance_direct_write_points_roll_back_on_save_failure(main_window, monkeypatch) -> None:
    from app.ui import settings_appearance as appearance_mod

    class _YesBox:
        Yes = 1
        No = 0

        @staticmethod
        def question(*_args: Any, **_kwargs: Any) -> int:
            return 1

    page = main_window.settings_page
    cfg = page.config
    cfg.set("ui.theme_mode", "light")
    cfg.set("ui.accent", "#F97316")
    cfg.set("ui.font_family", "Consolas")
    cfg.set("ui.font_scale", 100)
    cfg.set("ui.density", "compact")
    page._sync_font_combos()
    page.swatches.set_current("#F97316")
    page._accent_committed = "#F97316"
    page.edt_accent.setText("#F97316")

    messages: List[str] = []
    page.statusMessage.connect(messages.append)

    import app.core.config as config_mod

    def fail_save(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(config_mod.store, "save", fail_save)

    # 主题色：暂存不写盘；点「应用」写盘失败时整体回滚
    assert page._apply_accent("#22D3EE") is True
    assert str(cfg.get("ui.accent")).upper() == "#F97316"
    assert page._appearance_draft.has_changes
    assert page._apply_appearance_draft() is False
    assert str(cfg.get("ui.accent")).upper() == "#F97316"
    assert page.swatches._current == "#F97316"
    assert page.edt_accent.text().upper() == "#F97316"
    page.edt_accent.setText("#22D3EE")  # textChanged 先进入草稿做预览
    page._on_accent_hex()  # editingFinished 暂存
    assert str(cfg.get("ui.accent")).upper() == "#F97316"
    assert page._apply_appearance_draft() is False
    assert str(cfg.get("ui.accent")).upper() == "#F97316"
    assert page.swatches._current == "#F97316"
    assert page.edt_accent.text().upper() == "#F97316"

    # 字体恢复默认：暂存后立即走一次统一应用，失败回滚
    page._reset_font()
    assert cfg.get("ui.font_family") == "Consolas"
    assert "Consolas" in page.cmb_font.currentText()

    # 字号滑块：拖动只改草稿，统一应用失败时恢复滑块与标签
    page.sld_scale.setValue(130)
    page._commit_scale()
    assert int(cfg.get("ui.font_scale")) == 100
    assert page.sld_scale.value() == 100
    assert page.lbl_scale.text() == "100%"

    # 恢复默认外观：任一写盘失败都要整体回滚，不能留下半套默认值
    mode_index = page.seg_mode.currentIndex()
    density_index = page.seg_density.currentIndex()
    motion_index = page.seg_motion.currentIndex()
    monkeypatch.setattr(appearance_mod, "QMessageBox", _YesBox)
    page._reset_appearance()
    assert cfg.get("ui.theme_mode") == "light"
    assert str(cfg.get("ui.accent")).upper() == "#F97316"
    assert cfg.get("ui.font_family") == "Consolas"
    assert cfg.get("ui.density") == "compact"
    assert page.seg_mode.currentIndex() == mode_index
    assert page.seg_density.currentIndex() == density_index
    assert page.seg_motion.currentIndex() == motion_index
    assert messages and "失败" in messages[-1]


# ---------- R2 ~ 路径展开顺序 ----------
def test_datadir_tilde_path_expands_before_abspath(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    expected = tmp_path / "rc"
    assert datadir._normalize(r"~\rc") == expected
    assert datadir._normalize("~/rc") == expected
    assert datadir._normalize("rel_dir") == work / "rel_dir"


# ---------- R4 退出预算与强制终止兜底 ----------
def test_cleanup_service_force_terminate_stops_running_worker(qt_application) -> None:
    from app.services.cleanup_service import CleanupService

    class _FakeWorker:
        def __init__(self) -> None:
            self.running = True
            self.terminated = False
            self.waits: List[int] = []

        def isRunning(self) -> bool:  # noqa: N802
            return self.running

        def terminate(self) -> None:
            self.terminated = True
            self.running = False

        def wait(self, wait_ms: int) -> bool:
            self.waits.append(wait_ms)
            return not self.running

    service = CleanupService()
    fake = _FakeWorker()
    service._worker = fake  # type: ignore[assignment]
    service._busy = True
    assert service.force_terminate(100) is True
    assert fake.terminated is True
    assert fake.waits == [100]
    assert service._worker is None
    assert service.busy is False


def test_window_quit_uses_budget_and_force_terminates_stuck_cleanup(
    main_window, monkeypatch
) -> None:
    from app import session

    window = main_window
    calls: List[Any] = []

    def fake_scan(wait_ms: int = 2500) -> bool:
        calls.append(("scan", wait_ms))
        return False

    def fake_cleanup(wait_ms: int = 2500) -> bool:
        calls.append(("cleanup", wait_ms))
        return False

    def fake_force(wait_ms: int = 500) -> bool:
        calls.append(("force", wait_ms))
        return True

    monkeypatch.setattr(window.scan_service, "shutdown", fake_scan)
    monkeypatch.setattr(window.cleanup_service, "shutdown", fake_cleanup)
    monkeypatch.setattr(window.cleanup_service, "force_terminate", fake_force)
    session.clear_user_quit()
    try:
        window._quit("pytest")
    finally:
        session.clear_user_quit()

    assert [name for name, _ in calls[:3]] == ["scan", "cleanup", "force"]
    assert 0 <= calls[0][1] <= 2000
    assert 0 <= calls[1][1] <= 3000
    assert calls[2][1] == 500


# ---------- R5 诊断包命令行脱敏补充 ----------
def test_redact_extra_secret_patterns() -> None:
    cases = [
        (
            'curl -H "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.SUPER.SECRET"',
            ["eyJhbGciOiJIUzI1NiJ9.SUPER.SECRET"],
        ),
        (
            "https://api.example.com/v1?token=URLSECRET123&x=1",
            ["URLSECRET123"],
        ),
        (
            'curl -H "Cookie: session=COOKIESECRET; other=COOKIEOTHER"',
            ["COOKIESECRET", "COOKIEOTHER"],
        ),
        ("FOO_TOKEN=ENVSECRET99 node app.js", ["ENVSECRET99"]),
        (
            "curl -H 'Authorization: Basic dXNlcjpwYXNzd29yZA=='",
            ["dXNlcjpwYXNzd29yZA=="],
        ),
    ]
    outputs: List[str] = []
    for sample, secrets in cases:
        out = diagnostic.redact(sample)
        outputs.append(out)
        for secret in secrets:
            assert secret not in out, f"leaked {secret}: {out}"
        assert "<REDACTED>" in out
    query_out = outputs[1]
    assert "&x=1" in query_out
    header_out = outputs[0]
    assert header_out.startswith('curl -H "Authorization: ') and header_out.endswith('"')
    env_out = outputs[3]
    assert "FOO_TOKEN=" in env_out and "node app.js" in env_out


def test_diagnostic_readme_states_best_effort_redaction(tmp_path) -> None:
    datadir.set_override(tmp_path)
    try:
        config = Config(str(tmp_path / "config.json"))
        pack = diagnostic.build_pack(config, tmp_path / "diag.zip", scan=False)
        with zipfile.ZipFile(pack) as bundle:
            readme = bundle.read("README.txt").decode("utf-8")
        assert "尽力而为" in readme
        assert "Authorization" in readme and "Cookie" in readme
    finally:
        datadir.clear_override()
