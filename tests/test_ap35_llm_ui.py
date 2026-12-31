"""AP35（v0.54.0）：本地模型卡片、设置卡与主窗口接线测试。"""

from __future__ import annotations

from typing import List

from PySide6.QtWidgets import QLabel, QPushButton

from app.core import llm
from app.core.llm import GpuInfo, LlmSnapshot, LoadedModel, ProviderState, UnloadResult
from app.ui.components.llm_card import LlmCard
from app.ui.settings import SettingsPage


def _snapshot() -> LlmSnapshot:
    return LlmSnapshot(
        enabled=True,
        scanned_ts=100.0,
        gpu=GpuInfo("NVIDIA GeForce RTX 4060", 2048, 8188),
        providers=[
            ProviderState(
                "ollama",
                "Ollama",
                port=11434,
                reachable=True,
                models=[
                    LoadedModel(
                        "ollama",
                        "qwen3:8b",
                        size_bytes=6 * 2**30,
                        vram_bytes=4 * 2**30,
                        detail="8.0B · Q4_K_M",
                    ),
                    LoadedModel("ollama", "llama3:8b", size_bytes=5 * 2**30),
                ],
            ),
            ProviderState(
                "lmstudio",
                "LM Studio",
                port=1234,
                reachable=True,
                models=[LoadedModel("lmstudio", "qwen/qwen3-8b", display_name="Qwen3 8B")],
            ),
            ProviderState(
                "comfyui", "ComfyUI", port=8188, reachable=True, note="ComfyUI 不提供清单"
            ),
        ],
    )


def _button(card: LlmCard, text: str) -> QPushButton:
    for button in card.findChildren(QPushButton):
        if button.text() == text:
            return button
    raise AssertionError(f"找不到按钮 {text}")


def _buttons(card: LlmCard, text: str) -> List[QPushButton]:
    return [b for b in card.findChildren(QPushButton) if b.text() == text]


def _labels(card: LlmCard) -> List[str]:
    return [label.text() for label in card.findChildren(QLabel)]


# ----------------------------------------------------------------------
# 控制台卡片
# ----------------------------------------------------------------------
def test_llm_card_renders_providers_models_and_gpu(qtbot):
    card = LlmCard()
    qtbot.addWidget(card)
    assert "待扫描" in card.chip_state.text()
    assert "点击右上角刷新" in " ".join(_labels(card))

    card.set_snapshot(_snapshot())
    texts = _labels(card)
    joined = " ".join(texts)
    assert "Ollama" in joined and "LM Studio" in joined and "ComfyUI" in joined
    assert "qwen3:8b" in joined and "Qwen3 8B" in joined
    assert "占用 6.0 GB" in joined and "显存 4.0 GB" in joined and "8.0B · Q4_K_M" in joined
    assert "已加载 3 个模型" in card.chip_state.text()
    assert "已加载 3 个模型" in card.lbl_summary.text()
    assert "RTX 4060" in card.lbl_gpu.text() and card.lbl_gpu.isVisibleTo(card)
    assert "释放显存" in " ".join(b.text() for b in card.findChildren(QPushButton))
    assert len(_buttons(card, "全部卸载（2）")) == 1


def test_llm_card_unload_signals(qtbot):
    card = LlmCard()
    qtbot.addWidget(card)
    card.set_snapshot(_snapshot())
    single: List[tuple] = []
    bulk: List[tuple] = []
    card.unloadRequested.connect(lambda p, m: single.append((p, m)))
    card.unloadAllRequested.connect(lambda p, ids: bulk.append((p, list(ids))))

    _button(card, "全部卸载（2）").click()
    assert bulk == [("ollama", ["qwen3:8b", "llama3:8b"])]

    # 顺序：[ollama 模型1, ollama 模型2, lmstudio 模型, comfyui 释放]
    unload_buttons = _buttons(card, "卸载")
    assert len(unload_buttons) == 3
    unload_buttons[1].click()
    unload_buttons[2].click()
    assert single == [("ollama", "llama3:8b"), ("lmstudio", "qwen/qwen3-8b")]

    _button(card, "释放显存").click()
    assert single[-1] == ("comfyui", "")


