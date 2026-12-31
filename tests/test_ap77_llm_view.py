"""AP77（v0.68.0）：本地 LLM / GPU 统一视图、预估、对比与趋势接线测试。"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import List, Optional

from PySide6.QtCore import Qt

from app.core import llm, llm_view
from app.core.attribution import EVENT_LLM_LOAD, EVENT_LLM_UNLOAD
from app.core.llm import (
    GpuInfo,
    GpuProcess,
    LlmSnapshot,
    LoadedModel,
    ProviderState,
    ServiceProcess,
    UnloadResult,
)
from app.core.trend_store import TrendStore
from app.ui.components.llm_card import LlmCard


def _state(
    models: Optional[List[LoadedModel]] = None,
    *,
    reachable: bool = True,
    processes: Optional[List[ServiceProcess]] = None,
) -> ProviderState:
    return ProviderState(
        "ollama",
        "Ollama",
        port=11434,
        reachable=reachable,
        models=list(models or []),
        processes=list(processes or []),
    )


def _snapshot(
    models: Optional[List[LoadedModel]] = None,
    *,
    reachable: bool = True,
    gpu_used: Optional[int] = 4096,
    gpu_total: int = 8192,
    gpu_processes: tuple = (),
) -> LlmSnapshot:
    gpu = (
        GpuInfo("NVIDIA GeForce RTX 4060", gpu_used, gpu_total, gpu_processes)
        if gpu_used is not None
        else None
    )
    return LlmSnapshot(
        enabled=True,
        providers=[_state(models, reachable=reachable)],
        gpu=gpu,
        scanned_ts=100.0,
    )


def _models() -> List[LoadedModel]:
    return [
        LoadedModel(
            "ollama",
            "qwen3:8b",
            size_bytes=6 * 2**30,
            vram_bytes=4 * 2**30,
            detail="8.0B · Q4_K_M",
        ),
        LoadedModel("ollama", "llama3:8b", size_bytes=5 * 2**30),
    ]


# ----------------------------------------------------------------------
# 卸载前预估
# ----------------------------------------------------------------------
def test_estimate_unload_models_and_comfyui():
    snap = _snapshot(_models())
    est = llm_view.estimate_unload(snap, "ollama")
    assert est is not None
    assert est.count == 2 and est.all_models
    assert est.memory_bytes == 11 * 2**30 and est.vram_bytes == 4 * 2**30
    text = llm_view.format_estimate(est)
    assert "全部卸载预计释放" in text and "内存 11.0 GB" in text and "显存 4.0 GB" in text

    one = llm_view.estimate_unload(snap, "ollama", ["qwen3:8b"])
    assert one is not None and one.count == 1 and not one.all_models
    assert "卸载这 1 个模型预计释放" in llm_view.format_estimate(one)

    comfy = LlmSnapshot(
        enabled=True,
        providers=[ProviderState("comfyui", "ComfyUI", port=8188, reachable=True)],
        gpu=GpuInfo("RTX 4060", 3072, 8192),
    )
    comfy_est = llm_view.estimate_unload(comfy, "comfyui")
    assert comfy_est is not None
    assert "预计释放显存与缓存" in llm_view.format_estimate(comfy_est)
    assert "3.0 GB" in llm_view.format_estimate(comfy_est)

    assert llm_view.estimate_unload(None, "ollama") is None
    assert llm_view.estimate_unload(_snapshot(_models(), reachable=False), "ollama") is None
    assert llm_view.format_estimate(None) == ""


# ----------------------------------------------------------------------
# 卸载前后对比
# ----------------------------------------------------------------------
def test_compare_unload_verified_and_failed_reasons():
    before = _snapshot(_models(), gpu_used=6000)
    after = _snapshot([_models()[1]], gpu_used=2048)
    ok = llm_view.compare_unload(
        "ollama", ["qwen3:8b"], before, after, UnloadResult("ollama", 1, 1, 0)
    )
    assert ok.verified and ok.reason == "verified"
    assert ok.freed_ids == ("qwen3:8b",)
    assert ok.memory_freed_bytes == 6 * 2**30
    assert ok.vram_freed_bytes == 4 * 2**30
    assert ok.gpu_delta_mb == 6000 - 2048
    text = llm_view.format_comparison(ok)
    assert "已确认释放 1 个模型" in text and "结果：已验证" in text
    assert "整卡显存" in text and "释放" in text

    still = llm_view.compare_unload("ollama", ["qwen3:8b"], before, before)
    assert not still.verified and still.reason == "models_remain"
    assert still.remaining_ids == ("qwen3:8b",)
    assert "未验证" in llm_view.format_comparison(still)

    down = llm_view.compare_unload("ollama", ["qwen3:8b"], before, _snapshot([], reachable=False))
    assert not down.verified and down.reason == "provider_unreachable"
    assert "卸载后服务不可达" in llm_view.format_comparison(down)

    missing = llm_view.compare_unload("ollama", ["qwen3:8b"], None, after)
    assert not missing.verified and missing.reason == "snapshot_missing"
    assert "缺少卸载前快照" in llm_view.format_comparison(missing)

    wrong_id = llm_view.compare_unload("ollama", ["not-loaded"], before, before)
    assert not wrong_id.verified and wrong_id.reason == "no_model_removed"
    assert "未观察到请求的模型被移除" in llm_view.format_comparison(wrong_id)


def test_compare_unload_comfyui_requires_gpu_readings():
    before = LlmSnapshot(
        enabled=True,
        providers=[ProviderState("comfyui", "ComfyUI", port=8188, reachable=True)],
        gpu=GpuInfo("RTX 4060", 6000, 8192),
    )
    after = LlmSnapshot(
        enabled=True,
        providers=[ProviderState("comfyui", "ComfyUI", port=8188, reachable=True)],
        gpu=GpuInfo("RTX 4060", 2000, 8192),
    )
    comp = llm_view.compare_unload("comfyui", [], before, after)
    assert comp.verified and comp.reason == "verified" and comp.gpu_delta_mb == 4000
    text = llm_view.format_comparison(comp)
    assert "ComfyUI" in text and "显存下降 3.9 GB" in text

    no_gpu = llm_view.compare_unload(
        "comfyui",
        [],
        before,
        LlmSnapshot(
            enabled=True,
            providers=[ProviderState("comfyui", "ComfyUI", port=8188, reachable=True)],
        ),
    )
    assert not no_gpu.verified and no_gpu.reason == "gpu_unavailable"
    assert "缺少卸载前后的显存读数" in llm_view.format_comparison(no_gpu)

    flat = llm_view.compare_unload("comfyui", [], before, before)
    assert not flat.verified and flat.reason == "no_vram_drop"
    assert "整卡显存未下降" in llm_view.format_comparison(flat)


# ----------------------------------------------------------------------
# GPU 进程与扫描归属
# ----------------------------------------------------------------------
def test_query_gpu_parses_processes_with_bounded_second_call(monkeypatch):
    monkeypatch.setattr(llm, "_find_nvidia_smi", lambda: "nvidia-smi")
    monkeypatch.setattr(llm, "_pid_process_name", lambda pid: "ollama.exe")
    calls: List[List[str]] = []

    def fake_run(args, **kwargs):
        calls.append(list(args))
        if "--query-compute-apps=pid,used_memory" in args:
            return SimpleNamespace(
                returncode=0,
                stdout="1234, 3072\n2345, 512\n1234, 256\n",
            )
        return SimpleNamespace(returncode=0, stdout="RTX 4060, 4096, 8192\n")

    monkeypatch.setattr(llm.subprocess, "run", fake_run)
    gpu = llm.query_gpu()
    assert gpu is not None
    assert gpu.processes == (
        GpuProcess(1234, "ollama.exe", 3328),
        GpuProcess(2345, "ollama.exe", 512),
    )
    assert len(calls) == 2
    formatted = llm_view.format_gpu_processes(gpu)
    assert "显存进程" in formatted and "PID 1234" in formatted and "3.2 GB" in formatted


def test_query_gpu_process_failure_keeps_total(monkeypatch):
    monkeypatch.setattr(llm, "_find_nvidia_smi", lambda: "nvidia-smi")

    def fake_run(args, **kwargs):
        if "--query-compute-apps=pid,used_memory" in args:
            raise TimeoutError("slow apps")
        return SimpleNamespace(returncode=0, stdout="RTX 4060, 1024, 8192\n")

    monkeypatch.setattr(llm.subprocess, "run", fake_run)
    gpu = llm.query_gpu()
    assert gpu == GpuInfo("RTX 4060", 1024, 8192)


def test_scan_llm_attaches_process_reader_and_degrades():
    def fetcher(provider: str, port: int, timeout: float) -> ProviderState:
        return ProviderState(
            provider, llm.PROVIDER_NAMES[provider], port=port, reachable=provider == "ollama"
        )

    def reader(ports: dict) -> dict:
        assert ports == {"ollama": 11434}
        return {"ollama": [ServiceProcess(4321, "ollama.exe", 512.0, 400.0)]}

    snap = llm.scan_llm(
        {"enabled": True, "show_gpu": False},
        fetcher=fetcher,
        process_reader=reader,
    )
    state = next(p for p in snap.providers if p.provider == "ollama")
    assert state.processes == [ServiceProcess(4321, "ollama.exe", 512.0, 400.0)]
    text = llm_view.format_processes(state.processes)
    assert "ollama.exe" in text and "PID 4321" in text and "512 MB" in text

    def boom(ports: dict) -> dict:
        raise RuntimeError("no access")

    snap2 = llm.scan_llm(
        {"enabled": True, "show_gpu": False},
        fetcher=fetcher,
        process_reader=boom,
    )
    state2 = next(p for p in snap2.providers if p.provider == "ollama")
    assert state2.processes == []


# ----------------------------------------------------------------------
# 趋势库与洞察汇总
# ----------------------------------------------------------------------
def test_trend_store_record_llm_and_build_insight(tmp_path):
    store = TrendStore(str(tmp_path / "trend.db"))
    try:
        t1 = 1_800_000_000.0
        snap1 = _snapshot(_models(), gpu_used=4096)
        assert store.record_llm(snap1, now=t1) is True
        assert store.record_llm(snap1, now=t1 + 10) is False
        rows = store.llm_series(t1 - 60, t1 + 60)
        assert len(rows) == 1
        assert rows[0].provider == "ollama" and rows[0].model_count == 2
        assert abs(rows[0].memory_mb - 11 * 1024) < 1
        assert abs(rows[0].vram_mb - 4 * 1024) < 1
        gpus = store.gpu_series(t1 - 60, t1 + 60)
        assert len(gpus) == 1 and gpus[0].used_mb == 4096

        t2 = t1 + 120
        snap2 = _snapshot([], gpu_used=1024)
        assert store.record_llm(snap2, now=t2) is True
        assert len(store.gpu_series(t1 - 60, t2 + 60)) == 2
        assert store.stats().llm_rows == 2 and store.stats().gpu_rows == 2

        assert store.add_event(t1 + 5, EVENT_LLM_LOAD, "llm:ollama", "qwen3:8b", "Ollama", 6144)
        assert store.add_event(t2 - 5, EVENT_LLM_UNLOAD, "llm:ollama", "qwen3:8b", "Ollama", 6144)
        insight = llm_view.build_insight(store, now=t2 + 60)
        assert insight.trend is not None
        assert insight.trend.load_events == 1 and insight.trend.unload_events == 1
        assert insight.trend.load_mb == 6144.0
        assert len(insight.recent_events) == 2
        summary = llm_view.format_trend_summary(insight)
        assert "近 24 小时" in summary and "事件：加载 1 次 / 卸载 1 次" in summary
        events_text = llm_view.format_events(insight.recent_events)
        assert "最近事件" in events_text and "qwen3:8b" in events_text
        assert "Ollama" in events_text
    finally:
        store.close()


def test_build_insight_handles_empty_store(tmp_path):
    store = TrendStore(str(tmp_path / "empty.db"))
    try:
        insight = llm_view.build_insight(store, now=1_800_000_000.0)
        assert insight.trend is None and insight.recent_events == ()
        assert llm_view.format_trend_summary(insight) == ""
        assert llm_view.format_events(insight.recent_events) == ""
        assert llm_view.build_insight(None).trend is None
    finally:
        store.close()


# ----------------------------------------------------------------------
# UI 卡片
# ----------------------------------------------------------------------
def test_llm_card_renders_unified_view_sections(qtbot, tmp_path):
    card = LlmCard()
    qtbot.addWidget(card)
    snap = _snapshot(
        _models(),
        gpu_used=4096,
        gpu_processes=(GpuProcess(1234, "ollama.exe", 3072),),
    )
    snap.providers[0].processes = [ServiceProcess(4321, "ollama.exe", 512.0, 400.0)]
    card.set_snapshot(snap)
    joined = " ".join(label.text() for label in card.findChildren(type(card.lbl_summary)))
    assert "进程归属" in joined and "PID 4321" in joined
    assert "显存进程" in joined and "PID 1234" in joined
    assert "全部卸载预计释放" in joined and "内存 11.0 GB" in joined

    store = TrendStore(str(tmp_path / "ui.db"))
    try:
        store.record_llm(snap, now=100.0)
        store.add_event(101.0, EVENT_LLM_LOAD, "llm:ollama", "qwen3:8b", "Ollama", 6144)
        card.set_insight(llm_view.build_insight(store, now=200.0))
    finally:
        store.close()
    assert "近 24 小时" in card.lbl_trend.text() and card.lbl_trend.isVisibleTo(card)
    assert "qwen3:8b" in card.lbl_events.text() and card.lbl_events.isVisibleTo(card)
    assert card.lbl_trend.textFormat() == Qt.TextFormat.PlainText
    assert card.lbl_events.textFormat() == Qt.TextFormat.PlainText

    comp = llm_view.compare_unload(
        "ollama", ["qwen3:8b"], snap, _snapshot([_models()[1]], gpu_used=2048)
    )
    card.set_comparison(comp)
    assert (
        "卸载前后对比" in card.lbl_comparison.text()
        and "结果：已验证" in card.lbl_comparison.text()
    )
    assert card.lbl_comparison.textFormat() == Qt.TextFormat.PlainText
    card.set_comparison(None)
    assert not card.lbl_comparison.isVisibleTo(card)


# ----------------------------------------------------------------------
# 主窗口接线
# ----------------------------------------------------------------------
def test_main_window_scan_done_records_trend_and_compares_unload(main_window, qtbot):
    w = main_window
    before = _snapshot(_models(), gpu_used=6000)
    w._llm_last_snapshot = before
    w._llm_generation = 7
    w._llm_unload_context = (
        "ollama",
        ["qwen3:8b"],
        before,
        UnloadResult("ollama", requested=1, ok=1, failed=0),
    )
    w.trend_store.add_event(time.time(), EVENT_LLM_LOAD, "llm:ollama", "qwen3:8b", "Ollama", 6144)
    after = _snapshot([_models()[1]], gpu_used=2048)
    w._on_llm_scan_done((7, after))
    assert w.dashboard.llm_card.lbl_comparison.isVisibleTo(w.dashboard.llm_card)
    assert "结果：已验证" in w.dashboard.llm_card.lbl_comparison.text()
    assert "qwen3:8b" in w.dashboard.llm_card.lbl_events.text()
    assert w.dashboard.llm_card.lbl_trend.text()
    assert w.trend_store.stats().llm_rows >= 1


def test_main_window_unload_done_attaches_result_for_later_compare(main_window):
    w = main_window
    before = _snapshot(_models(), gpu_used=6000)
    w._llm_last_snapshot = before
    w._llm_unload_context = ("ollama", ["qwen3:8b"], before, None)
    w._on_llm_unload_done(UnloadResult("ollama", requested=1, ok=1, failed=0))
    assert w._llm_unload_context is not None
    assert w._llm_unload_context[3] is not None
    assert w._llm_unload_context[3].ok == 1
    w._on_llm_unload_done("bad-payload")
    assert w._llm_unload_context is None


def test_main_window_slow_llm_scan_runs_in_background(main_window, monkeypatch, qtbot):
    w = main_window
    gate = threading.Event()
    started = threading.Event()

    def slow_scan(section):
        started.set()
        gate.wait(2.0)
        return _snapshot(_models(), gpu_used=2048)

    monkeypatch.setattr(w, "isVisible", lambda: True)
    monkeypatch.setattr(llm, "scan_llm", slow_scan)
    t0 = time.monotonic()
    try:
        assert w._request_llm_refresh(force=True) is True
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5, elapsed
        assert started.wait(1.0)
        assert w._llm_scanning is True
        gate.set()
        qtbot.waitUntil(lambda: not w._llm_scanning, timeout=2000)
        assert w.dashboard.llm_card.lbl_summary.text()
    finally:
        gate.set()
