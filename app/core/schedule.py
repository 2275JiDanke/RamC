"""schedule.py - 定时清理的判定逻辑（不含 Qt）。

为什么单独一层：
  「到点没到点」「今天跑过没有」「空闲够不够」这类判断如果写在 QTimer 回调里，
  就只能靠改系统时间去测。这里做成纯函数：传入 now 与配置快照，返回一个
  ScheduleDecision，测试可以直接造时间点，不需要等真实时钟。

判定顺序（重要，改动前先读）：
  1. 未启用 → 不跑；
  2. 电池供电且要求跳过 → 不跑（环境条件，比时间更硬，所以排在冷却之前）；
  3. 空闲触发：idle_min > 0 且系统空闲已达阈值、且距上次自动清理已过 cooldown → 跑；
     空闲触发不看星期几——人离开了就该清，和工作日无关；
  4. 时刻触发：今天有某个时段已到点、没超出宽限窗口、该时段还没跑过、
     且这个时段开始后没跑过任何自动清理 → 跑。
     「超出宽限」是为了处理「设了 9:00，但 15:00 才开机」：这时候不该立刻清一次，
     否则用户刚坐下就被扫一遍内存，体验反而更差。
     「只工作日」也只作用于这一支：周末不按点清，但空闲触发照旧。
     「今天已手动跳过」也只作用于这一支（托盘菜单），空闲触发照旧。

冷却只管空闲触发（v0.30.0 起）：
  以前 cooldown 是全局的「两次自动清理至少间隔」，于是「09:00 与 09:30 两个时段」
  里的第二个永远跑不到——用户明确要求的按点清理，被一个防抖参数吃掉了。
  现在按点触发按你设的时段走，冷却只约束空闲触发（它才是那个会反复触发的分支）。
  为了不在「忙 / 没有可清目标」时每 30 秒重试一次，时刻触发还要求
  「这个时段开始后没跑过任何自动清理」（`last_ts < slot`），skip 记账后本时段即作废。

多时段（v0.29.0）：
  `times` 是一天的若干时刻，例如 ["09:00", "22:00"]。账本不再记「今天跑过」，
  而是记「上次按点触发的是哪个时段」（`meta.schedule_last_slot` = "2026-12-14 09:00"）。
  否则 09:00 跑过之后，22:00 会被「今天已跑」吃掉。
  同一天里如果有多个时段都已到点且都在宽限内，只跑最近的那个——
  与其补跑早上那次，不如现在就清一次。
"""

from __future__ import annotations

import ctypes
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dt_time
from typing import Iterable, List, Optional, Sequence, Tuple

from . import i18n

_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

DEFAULT_TIME = "09:00"
DEFAULT_COOLDOWN_MIN = 60
DEFAULT_GRACE_MIN = 120

# 一天最多几个时段：再多也不实用，而且设置页的标签行放不下
MAX_TIMES = 6

# 中文星期，用于「下次预计 明天 09:00（周三）」
_WEEKDAY_CN = "一二三四五六日"

_SLOT_FMT = "%Y-%m-%d %H:%M"


@dataclass(frozen=True)
class ScheduleDecision:
    """一次判定的结果：跑不跑、为什么、由哪个条件触发。"""

    should_run: bool
    trigger: str = ""  # "time" / "idle"；不跑时为空
    reason: str = ""  # 直接展示给用户/写日志的一句话
    slot: str = ""  # 时刻触发时命中哪个时段（"2026-12-14 09:00"），用于记账


