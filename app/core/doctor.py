"""doctor.py - 自检：把「为什么没清到 / 为什么清了没用」逐条摊开。

为什么需要：
  用户看到的现象往往只有一句「没效果」——可能是没管理员权限，L2 全跳过；
  可能是 Agent 被加进了跳过名单；可能是清了确实回落，但 60 秒后又被拉回来；
  也可能是这台机器本来就没什么可回收的。这几种情况在界面上看起来一模一样，
  用户只能猜。自检把每条判断依据和下一步动作写清楚，省掉来回问。

原则：
  - 纯函数：`diagnose()` 只吃 `Inputs`、吐 `Check` 列表，不读注册表、不碰界面；
  - 每条检查必须同时回答「为什么」和「下一步做什么」，只说「异常」等于没说；
  - 不制造焦虑：没开启某个功能只算提示（`ok`），不算故障。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional

from . import i18n
from .format import fmt_mb

LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_BAD = "bad"
LEVEL_LABELS = {LEVEL_OK: "正常", LEVEL_WARN: "注意", LEVEL_BAD: "异常"}

# 回读比例低于这条线：清了也容易被拉回去，值得提醒
LOW_DROP_PCT = 40.0
# 系统内存占用高位线
MEMORY_WARN_PCT = 85.0
MEMORY_BAD_PCT = 95.0
# 低于这个可回收量，就当「本来就没什么可清」
CLEAN_ENOUGH_MB = 50.0


@dataclass(frozen=True)
class Check:
    """一条自检结论。level 只影响展示颜色，不影响任何自动行为。"""

    key: str
    level: str
    title: str
    why: str
    next_step: str

    @property
    def level_label(self) -> str:
        raw = LEVEL_LABELS.get(self.level, self.level)
        return i18n.tr(raw)

    @property
    def text(self) -> str:
        head = i18n.tr("【{level}】{title}", level=self.level_label, title=self.title)
        return f"{head}\n  {self.why}\n  {i18n.tr('下一步：')}{self.next_step}"

    def as_dict(self) -> Dict[str, str]:
        return {
            "key": self.key,
            "level": self.level,
            "level_label": self.level_label,
            "title": self.title,
            "why": self.why,
            "next_step": self.next_step,
        }


@dataclass
class Inputs:
    """自检的输入快照；全部由调用方填好，`diagnose()` 不再四处取数。"""

    is_admin: bool = False
    scan_ok: bool = True
    scan_ms: float = 0.0
    agent_count: int = 0
    reclaimable_mb: float = 0.0
    memory_percent: float = 0.0
    total_mb: float = 0.0
    available_mb: float = 0.0
    cached_mb: float = 0.0
    working_total_mb: float = 0.0
    private_total_mb: float = 0.0
    rules_total: int = 0
    rules_enabled: int = 0
    skip_count: int = 0
    protected_extra: int = 0
    system_cache_on: bool = True
    standby_mode: str = "all"
    schedule_enabled: bool = False
    schedule_task_backup: bool = False
    schedule_task_ready: bool = False
    history_count: int = 0
    median_drop_pct: Optional[float] = None
    recent_error: str = ""


def _settle_ratio(record: Dict[str, Any]) -> Optional[float]:
    """一次清理的实测回落比例；没有回读或释放为 0 时返回 None。"""
    settle = record.get("settle")
    if not isinstance(settle, dict) or not settle:
        return None
    try:
        freed = float(settle.get("freed_mb") or record.get("freed") or 0.0)
        dropped = float(settle.get("dropped_mb") or 0.0)
    except (TypeError, ValueError):
        return None
    if freed <= 0:
        return None
    return min(1.0, max(0.0, dropped / freed))


def median_drop_pct(records: Iterable[Dict[str, Any]], limit: int = 20) -> Optional[float]:
    """最近 N 次带回读的清理里，实测回落比例的中位数（百分数）。

    用中位数而不是平均：一次「清了 2 GB、回落 5%」的异常样本会把均值拖垮，
    而用户真正关心的是「通常能落下多少」。
    """
    ratios: List[float] = []
    for record in records or ():
        if not isinstance(record, dict):
            continue
        ratio = _settle_ratio(record)
        if ratio is not None:
            ratios.append(ratio)
        if len(ratios) >= limit:
            break
    if not ratios:
        return None
    ratios.sort()
    middle = len(ratios) // 2
    if len(ratios) % 2:
        value = ratios[middle]
    else:
        value = (ratios[middle - 1] + ratios[middle]) / 2
    return round(value * 100, 1)


def diagnose(data: Inputs) -> List[Check]:
    """把输入快照变成一组检查结论（顺序即界面展示顺序）。"""
    checks: List[Check] = []
    ok_noop = i18n.tr("无需操作。")

    # 1. 权限：最常被误判成「清理没效果」的原因
    if data.is_admin:
        checks.append(
            Check(
                "admin",
                LEVEL_OK,
                i18n.tr("管理员权限正常"),
                i18n.tr("深度清理（L2 系统缓存 / 待机列表）可以执行。"),
                ok_noop,
            )
        )
    else:
        checks.append(
            Check(
                "admin",
                LEVEL_WARN,
                i18n.tr("当前是普通权限，深度清理会整体跳过"),
                i18n.tr(
                    "进程工作集（L1）照常清理；系统缓存、待机列表、Modified 列表这些"
                    "需要管理员权限的动作会被跳过，所以「释放量」看起来偏小。"
                ),
                i18n.tr("右键程序 → 以管理员身份运行，或在「设置 → 常规」点「以管理员身份重启」。"),
            )
        )

    # 2. 扫描：扫不到就没有后续一切
    if not data.scan_ok:
        checks.append(
            Check(
                "scan",
                LEVEL_BAD,
                i18n.tr("本轮扫描失败"),
                i18n.tr("进程列表没拿到，清理与告警都无从判断。"),
                i18n.tr(
                    "诊断包里的 logs 尾部通常有原因；先点一次手动刷新重试，仍失败就导出诊断包。"
                ),
            )
        )
    elif data.agent_count == 0:
        checks.append(
            Check(
                "scan",
                LEVEL_WARN,
                i18n.tr("没有识别到任何 Agent"),
                i18n.tr(
                    "本轮扫到 0 个运行中的 Agent（耗时 {ms:.0f} ms）。"
                    "可能是确实没开，也可能是进程名 / 命令行没命中规则。",
                    ms=data.scan_ms,
                ),
                i18n.tr(
                    "打开一个 Agent 再刷新；仍为 0 就到「设置 → 规则」补一条进程名或命令行关键字。"
                ),
            )
        )
    else:
        checks.append(
            Check(
                "scan",
                LEVEL_OK,
                i18n.tr("识别到 {count} 个 Agent", count=data.agent_count),
                i18n.tr("最近一轮扫描耗时 {ms:.0f} ms。", ms=data.scan_ms),
                ok_noop,
            )
        )

    # 3. 可回收量：先回答「到底有没有东西可清」
    if data.reclaimable_mb < CLEAN_ENOUGH_MB:
        checks.append(
            Check(
                "reclaimable",
                LEVEL_OK,
                i18n.tr("当前可回收量很少，已经比较干净"),
                i18n.tr(
                    "按一键优化口径只算出 {mb} 可回收工作集。"
                    "工作集被压到很小之后，再清也挤不出多少。",
                    mb=fmt_mb(data.reclaimable_mb),
                ),
                i18n.tr("不用反复点优化；等 Agent 重新干活、内存涨起来再说。"),
            )
        )
    else:
        checks.append(
            Check(
                "reclaimable",
                LEVEL_OK,
                i18n.tr("可回收约 {mb}", mb=fmt_mb(data.reclaimable_mb)),
                i18n.tr("这是按「跳过名单 + 最小进程阈值 + 只算可清理进程」的真实口径估算的。"),
                i18n.tr("需要时点一键优化，或在控制台只清某几个 Agent。"),
            )
        )

    # 4. 内存压力：高位时才需要提醒，正常时不必制造焦虑
    if data.memory_percent >= MEMORY_BAD_PCT:
        checks.append(
            Check(
                "pressure",
                LEVEL_BAD,
                i18n.tr("系统内存已用到 {pct:.0f}%", pct=data.memory_percent),
                i18n.tr(
                    "总 {total}、可用 {avail}；这个水位下应用会开始频繁换页，卡顿多半来自这里。",
                    total=fmt_mb(data.total_mb),
                    avail=fmt_mb(data.available_mb),
                ),
                i18n.tr(
                    "先关掉不用的应用；再点一键优化回收 Agent 工作集，必要时重启占用最高的那个。"
                ),
            )
        )
    elif data.memory_percent >= MEMORY_WARN_PCT:
        checks.append(
            Check(
                "pressure",
                LEVEL_WARN,
                i18n.tr("系统内存用到 {pct:.0f}%，偏高", pct=data.memory_percent),
                i18n.tr(
                    "总 {total}、可用 {avail}。",
                    total=fmt_mb(data.total_mb),
                    avail=fmt_mb(data.available_mb),
                ),
                i18n.tr("点一次一键优化；如果长期停在这个水位，考虑给常驻 Agent 设单 Agent 限值。"),
            )
        )
    else:
        checks.append(
            Check(
                "pressure",
                LEVEL_OK,
                i18n.tr("系统内存用到 {pct:.0f}%，水位正常", pct=data.memory_percent),
                i18n.tr(
                    "总 {total}、可用 {avail}。",
                    total=fmt_mb(data.total_mb),
                    avail=fmt_mb(data.available_mb),
                ),
                ok_noop,
            )
        )

    # 5. 工作集 vs 私有提交：解释「为什么任务管理器数字没怎么降」
    if data.working_total_mb > 0 and data.private_total_mb > 0:
        ratio = data.private_total_mb / max(1.0, data.working_total_mb)
        numbers = i18n.tr(
            "工作集合计 {work}、私有提交 {priv}（是工作集的 {ratio:.1f} 倍）。",
            work=fmt_mb(data.working_total_mb),
            priv=fmt_mb(data.private_total_mb),
            ratio=ratio,
        )
        if ratio >= 1.5:
            checks.append(
                Check(
                    "commit",
                    LEVEL_WARN,
                    i18n.tr("私有提交远大于工作集，大部分页面已不在内存里"),
                    numbers
                    + i18n.tr(
                        "私有提交是进程申请到的总量，工作集只是其中「当前驻留」的部分；"
                        "差值那部分已经在待机列表或页面文件里，随时可以再读回来——"
                        "这也是为什么清完工作集，任务管理器的「提交大小」几乎不动。"
                    ),
                    i18n.tr(
                        "看「内存」列判断真实占用；想让提交真正降下来，只能让 Agent 自己释放缓存或重启它。"
                    ),
                )
            )
        elif ratio >= 0.85:
            checks.append(
                Check(
                    "commit",
                    LEVEL_WARN,
                    i18n.tr("Agent 的内存大部分是私有提交"),
                    numbers
                    + i18n.tr(
                        "工作集只是页表里「当前驻留」的部分，私有提交是进程真正申请的量；"
                        "回收工作集不会让提交变小，任务管理器的「提交大小」看起来就几乎不动。"
                    ),
                    i18n.tr(
                        "看「内存」列而不是「提交大小」；真正想降提交，只能让 Agent 自己释放缓存或重启。"
                    ),
                )
            )
        else:
            checks.append(
                Check(
                    "commit",
                    LEVEL_OK,
                    i18n.tr("工作集与私有提交比例正常"),
                    numbers,
                    ok_noop,
                )
            )

    # 6. 规则与名单：解释了「为什么某个 Agent 从来没被清过」
    if data.rules_enabled == 0:
        checks.append(
            Check(
                "rules",
                LEVEL_BAD,
                i18n.tr("没有任何启用的规则"),
                i18n.tr(
                    "内置与自定义规则共 {total} 条，启用 0 条，扫描必然为空。",
                    total=data.rules_total,
                ),
                i18n.tr("到「设置 → 规则」把要用的规则打开，或点模板库恢复默认规则。"),
            )
        )
    elif data.skip_count > 0:
        checks.append(
            Check(
                "rules",
                LEVEL_WARN,
                i18n.tr("{n} 个 Agent 在「一键优化」跳过名单里", n=data.skip_count),
                i18n.tr(
                    "跳过名单只约束一键优化与自动清理，手动勾选清理仍然生效；"
                    "但如果你忘了自己加过，就会觉得「它怎么一直不清」。"
                ),
                i18n.tr(
                    "到「设置 → 清理策略 → 一键优化跳过名单」核对一遍，不需要的点「全部恢复」。"
                ),
            )
        )
    else:
        checks.append(
            Check(
                "rules",
                LEVEL_OK,
                i18n.tr(
                    "规则启用 {enabled} / {total} 条",
                    enabled=data.rules_enabled,
                    total=data.rules_total,
                ),
                i18n.tr("没有 Agent 落在跳过名单里。"),
                ok_noop,
            )
        )

    # 7. 保护名单：说明它是「故意不清」，不是坏了
    if data.protected_extra > 0:
        checks.append(
            Check(
                "protected",
                LEVEL_OK,
                i18n.tr("保护名单里有 {n} 个自定义进程", n=data.protected_extra),
                i18n.tr("这些进程在任何清理路径下都会被跳过（系统关键进程另有硬保护，不可移除）。"),
                i18n.tr("确认它们确实不该清；不需要就到「清理策略 → 保护名单」移除。"),
            )
        )

    # 8. 定时清理：只看「开关开了但兜底没生效」这种真问题
    if data.schedule_task_backup and not data.schedule_task_ready:
        checks.append(
            Check(
                "schedule",
                LEVEL_WARN,
                i18n.tr("计划任务兜底没生效"),
                i18n.tr(
                    "「用系统计划任务兜底」已打开，但系统里还没登记任务（或参数与当前设置不一致）。"
                ),
                i18n.tr(
                    "回到「定时清理」看状态行；确认定时清理本身已开启，再重新切一次开关触发同步。"
                ),
            )
        )
    elif data.schedule_enabled:
        extra = (
            i18n.tr("，并已登记系统计划任务")
            if data.schedule_task_backup
            else i18n.tr("（仅程序运行时生效）")
        )
        checks.append(
            Check(
                "schedule",
                LEVEL_OK,
                i18n.tr("定时清理已开启"),
                i18n.tr(
                    "到点会按你设的时段清理{extra}，全屏 / 演示 / 会议 / 锁屏期间仍会让路。",
                    extra=extra,
                ),
                ok_noop,
            )
        )
    else:
        checks.append(
            Check(
                "schedule",
                LEVEL_OK,
                i18n.tr("定时清理未开启"),
                i18n.tr("目前只能手动点优化，或由告警触发自动回收。"),
                i18n.tr("想让它在后台按时清，到「定时清理」打开开关并设几个时刻。"),
            )
        )

    # 9. 回读有效率：回答「清了到底有没有用」
    if data.history_count == 0:
        checks.append(
            Check(
                "settle",
                LEVEL_OK,
                i18n.tr("还没有清理记录"),
                i18n.tr("自检需要至少一次清理 + 60 秒回读才能判断实际效果。"),
                i18n.tr("清一次，等记录页出现「实测」列后再来自检。"),
            )
        )
    elif data.median_drop_pct is None:
        checks.append(
            Check(
                "settle",
                LEVEL_OK,
                i18n.tr("有 {n} 条清理记录，但还没有回读样本", n=data.history_count),
                i18n.tr("60 秒回读可能被关闭、被打断，或清理时没有释放量（没有释放就不排回读）。"),
                i18n.tr("下一次清理后等 60 秒再看；记录页底部会显示「回读 N 次」。"),
            )
        )
    elif data.median_drop_pct < LOW_DROP_PCT:
        checks.append(
            Check(
                "settle",
                LEVEL_WARN,
                i18n.tr("回读中位回落只有 {pct:.0f}%", pct=data.median_drop_pct),
                i18n.tr(
                    "清理把页面推到待机列表，但 Agent 很快又读回来；报告释放看着大，"
                    "实际留下来的是少数。这不代表清理失败，而是这类 Agent 不适合频繁清。"
                ),
                i18n.tr(
                    "看记录页「清理建议」，把长期回弹高的 Agent 加进一键优化跳过名单，或者降低定时频率。"
                ),
            )
        )
    else:
        checks.append(
            Check(
                "settle",
                LEVEL_OK,
                i18n.tr("回读中位回落 {pct:.0f}%", pct=data.median_drop_pct),
                i18n.tr("清理后 60 秒的实测回落与报告值接近，说明这批 Agent 确实能压下去。"),
                ok_noop,
            )
        )

    # 10. 最近一次错误：有具体报错就值得看一眼
    if data.recent_error:
        checks.append(
            Check(
                "error",
                LEVEL_WARN,
                i18n.tr("最近一次清理有失败项"),
                i18n.tr("首个错误：{err}", err=data.recent_error),
                i18n.tr(
                    "权限类错误（拒绝访问）通常是目标进程受保护或位数不同，可以忽略；"
                    "其余错误导出诊断包看 logs。"
                ),
            )
        )

    return checks


def collect_inputs(
    config: Any,
    statuses: Optional[List[Any]] = None,
    scan_ok: bool = True,
    scan_ms: float = 0.0,
    memory: Optional[Any] = None,
) -> Inputs:
    """收集一次自检输入快照，不生成本地化结论字符串。

    把输入与 `diagnose()` 拆开后，界面可以在切换语言时用同一份输入重新
    生成当前语言的结论，而不必重新扫描进程或重查计划任务。
    """
    from .memory import MemorySnapshot, is_admin, protected_names, reclaimable_summary

    statuses = list(statuses or ())
    running = [item for item in statuses if getattr(item, "running", False)]
    snap = memory or MemorySnapshot.capture()
    rule_objects = list(getattr(config, "rules", []) or [])
    skip_getter = getattr(config, "cleanup_skip_ids", None)
    if callable(skip_getter):
        try:
            skip_ids = list(skip_getter() or [])
        except Exception:  # noqa: BLE001 - 配置异常不能让自检崩溃
            skip_ids = list(config.get("cleanup.skip_rule_ids", []) or [])
    else:
        raw_skip = config.get("cleanup.skip_rule_ids", []) or []
        skip_ids = list(raw_skip) if isinstance(raw_skip, (list, tuple, set)) else []
    cleanup_cfg = config.section("cleanup")
    reclaimable, _, _ = reclaimable_summary(
        statuses,
        skip_ids,
        float(cleanup_cfg.get("min_process_memory_mb", 0) or 0),
        bool(cleanup_cfg.get("process_working_set", True)),
        cleanup_cfg.get("protected_process_names", []),
    )
    history = config.history() if hasattr(config, "history") else []
    recent_error = ""
    for record in history[:5]:
        errors = record.get("errors") if isinstance(record, dict) else None
        if errors:
            recent_error = str(errors[0])[:160]
            break
    extra = cleanup_cfg.get("protected_process_names") or []
    hard = protected_names()
    # 计划任务兜底：只有真的开了这项才去问系统（schtasks 查询有百毫秒级开销）
    schedule_ready = False
    if bool(cleanup_cfg.get("schedule_task_backup", False)):
        try:
            from .schedule_task import describe

            _, schedule_ready = describe(
                True,
                cleanup_cfg.get("schedule_times", []) or [],
                bool(cleanup_cfg.get("schedule_weekdays_only", False)),
                bool(cleanup_cfg.get("schedule_enabled", False)),
            )
        except Exception:  # noqa: BLE001 - 自检不能因为查系统任务失败而中断
            schedule_ready = False
    rule_ids = set()
    for rule in rule_objects:
        if isinstance(rule, Mapping):
            rule_id = rule.get("id")
        else:
            rule_id = getattr(rule, "id", None)
        if rule_id not in (None, ""):
            rule_ids.add(str(rule_id))
    valid_skip_ids = {str(item) for item in skip_ids if str(item) in rule_ids}
    return Inputs(
        is_admin=is_admin(),
        scan_ok=scan_ok,
        scan_ms=float(scan_ms or 0.0),
        agent_count=len(running),
        reclaimable_mb=reclaimable,
        memory_percent=float(getattr(snap, "percent", 0.0) or 0.0),
        total_mb=float(getattr(snap, "total_mb", 0.0) or 0.0),
        available_mb=float(getattr(snap, "available_mb", 0.0) or 0.0),
        cached_mb=float(getattr(snap, "cached_mb", 0.0) or 0.0),
        working_total_mb=round(
            sum(float(getattr(s, "total_memory_mb", 0.0) or 0.0) for s in running), 1
        ),
        private_total_mb=round(
            sum(float(getattr(s, "total_private_mb", 0.0) or 0.0) for s in running), 1
        ),
        rules_total=len(rule_objects),
        rules_enabled=len(config.enabled_rules()) if hasattr(config, "enabled_rules") else 0,
        skip_count=len(valid_skip_ids),
        protected_extra=len([name for name in extra if str(name).strip().lower() not in hard]),
        system_cache_on=bool(cleanup_cfg.get("system_cache_enabled", True)),
        standby_mode=str(cleanup_cfg.get("standby_mode", "all") or "all"),
        schedule_enabled=bool(cleanup_cfg.get("schedule_enabled", False)),
        schedule_task_backup=bool(cleanup_cfg.get("schedule_task_backup", False)),
        schedule_task_ready=schedule_ready,
        history_count=len(history),
        median_drop_pct=median_drop_pct(history),
        recent_error=recent_error,
    )


def collect(
    config: Any,
    statuses: Optional[List[Any]] = None,
    scan_ok: bool = True,
    scan_ms: float = 0.0,
    memory: Optional[Any] = None,
) -> List[Check]:
    """从配置与扫描结果收集一次快照并跑自检；供界面与诊断包共用。"""
    return diagnose(
        collect_inputs(config, statuses, scan_ok=scan_ok, scan_ms=scan_ms, memory=memory)
    )


def worst_level(checks: List[Check]) -> str:
    if any(check.level == LEVEL_BAD for check in checks):
        return LEVEL_BAD
    if any(check.level == LEVEL_WARN for check in checks):
        return LEVEL_WARN
    return LEVEL_OK


def summary_text(checks: List[Check]) -> str:
    """一行摘要：有几项需要关注。"""
    warns = sum(1 for check in checks if check.level == LEVEL_WARN)
    bads = sum(1 for check in checks if check.level == LEVEL_BAD)
    if bads:
        return i18n.tr(
            "{n} 项检查：{bad} 项异常、{warn} 项需要注意",
            n=len(checks),
            bad=bads,
            warn=warns,
        )
    if warns:
        return i18n.tr("{n} 项检查：{warn} 项需要注意", n=len(checks), warn=warns)
    return i18n.tr("{n} 项检查全部正常", n=len(checks))


def report(checks: List[Check]) -> Dict[str, Any]:
    """给诊断包用的 JSON 结构。"""
    return {
        "worst": worst_level(checks),
        "summary": summary_text(checks),
        "checks": [check.as_dict() for check in checks],
    }
