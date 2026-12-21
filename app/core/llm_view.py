"""llm_view.py - 本地模型 / 显存统一视图辅助（v0.68.0 / AP77）。

把三件相关但原本分散的信息收拢到一处：
  - 归属：服务端口对应的监听进程、显卡上占用显存的进程；
  - 趋势与事件：复用 TrendStore 的 llm_sample / gpu_sample 与 event_sample，
    把 Ollama / LM Studio / ComfyUI 的加载 / 卸载事件同内存、显存变化放在一起；
  - 卸载：点击前给出释放预估，卸载重扫后给出可验证的前后对比。
所有函数都只做纯计算或只读查询，不启动线程、不发网络请求、不抛异常。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import i18n
from .attribution import EVENT_LLM_LOAD, EVENT_LLM_UNLOAD
from .llm import (
    PROVIDER_NAMES,
    GpuInfo,
    LlmSnapshot,
    LoadedModel,
    ProviderState,
    UnloadResult,
    fmt_size,
)
from .trend_store import EventRecord, GpuPoint, LlmProviderPoint, TrendStore


def _fmt_mb(value_mb: Optional[float]) -> str:
    if value_mb is None:
        return "—"
    try:
        mb = max(0.0, float(value_mb))
    except (TypeError, ValueError):
        return "—"
    return fmt_size(int(round(mb * 1024 * 1024)))


def _provider_state(
    snapshot: Optional[LlmSnapshot], provider: str
) -> Optional[ProviderState]:
    if snapshot is None:
        return None
    for state in snapshot.providers:
        if state.provider == provider:
            return state
    return None


def _gpu_used_mb(snapshot: Optional[LlmSnapshot]) -> Optional[int]:
    if snapshot is None or snapshot.gpu is None:
        return None
    try:
        return max(0, int(snapshot.gpu.used_mb))
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------
# 进程归属
# ----------------------------------------------------------------------
def format_processes(processes: Sequence[Any]) -> str:
    items: List[str] = []
    for proc in processes:
        try:
            pid = int(getattr(proc, "pid", 0) or 0)
            name = str(getattr(proc, "name", "") or f"PID {pid}")
            memory_mb = float(getattr(proc, "memory_mb", 0.0) or 0.0)
        except (TypeError, ValueError):
            continue
        if pid <= 0:
            continue
        if memory_mb > 0:
            items.append(
                i18n.tr(
                    "{name}（PID {pid}，内存 {size}）",
                    name=name,
                    pid=pid,
                    size=_fmt_mb(memory_mb),
                )
            )
        else:
            items.append(i18n.tr("{name}（PID {pid}）", name=name, pid=pid))
    return "、".join(items)


def format_gpu_processes(gpu: Optional[GpuInfo]) -> str:
    if gpu is None:
        return ""
    items: List[str] = []
    for proc in gpu.processes:
        try:
            pid = int(proc.pid)
            used_mb = max(0, int(proc.used_mb))
            name = str(proc.name or f"PID {pid}")
        except (TypeError, ValueError):
            continue
        if pid <= 0:
            continue
        items.append(
            i18n.tr(
                "{name}（PID {pid} · 显存 {size}）",
                name=name,
                pid=pid,
                size=_fmt_mb(float(used_mb)),
            )
        )
    if not items:
        return ""
    return i18n.tr("显存进程：{items}", items="、".join(items))


# ----------------------------------------------------------------------
# 卸载前预估
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class UnloadEstimate:
    provider: str
    model_ids: Tuple[str, ...] = ()
    count: int = 0
    memory_bytes: int = 0
    vram_bytes: int = 0
    gpu_used_mb: int = 0
    gpu_total_mb: int = 0
    all_models: bool = True


def estimate_unload(
    snapshot: Optional[LlmSnapshot],
    provider: str,
    model_ids: Optional[Sequence[str]] = None,
) -> Optional[UnloadEstimate]:
    """点击卸载前估算可释放的内存与显存；没有可估算目标时返回 None。"""
    if snapshot is None or not snapshot.enabled:
        return None
    state = _provider_state(snapshot, provider)
    if state is None or not state.reachable:
        return None
    gpu_used = int(snapshot.gpu.used_mb) if snapshot.gpu is not None else 0
    gpu_total = int(snapshot.gpu.total_mb) if snapshot.gpu is not None else 0
    if provider == "comfyui":
        return UnloadEstimate(
            provider=provider,
            count=1,
            gpu_used_mb=max(0, gpu_used),
            gpu_total_mb=max(0, gpu_total),
            all_models=True,
        )
    all_ids = [model.model_id for model in state.models]
    wanted = [str(mid) for mid in (model_ids or []) if str(mid).strip()]
    wanted_set = set(wanted)
    selected: List[LoadedModel] = (
        [m for m in state.models if m.model_id in wanted_set] if wanted else list(state.models)
    )
    if not selected:
        return None
    return UnloadEstimate(
        provider=provider,
        model_ids=tuple(m.model_id for m in selected),
        count=len(selected),
        memory_bytes=sum(max(0, int(m.size_bytes or 0)) for m in selected),
        vram_bytes=sum(max(0, int(m.vram_bytes or 0)) for m in selected),
        gpu_used_mb=max(0, gpu_used),
        gpu_total_mb=max(0, gpu_total),
        all_models=wanted_set == set(all_ids) if wanted else True,
    )


def format_estimate(estimate: Optional[UnloadEstimate]) -> str:
    if estimate is None:
        return ""
    if estimate.provider == "comfyui":
        if estimate.gpu_total_mb > 0:
            return i18n.tr(
                "预计释放显存与缓存：整卡已用 {used} / {total}",
                used=_fmt_mb(float(estimate.gpu_used_mb)),
                total=_fmt_mb(float(estimate.gpu_total_mb)),
            )
        return i18n.tr("预计释放显存与缓存（未取得显卡占用）")
    numbers: List[str] = []
    if estimate.memory_bytes > 0:
        numbers.append(
            i18n.tr("内存 {size}", size=fmt_size(estimate.memory_bytes))
        )
    if estimate.vram_bytes > 0:
        numbers.append(
            i18n.tr("显存 {size}", size=fmt_size(estimate.vram_bytes))
        )
    if not numbers:
        numbers.append(i18n.tr("占用未上报"))
    joined = " · ".join(numbers)
    if estimate.all_models:
        return i18n.tr("全部卸载预计释放：{numbers}", numbers=joined)
    return i18n.tr(
        "卸载这 {n} 个模型预计释放：{numbers}", n=estimate.count, numbers=joined
    )


# ----------------------------------------------------------------------
# 卸载前后对比
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class UnloadComparison:
    provider: str
    provider_name: str
    requested_ids: Tuple[str, ...] = ()
    freed_ids: Tuple[str, ...] = ()
    remaining_ids: Tuple[str, ...] = ()
    memory_freed_bytes: int = 0
    vram_freed_bytes: int = 0
    gpu_before_mb: Optional[int] = None
    gpu_after_mb: Optional[int] = None
    verified: bool = False
    reason: str = "snapshot_missing"

    @property
    def gpu_delta_mb(self) -> Optional[int]:
        if self.gpu_before_mb is None or self.gpu_after_mb is None:
            return None
        return self.gpu_before_mb - self.gpu_after_mb


def compare_unload(
    provider: str,
    requested_ids: Optional[Sequence[str]],
    before: Optional[LlmSnapshot],
    after: Optional[LlmSnapshot],
    result: Optional[UnloadResult] = None,
) -> UnloadComparison:
    """用卸载前后的快照验证释放结果；缺数据时诚实标为未验证。"""
    name = PROVIDER_NAMES.get(provider, provider)
    deduped: List[str] = []
    for mid in requested_ids or []:
        text = str(mid)
        if text and text not in deduped:
            deduped.append(text)
    if before is None or after is None:
        return UnloadComparison(
            provider=provider,
            provider_name=name,
            requested_ids=tuple(deduped),
            verified=False,
            reason="snapshot_missing",
        )
    before_state = _provider_state(before, provider)
    after_state = _provider_state(after, provider)
    before_models: Dict[str, LoadedModel] = {
        m.model_id: m for m in (before_state.models if before_state is not None else [])
    }
    after_models: Dict[str, LoadedModel] = {
        m.model_id: m for m in (after_state.models if after_state is not None else [])
    }
    gpu_before = _gpu_used_mb(before)
    gpu_after = _gpu_used_mb(after)
    if provider == "comfyui":
        if after_state is None or not after_state.reachable:
            verified, reason = False, "provider_unreachable"
        elif gpu_before is None or gpu_after is None:
            verified, reason = False, "gpu_unavailable"
        elif gpu_after < gpu_before:
            verified, reason = True, "verified"
        else:
            verified, reason = False, "no_vram_drop"
        return UnloadComparison(
            provider=provider,
            provider_name=name,
            requested_ids=(),
            freed_ids=(),
            remaining_ids=(),
            gpu_before_mb=gpu_before,
            gpu_after_mb=gpu_after,
            verified=verified,
            reason=reason,
        )
    target = deduped or list(before_models.keys())
    freed = [
        mid for mid in target if mid in before_models and mid not in after_models
    ]
    remaining = [mid for mid in target if mid in after_models]
    memory_freed = sum(
        max(0, int(before_models[mid].size_bytes or 0)) for mid in freed
    )
    vram_freed = sum(
        max(0, int(before_models[mid].vram_bytes or 0)) for mid in freed
    )
    if not after.enabled or after_state is None or not after_state.reachable:
        verified, reason = False, "provider_unreachable"
        remaining = remaining or list(target)
    elif remaining:
        verified, reason = False, "models_remain"
    elif not freed:
        # 请求卸载的模型本来就不在卸载前快照里，或部分失败但没有模型消失：
        # 都不能把「前后都没有」当成已验证
        verified, reason = False, "no_model_removed"
    else:
        verified, reason = True, "verified"
    return UnloadComparison(
        provider=provider,
        provider_name=name,
        requested_ids=tuple(target),
        freed_ids=tuple(freed),
        remaining_ids=tuple(remaining),
        memory_freed_bytes=memory_freed,
        vram_freed_bytes=vram_freed,
        gpu_before_mb=gpu_before,
        gpu_after_mb=gpu_after,
        verified=verified,
        reason=reason,
    )


def format_comparison(comparison: Optional[UnloadComparison]) -> str:
    if comparison is None:
        return ""
    parts: List[str] = []
    if comparison.provider == "comfyui":
        if comparison.verified and comparison.gpu_delta_mb is not None:
            text = i18n.tr("已确认 ComfyUI 释放请求生效")
            if comparison.gpu_delta_mb > 0:
                text += "，" + i18n.tr(
                    "显存下降 {delta}", delta=_fmt_mb(float(comparison.gpu_delta_mb))
                )
            parts.append(text)
        else:
            parts.append(i18n.tr("ComfyUI 释放请求"))
    elif comparison.freed_ids:
        detail: List[str] = [
            i18n.tr(
                "已确认释放 {n} 个模型", n=len(comparison.freed_ids)
            )
        ]
        if comparison.memory_freed_bytes > 0:
            detail.append(
                i18n.tr("内存 {size}", size=fmt_size(comparison.memory_freed_bytes))
            )
        if comparison.vram_freed_bytes > 0:
            detail.append(
                i18n.tr("显存 {size}", size=fmt_size(comparison.vram_freed_bytes))
            )
        parts.append(" · ".join(detail))
    else:
        parts.append(i18n.tr("未观察到模型被移除"))
    if comparison.gpu_before_mb is not None and comparison.gpu_after_mb is not None:
        before_text = _fmt_mb(float(comparison.gpu_before_mb))
        after_text = _fmt_mb(float(comparison.gpu_after_mb))
        delta = comparison.gpu_delta_mb or 0
        if delta > 0:
            parts.append(
                i18n.tr(
                    "整卡显存 {before} → {after}（释放 {delta}）",
                    before=before_text,
                    after=after_text,
                    delta=_fmt_mb(float(delta)),
                )
            )
        elif delta == 0:
            parts.append(
                i18n.tr(
                    "整卡显存 {before} → {after}（无变化）",
                    before=before_text,
                    after=after_text,
                )
            )
        else:
            parts.append(
                i18n.tr(
                    "整卡显存 {before} → {after}（增加 {delta}）",
                    before=before_text,
                    after=after_text,
                    delta=_fmt_mb(float(-delta)),
                )
            )
    if comparison.reason == "verified":
        parts.append(i18n.tr("结果：已验证"))
    elif comparison.reason == "provider_unreachable":
        parts.append(i18n.tr("结果：未验证（卸载后服务不可达）"))
    elif comparison.reason == "models_remain":
        parts.append(
            i18n.tr(
                "结果：未验证（仍检测到 {n} 个模型）",
                n=len(comparison.remaining_ids),
            )
        )
    elif comparison.reason == "gpu_unavailable":
        parts.append(i18n.tr("结果：未验证（缺少卸载前后的显存读数）"))
    elif comparison.reason == "no_vram_drop":
        parts.append(i18n.tr("结果：未验证（整卡显存未下降）"))
    elif comparison.reason == "no_model_removed":
        parts.append(i18n.tr("结果：未验证（未观察到请求的模型被移除）"))
    else:
        parts.append(i18n.tr("结果：未验证（缺少卸载前快照）"))
    return i18n.tr(
        "卸载前后对比（{name}）：{parts}",
        name=comparison.provider_name,
        parts=" · ".join(parts),
    )


# ----------------------------------------------------------------------
# 趋势与事件
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class LlmTrendSummary:
    sample_count: int = 0
    latest_memory_mb: float = 0.0
    latest_vram_mb: float = 0.0
    peak_memory_mb: float = 0.0
    peak_vram_mb: float = 0.0
    gpu_latest_used_mb: Optional[float] = None
    gpu_peak_used_mb: Optional[float] = None
    load_events: int = 0
    unload_events: int = 0
    load_mb: float = 0.0
    unload_mb: float = 0.0


@dataclass(frozen=True)
class LlmInsight:
    trend: Optional[LlmTrendSummary] = None
    recent_events: Tuple[EventRecord, ...] = ()
    window_hours: int = 24


def _sum_by_bucket(rows: Iterable[LlmProviderPoint]) -> Dict[int, Tuple[float, float, int]]:
    totals: Dict[int, Tuple[float, float, int]] = {}
    for row in rows:
        mem, vram, count = totals.get(row.ts, (0.0, 0.0, 0))
        totals[row.ts] = (
            mem + max(0.0, row.memory_mb),
            vram + max(0.0, row.vram_mb),
            count + max(0, row.model_count),
        )
    return totals


def build_insight(
    store: Optional[TrendStore],
    now: Optional[float] = None,
    hours: int = 24,
    event_limit: int = 5,
) -> LlmInsight:
    """从趋势库汇总最近窗口的模型占用、显存与加载/卸载事件。"""
    if store is None:
        return LlmInsight(window_hours=hours)
    stamp = time.time() if now is None else float(now)
    safe_hours = max(1, min(int(hours), 24 * 30))
    since = stamp - safe_hours * 3600
    try:
        model_rows = store.llm_series(since, stamp)
    except Exception:  # noqa: BLE001
        model_rows = []
    try:
        gpu_rows: List[GpuPoint] = store.gpu_series(since, stamp)
    except Exception:  # noqa: BLE001
        gpu_rows = []
    try:
        all_events = store.events(since, stamp, limit=1000)
    except Exception:  # noqa: BLE001
        all_events = []
    llm_events = [
        event
        for event in all_events
        if event.kind in (EVENT_LLM_LOAD, EVENT_LLM_UNLOAD)
    ]
    totals = _sum_by_bucket(model_rows)
    if totals:
        latest_ts = max(totals)
        latest_mem, latest_vram, _ = totals[latest_ts]
        peak_mem = max(item[0] for item in totals.values())
        peak_vram = max(item[1] for item in totals.values())
        sample_count = len(totals)
    else:
        latest_mem = latest_vram = peak_mem = peak_vram = 0.0
        sample_count = 0
    gpu_latest = None
    gpu_peak = None
    if gpu_rows:
        latest_gpu = gpu_rows[-1]
        gpu_latest = max(0.0, float(latest_gpu.used_mb or 0.0))
        gpu_peak = max(max(0.0, float(point.used_mb or 0.0)) for point in gpu_rows)
        sample_count = max(sample_count, len(gpu_rows))
    load_events = sum(1 for event in llm_events if event.kind == EVENT_LLM_LOAD)
    unload_events = sum(1 for event in llm_events if event.kind == EVENT_LLM_UNLOAD)
    load_mb = sum(max(0.0, event.value) for event in llm_events if event.kind == EVENT_LLM_LOAD)
    unload_mb = sum(
        max(0.0, event.value) for event in llm_events if event.kind == EVENT_LLM_UNLOAD
    )
    if not sample_count and not llm_events:
        return LlmInsight(window_hours=hours)
    trend = LlmTrendSummary(
        sample_count=sample_count,
        latest_memory_mb=latest_mem,
        latest_vram_mb=latest_vram,
        peak_memory_mb=peak_mem,
        peak_vram_mb=peak_vram,
        gpu_latest_used_mb=gpu_latest,
        gpu_peak_used_mb=gpu_peak,
        load_events=load_events,
        unload_events=unload_events,
        load_mb=load_mb,
        unload_mb=unload_mb,
    )
    recent = tuple(llm_events[-max(1, int(event_limit)) :])
    return LlmInsight(trend=trend, recent_events=recent, window_hours=hours)


def format_trend_summary(insight: Optional[LlmInsight]) -> str:
    if insight is None or insight.trend is None:
        return ""
    trend = insight.trend
    hours = insight.window_hours
    parts: List[str] = []
    if trend.latest_vram_mb > 0 or trend.peak_memory_mb > 0:
        if trend.latest_vram_mb > 0:
            parts.append(
                i18n.tr(
                    "近 {hours} 小时模型占用：当前内存 {mem} · 显存 {vram}（显存峰值 {peak}）",
                    hours=hours,
                    mem=_fmt_mb(trend.latest_memory_mb),
                    vram=_fmt_mb(trend.latest_vram_mb),
                    peak=_fmt_mb(trend.peak_vram_mb),
                )
            )
        else:
            parts.append(
                i18n.tr(
                    "近 {hours} 小时模型占用：当前内存 {mem}（峰值 {peak}）",
                    hours=hours,
                    mem=_fmt_mb(trend.latest_memory_mb),
                    peak=_fmt_mb(trend.peak_memory_mb),
                )
            )
    if trend.gpu_latest_used_mb is not None:
        parts.append(
            i18n.tr(
                "整卡显存：当前 {used} · 峰值 {peak}",
                used=_fmt_mb(trend.gpu_latest_used_mb),
                peak=_fmt_mb(trend.gpu_peak_used_mb),
            )
        )
    if trend.load_events or trend.unload_events:
        parts.append(
            i18n.tr(
                "事件：加载 {load} 次 / 卸载 {unload} 次",
                load=trend.load_events,
                unload=trend.unload_events,
            )
        )
    return " · ".join(parts)


def format_event(event: EventRecord) -> str:
    try:
        stamp = time.strftime("%m-%d %H:%M", time.localtime(float(event.ts)))
    except (TypeError, ValueError, OSError):
        stamp = "—"
    if event.kind == EVENT_LLM_LOAD:
        action = i18n.tr("加载")
    elif event.kind == EVENT_LLM_UNLOAD:
        action = i18n.tr("卸载")
    else:
        action = str(event.kind or "")
    model = str(event.label or "").strip() or i18n.tr("未知模型")
    provider = i18n.translate_text(str(event.detail or ""))
    value_mb = max(0.0, float(event.value or 0.0))
    if value_mb > 0:
        return i18n.tr(
            "{time} {action} {model} · {provider} · {size}",
            time=stamp,
            action=action,
            model=model,
            provider=provider or "—",
            size=_fmt_mb(value_mb),
        )
    return i18n.tr(
        "{time} {action} {model} · {provider}",
        time=stamp,
        action=action,
        model=model,
        provider=provider or "—",
    )


def format_events(events: Sequence[EventRecord]) -> str:
    if not events:
        return ""
    lines = [format_event(event) for event in events]
    return i18n.tr("最近事件：\n{items}", items="\n".join(lines))