def parse_hhmm(text: str) -> Optional[Tuple[int, int]]:
    """解析 "9:00" / "09:00"；非法返回 None（调用方回默认值）。"""
    match = _HHMM_RE.match((text or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def format_hhmm(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def normalize_times(values: Iterable[object]) -> List[str]:
    """把任意输入整理成合法的 HH:MM 列表：去非法、去重、升序、限 MAX_TIMES 条。

    空列表由调用方回默认值——这里不替用户编一个时段出来，
    否则「清空所有时段」会被悄悄改成「09:00」。
    """
    parsed: List[Tuple[int, int]] = []
    for raw in values or []:
        item = parse_hhmm(str(raw))
        if item is not None and item not in parsed:
            parsed.append(item)
    parsed.sort()
    return [format_hhmm(h, m) for h, m in parsed[:MAX_TIMES]]


def parse_times(values: Iterable[object]) -> List[Tuple[int, int]]:
    """取可用的时段并排序；与 normalize_times 同口径，只是不转回字符串。"""
    parsed: List[Tuple[int, int]] = []
    for raw in values or []:
        item = parse_hhmm(str(raw))
        if item is not None and item not in parsed:
            parsed.append(item)
    return sorted(parsed)


def slot_key(moment: datetime) -> str:
    """时段标识：按「设定时刻」记，不按实际触发时刻。

    09:00 的时段在 09:37 才触发，账本必须记 09:00，否则下一次 tick 会认不出来。
    """
    return moment.strftime(_SLOT_FMT)


def parse_slot_key(text: str) -> Optional[datetime]:
    """把 slot_key 的字符串还原成 datetime；空/坏值返回 None。"""
    if not text:
        return None
    try:
        return datetime.strptime(text, _SLOT_FMT)
    except ValueError:
        return None


def system_idle_seconds() -> float:
    """系统级空闲秒数（无键鼠输入）。

    只用来判断「用户是不是不在电脑前」：
      - 非 Windows 或调用失败一律返回 0，此时空闲触发不会生效，
        但时刻触发仍然可用（不要让探测失败把定时清理整体搞停）。
      - GetLastInputInfo 返回的 dwTime 是 32 位 tick，而 GetTickCount 也是 32 位，
        两者差值在 49.7 天回绕时会变成负数，这种情况按 0 处理（宁可不算空闲）。
    """
    if sys.platform != "win32":
        return 0.0
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return 0.0
    try:
        from ctypes import wintypes

        class _LastInputInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(info)
        if not windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        elapsed = int(windll.kernel32.GetTickCount()) - int(info.dwTime)
        if elapsed < 0:
            return 0.0
        return elapsed / 1000.0
    except Exception:  # noqa: BLE001 - 探测失败不该影响任何清理逻辑
        return 0.0


def is_on_battery() -> bool:
    """当前是否靠电池供电。

    为什么要单独抽出来：`psutil.sensors_battery()` 在台式机上返回 None、
    在部分虚拟机上会抛异常、在少数机器上 `power_plugged` 是 None。
    这些都按「不是电池」处理——**探测失败不该变成「永远不清理」**，
    宁可多清一次，也不要让用户以为开了定时清理却一次都不跑。
    """
    try:
        import psutil
    except Exception:  # noqa: BLE001 - psutil 缺失时按桌面机处理
        return False
    try:
        battery = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        return False
    if battery is None:
        return False
    plugged = getattr(battery, "power_plugged", None)
    if plugged is None:
        return False
    return not bool(plugged)


def _today_slots(now: datetime, parsed: Sequence[Tuple[int, int]]) -> List[datetime]:
    """今天的各个时段（按时间升序），秒与微秒归零便于直接比较。"""
    return [
        now.replace(hour=hour, minute=minute, second=0, microsecond=0) for hour, minute in parsed
    ]


def evaluate(
    now: datetime,
    *,
    enabled: bool,
    times: Sequence[str] = (DEFAULT_TIME,),
    idle_min: int,
    idle_sec: float,
    last_ts: float,
    last_slot: str = "",
    cooldown_min: int = DEFAULT_COOLDOWN_MIN,
    grace_min: int = DEFAULT_GRACE_MIN,
    weekdays_only: bool = False,
    on_battery: bool = False,
    skip_on_battery: bool = True,
    skip_date: str = "",
) -> ScheduleDecision:
    """判断此刻该不该自动清理一次。

    last_ts 是上次自动清理的时间戳（0 表示从未跑过）；
    last_slot 是上次「按点触发」命中的时段标识（"YYYY-MM-DD HH:MM"），
    用来保证同一个时段每天只跑一次——注意是按时段、不是按天。
    skip_date 是用户手动跳过的日期（"YYYY-MM-DD"），只让「按点触发」停一天。
    """
    if not enabled:
        return ScheduleDecision(False, reason="定时清理未启用")

    if skip_on_battery and on_battery:
        return ScheduleDecision(False, reason="当前为电池供电，已按设置跳过")

    cooldown = max(0, int(cooldown_min)) * 60
    cooling = last_ts > 0 and cooldown > 0 and now.timestamp() - last_ts < cooldown
    idle_reason = ""
    if idle_min > 0 and idle_sec >= idle_min * 60:
        if not cooling:
            return ScheduleDecision(
                True,
                trigger="idle",
                reason=f"已空闲 {idle_sec / 60:.0f} 分钟（阈值 {idle_min} 分钟）",
            )
        # 冷却中：这次空闲先压住，但时刻触发照旧要判（冷却只约束空闲）
        remaining = int((cooldown - (now.timestamp() - last_ts)) / 60) + 1
        idle_reason = (
            f"空闲已达标，但距上次自动清理不足 {cooldown_min} 分钟（约 {remaining} 分钟后可再触发）"
        )

    parsed = parse_times(times)
    if not parsed:
        return ScheduleDecision(False, reason="没有设置有效的触发时刻（应为 HH:MM）")

    if weekdays_only and now.weekday() >= 5:
        return ScheduleDecision(
            False,
            reason=f"今天是周{_WEEKDAY_CN[now.weekday()]}，已设为只在工作日按点清理",
        )

    if skip_date and skip_date == now.strftime("%Y-%m-%d"):
        return ScheduleDecision(False, reason="今天已手动跳过按点清理（托盘菜单里可以恢复）")

    grace = max(0, int(grace_min))
    slots = _today_slots(now, parsed)
    last_dt = parse_slot_key(last_slot)

    due = [
        slot
        for slot in slots
        if slot <= now
        and (now - slot).total_seconds() / 60 <= grace
        and (last_dt is None or slot > last_dt)
        # 这个时段开始后已经跑过一次（含 skip 记账）就不再重试：
        # 否则「上一次清理还没结束」时会每 30 秒打一次
        and last_ts < slot.timestamp()
    ]
    if due:
        slot = due[-1]  # 多个都到点时，只跑最近那个
        return ScheduleDecision(
            True,
            trigger="time",
            reason=f"到达设定时间 {slot.strftime('%H:%M')}",
            slot=slot_key(slot),
        )

    if last_dt is not None and last_dt.date() == now.date():
        return ScheduleDecision(False, reason=f"今天 {last_dt.strftime('%H:%M')} 已按点清理过")

    upcoming = [slot for slot in slots if slot > now]
    if upcoming:
        return ScheduleDecision(False, reason=f"还没到 {upcoming[0].strftime('%H:%M')}")

    return ScheduleDecision(
        False, reason=idle_reason or f"今天的时段都已过 {grace} 分钟宽限窗口，等明天"
    )


def next_run_hint(
    now: datetime,
    *,
    enabled: bool,
    times: Sequence[str] = (DEFAULT_TIME,),
    idle_min: int,
    last_ts: float,
    last_slot: str = "",
    cooldown_min: int = DEFAULT_COOLDOWN_MIN,
    grace_min: int = DEFAULT_GRACE_MIN,
    weekdays_only: bool = False,
    on_battery: bool = False,
    skip_on_battery: bool = True,
    skip_date: str = "",
) -> str:
    """给设置页的一句「下次预计什么时候」。

    口径必须与 evaluate() 一致，否则用户会看到「下次预计 09:00」而实际不触发。
    因此这里复刻同样的顺序：未启用 → 电池 → （冷却只作为空闲附注）→ 时刻。
    「仍在宽限窗口内」时不说具体几点，而是说「约 30 秒内触发」——下一次 tick 就会跑。
    """
    if not enabled:
        return i18n.tr("定时清理已关闭")
    if skip_on_battery and on_battery:
        return i18n.tr("当前为电池供电，接通电源后才会按点触发")

    parsed = parse_times(times)
    if not parsed:
        return i18n.tr("没有设置有效的触发时刻（应为 HH:MM）")

    cooldown = max(0, int(cooldown_min)) * 60
    cooling = last_ts > 0 and cooldown > 0 and now.timestamp() - last_ts < cooldown
    cool_note = ""
    if cooling and idle_min > 0:
        remaining = int((cooldown - (now.timestamp() - last_ts)) / 60) + 1
        cool_note = i18n.tr("；空闲触发冷却中，约 {remaining} 分钟后可再触发", remaining=remaining)

    grace = max(0, int(grace_min))
    last_dt = parse_slot_key(last_slot)
    today = now.date()
    idle_note = (
        i18n.tr("；空闲满 {idle_min} 分钟会提前触发", idle_min=idle_min) if idle_min > 0 else ""
    )
    today_skipped = bool(skip_date) and skip_date == today.strftime("%Y-%m-%d")
    prefix = i18n.tr("今天已手动跳过按点清理；") if today_skipped else ""

    # ---- 今天 ----
    today_ok = not (weekdays_only and today.weekday() >= 5)
    if today_ok and not today_skipped:
        slots = _today_slots(now, parsed)
        due = [
            slot
            for slot in slots
            if slot <= now
            and (now - slot).total_seconds() / 60 <= grace
            and (last_dt is None or slot > last_dt)
            and last_ts < slot.timestamp()
        ]
        if due:
            # 已经到点、还在宽限里：下一次 tick（≤30 秒）就会触发
            return i18n.tr(
                "下次预计 {time}（宽限窗口内，约 30 秒内触发{idle_note}）",
                time=due[-1].strftime("%H:%M"),
                idle_note=idle_note,
            )
        upcoming = [slot for slot in slots if slot > now]
        if upcoming:
            minutes = max(1, int((upcoming[0] - now).total_seconds() / 60))
            later = upcoming[1:]
            tail = ""
            if later:
                tail = i18n.tr(
                    "；之后 {times}", times="、".join(slot.strftime("%H:%M") for slot in later[:3])
                )
            return i18n.tr(
                "下次预计 今天 {time}（约 {minutes} 分钟后{tail}）{idle_note}{cool_note}",
                time=upcoming[0].strftime("%H:%M"),
                minutes=minutes,
                tail=tail,
                idle_note=idle_note,
                cool_note=cool_note,
            )

    # ---- 明天起 ----
    for offset in range(1, 9):
        day = today + timedelta(days=offset)
        if weekdays_only and day.weekday() >= 5:
            continue
        first = datetime.combine(day, dt_time(parsed[0][0], parsed[0][1]))
        when = i18n.tr("明天") if offset == 1 else i18n.tr("{offset} 天后", offset=offset)
        tail = i18n.tr("（周{weekday}）", weekday=_WEEKDAY_CN[first.weekday()])
        extra = i18n.tr("，当天共 {n} 个时段", n=len(parsed)) if len(parsed) > 1 else ""
        return i18n.tr(
            "{prefix}下次预计 {when} {time}{tail}{extra}{idle_note}{cool_note}",
            prefix=prefix,
            when=when,
            time=first.strftime("%H:%M"),
            tail=tail,
            extra=extra,
            idle_note=idle_note,
            cool_note=cool_note,
        )
    return i18n.tr("下次触发时间无法推算（请检查时间与工作日设置）")


def is_low_activity(
    *, cpu_percent: float, idle_sec: float, idle_cpu_max: float, min_idle_sec: float
) -> bool:
    """定时清理只动「确实闲着」的 Agent。

    用户手工点一键优化时，是他自己判断过「现在可以清」；
    定时触发时没有这个判断，所以要求 CPU 已经低下来并且持续了一段时间。
    """
    return cpu_percent <= idle_cpu_max and idle_sec >= min_idle_sec


# 定时触发时「CPU 已经低下来」要持续多久才算真闲：5 分钟能滤掉
# 「刚切走窗口、后台还在编译/索引」的假空闲。
SCHEDULE_MIN_IDLE_SEC = 300.0


def pick_cleanable_pids(
    statuses: Iterable[object],
    skip_ids: Iterable[str] = (),
    *,
    quiet_only: bool = True,
    idle_cpu_max: float = 5.0,
    min_idle_sec: float = SCHEDULE_MIN_IDLE_SEC,
) -> List[int]:
    """挑出定时清理该动的 PID，供 GUI 与 `--scheduled-clean` 共用同一套口径。

    以前这段筛选只写在主窗口里，计划任务兜底若另写一遍，很容易出现
    「界面定时清理只清低活跃，兜底却全清」这种两套行为。抽到这里后，
    两条路径的参数来自同一份配置，测试也能直接覆盖。

    `statuses` 只用到 `rule_id` / `cpu_percent` / `idle_sec` / `cleanable_pids`
    四个属性（避免 core 反向依赖扫描器类型）。
    """
    skip = set(skip_ids)
    pids: List[int] = []
    for status in statuses:
        rule_id = getattr(status, "rule_id", "")
        if rule_id in skip:
            continue
        if quiet_only:
            low = is_low_activity(
                cpu_percent=float(getattr(status, "cpu_percent", 0.0) or 0.0),
                idle_sec=float(getattr(status, "idle_sec", 0.0) or 0.0),
                idle_cpu_max=idle_cpu_max,
                min_idle_sec=min_idle_sec,
            )
            if not low:
                continue
        pids.extend(list(getattr(status, "cleanable_pids", ()) or ()))
    return pids


def now_iso(ts: float) -> str:
    """把时间戳格式化成日期串；0 返回空串。"""
    if ts <= 0:
        return ""
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def day_of_slot(text: str) -> Optional[date]:
    """取时段标识里的日期部分，供日志/展示用。"""
    moment = parse_slot_key(text)
    return moment.date() if moment else None