def test_llm_card_disabled_and_unreachable_states(qtbot):
    card = LlmCard()
    qtbot.addWidget(card)
    snap = LlmSnapshot(
        enabled=False,
        providers=[
            ProviderState("ollama", "Ollama", enabled=False, port=11434, note="本地模型管理已关闭"),
            ProviderState(
                "lmstudio", "LM Studio", enabled=False, port=1234, note="本地模型管理已关闭"
            ),
            ProviderState(
                "comfyui", "ComfyUI", enabled=False, port=8188, note="本地模型管理已关闭"
            ),
        ],
    )
    card.set_snapshot(snap)
    assert card.chip_state.text() == "已关闭"
    assert "本地模型管理已关闭" in card.lbl_summary.text()
    assert not card.lbl_gpu.isVisibleTo(card)
    assert not _buttons(card, "卸载")
    assert "本地模型管理已关闭" in " ".join(_labels(card))

    down = LlmSnapshot(
        enabled=True,
        providers=[
            ProviderState("ollama", "Ollama", port=11434, error="未运行或端口未开放"),
            ProviderState("lmstudio", "LM Studio", port=1234, note="已在设置中关闭", enabled=False),
        ],
    )
    card.set_snapshot(down)
    joined = " ".join(_labels(card))
    assert "端口 11434" in joined and "未运行或端口未开放" in joined
    assert "已在设置中关闭" in joined
    assert card.chip_state.text() == "未检测到服务"


def test_llm_card_scanning_disables_buttons_and_theme_replay(qtbot):
    card = LlmCard()
    qtbot.addWidget(card)
    card.set_snapshot(_snapshot())
    card.set_scanning(True)
    assert card.chip_state.text() == "扫描中"
    assert not card.btn_refresh.isEnabled()
    assert all(not b.isEnabled() for b in _buttons(card, "卸载"))
    card.set_scanning(False)
    assert card.btn_refresh.isEnabled()
    assert all(b.isEnabled() for b in _buttons(card, "卸载"))
    assert "已加载 3 个模型" in card.chip_state.text()

    card.apply_theme()
    assert "qwen3:8b" in " ".join(_labels(card))
    assert len(_buttons(card, "卸载")) == 3


def test_llm_card_message_and_scan_failed(qtbot):
    card = LlmCard()
    qtbot.addWidget(card)
    assert not card.lbl_message.isVisibleTo(card)
    card.set_message("Ollama：已卸载 / 释放 1 项")
    assert card.lbl_message.isVisibleTo(card)
    assert "已卸载" in card.lbl_message.text()
    card.set_scan_failed("扫描失败：boom")
    assert card.btn_refresh.isEnabled()
    assert "扫描失败" in card.lbl_message.text()


def test_dashboard_wires_llm_card_signals(config, qtbot):
    from app.core.scanner import AgentScanner
    from app.ui.dashboard import DashboardPage

    page = DashboardPage(config, AgentScanner(config))
    qtbot.addWidget(page)
    assert hasattr(page, "llm_card")
    seen: List[tuple] = []
    page.llmRefreshRequested.connect(lambda: seen.append(("refresh",)))
    page.llmUnloadRequested.connect(lambda p, m: seen.append(("unload", p, m)))
    page.llmUnloadAllRequested.connect(lambda p, ids: seen.append(("all", p, list(ids))))
    page.set_llm_snapshot(_snapshot())
    assert "已加载 3 个模型" in page.llm_card.lbl_summary.text()
    page.llm_card.btn_refresh.click()
    _buttons(page.llm_card, "卸载")[0].click()
    _buttons(page.llm_card, "全部卸载（2）")[0].click()
    assert ("refresh",) in seen
    assert ("unload", "ollama", "qwen3:8b") in seen
    assert ("all", "ollama", ["qwen3:8b", "llama3:8b"]) in seen

    page.set_llm_scanning(True)
    assert page.llm_card.chip_state.text() == "扫描中"
    page.set_llm_scan_failed("扫描失败：x")
    assert page.llm_card.btn_refresh.isEnabled()
    page.set_llm_message("hi")
    assert page.llm_card.lbl_message.text() == "hi"


# ----------------------------------------------------------------------
# 设置页
# ----------------------------------------------------------------------
def test_settings_llm_card_defaults_and_bindings(config, qtbot):
    page = SettingsPage(config)
    qtbot.addWidget(page)
    assert hasattr(page, "lbl_llm_status")
    assert page.spin_llm_ollama_port.value() == 11434
    assert page.spin_llm_lmstudio_port.value() == 1234
    assert page.spin_llm_comfyui_port.value() == 8188
    assert page.sw_llm_ollama.isChecked()
    status = page.lbl_llm_status.text()
    assert "127.0.0.1:11434" in status and "127.0.0.1:1234" in status and "127.0.0.1:8188" in status

    changed: List[bool] = []
    page.behaviorChanged.connect(lambda: changed.append(True))
    page.spin_llm_ollama_port.setValue(11500)
    assert config.get("llm.ollama_port") == 11500
    assert "127.0.0.1:11500" in page.lbl_llm_status.text()
    assert changed

    page.sw_llm_lmstudio.toggle()
    assert config.get("llm.lmstudio_enabled") is False
    assert "LM Studio 已关闭" in page.lbl_llm_status.text()

    page.sw_llm_ollama.toggle()
    assert config.get("llm.ollama_enabled") is False

    # 总开关关闭：不再探测，状态行说明已关闭
    page.sw_llm_enabled.toggle()
    assert config.get("llm.enabled") is False
    assert "已关闭" in page.lbl_llm_status.text()


def test_settings_llm_gpu_and_timeout_controls(config, qtbot):
    page = SettingsPage(config)
    qtbot.addWidget(page)
    page.sw_llm_show_gpu.toggle()
    assert config.get("llm.show_gpu") is False
    assert page.lbl_llm_status.text()


# ----------------------------------------------------------------------
# 主窗口接线
# ----------------------------------------------------------------------
def test_main_window_scan_done_generation_and_snapshot(main_window, monkeypatch):
    w = main_window
    w._llm_generation = 3
    w._llm_scanning = True
    stale = _snapshot()
    w._on_llm_scan_done((2, stale))
    assert w._llm_scanning is True
    assert w.dashboard.llm_card._snapshot is None

    snap = _snapshot()
    w._on_llm_scan_done((3, snap))
    assert w._llm_scanning is False
    assert w.dashboard.llm_card._snapshot is snap
    assert "已加载 3 个模型" in w.dashboard.llm_card.lbl_summary.text()

    w._llm_generation = 4
    w._on_llm_scan_done((4, ("error", "boom")))
    assert "扫描失败" in w.dashboard.llm_card.lbl_message.text()


def test_main_window_hidden_does_not_scan_and_disabled_is_instant(main_window, monkeypatch):
    w = main_window
    assert not w.isVisible()
    calls: List[object] = []

    def fake_scan(section):
        calls.append(section)
        if not bool(section.get("enabled", True)):
            return LlmSnapshot(
                enabled=False,
                providers=[ProviderState("ollama", "Ollama", enabled=False, port=11434)],
            )
        return _snapshot()

    monkeypatch.setattr(llm, "scan_llm", fake_scan)
    assert w._request_llm_refresh(force=True) is False
    assert calls == []

    w.config.set("llm.enabled", False)
    assert w._request_llm_refresh(force=True) is False
    assert len(calls) == 1
    assert w.dashboard.llm_card.chip_state.text() == "已关闭"

    w._on_llm_refresh_clicked()
    assert "已关闭" in w.status_strip.message.text() or "关闭" in w.status_strip.message.text()


def test_main_window_config_change_updates_settings_and_llm_card(main_window, config):
    w = main_window
    page = w.settings_page
    assert page is not None
    w.config.set("llm.ollama_port", 11555)
    w._on_llm_config_changed()
    assert "127.0.0.1:11555" in page.lbl_llm_status.text()

    w.config.set("llm.enabled", False)
    w._on_llm_config_changed()
    assert w.dashboard.llm_card.chip_state.text() == "已关闭"
    assert "已关闭" in page.lbl_llm_status.text()


def test_main_window_unload_done_ok_and_failed(main_window):
    w = main_window
    w._on_llm_unload_done(UnloadResult("ollama", requested=1, ok=1, failed=0))
    assert w._llm_unloading is False
    assert "已卸载 / 释放 1 项" in w.dashboard.llm_card.lbl_message.text()
    assert "Ollama" in w.status_strip.message.text()

    w._on_llm_unload_done(
        UnloadResult("lmstudio", requested=1, ok=0, failed=1, messages=["HTTP 500"])
    )
    assert "卸载失败" in w.dashboard.llm_card.lbl_message.text()
    assert w.dashboard.llm_card.btn_refresh.isEnabled()

    w._on_llm_unload_done("bad-payload")
    assert "结果格式异常" in w.dashboard.llm_card.lbl_message.text()


def test_main_window_unload_refuses_when_disabled(main_window):
    w = main_window
    w.config.set("llm.enabled", False)
    w._on_llm_unload_all("ollama", ["qwen3:8b"])
    assert w._llm_unloading is False
    assert "已关闭" in w.status_strip.message.text() or "开启" in w.status_strip.message.text()


def test_main_window_llm_timer_hidden_noop(main_window, monkeypatch):
    w = main_window
    calls: List[object] = []
    monkeypatch.setattr(llm, "scan_llm", lambda section: calls.append(section) or _snapshot())
    w._on_llm_timer()
    assert calls == [] and w._llm_generation == 0
