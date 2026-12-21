"""定时清理：判定逻辑、控制器接线、配置项与目标筛。"""

from __future__ import annotations

from datetime import datetime

from app.core.config import Config
from app.core.schedule import (
    MAX_TIMES,
    evaluate,
    format_hhmm,
    is_low_activity,
    next_run_hint,
    normalize_times,
    now_iso,
    parse_hhmm,
    slot_key,
    system_idle_seconds,
)
from app.ui.schedule_controller import ScheduleController


def _dt(hour: int, minute: int, day: int = 14) -> datetime:
    return datetime(2026, 12, day, hour, minute, 0)


def _eval(now: datetime, **overrides):
    kwargs = dict(
        enabled=True,
        times=("09:00",),
        idle_min=0,
        idle_sec=0.0,
        last_ts=0.0,
        last_slot="",
    )
    kwargs.update(overrides)
    return evaluate(now, **kwargs)


# ----------------------------------------------------------------------
# 纯逻辑
# ----------------------------------------------------------------------
def test_parse_hhmm_accepts_and_rejects() -> None:
    assert parse_hhmm("09:30") == (9, 30)
    assert parse_hhmm("9:05") == (9, 5)
    assert parse_hhmm("23:59") == (23, 59)
    assert parse_hhmm("24:00") is None
    assert parse_hhmm("0900") is None
    assert parse_hhmm("9:5") is None
    assert parse_hhmm("") is None
    assert format_hhmm(7, 5) == "07:05"


def test_parse_hhmm_strips_spaces() -> None:
    # 手改配置常带空格：不能因此回默认值
    assert parse_hhmm(" 08:15 ") == (8, 15)


def test_disabled_never_runs() -> None:
    decision = _eval(_dt(9, 30), enabled=False)
    assert not decision.should_run
    assert "未启用" in decision.reason


def test_before_time_does_not_run() -> None:
    decision = _eval(_dt(8, 59))
    assert not decision.should_run
    assert "还没到" in decision.reason


def test_exact_time_runs() -> None:
    decision = _eval(_dt(9, 0))
    assert decision.should_run
    assert decision.trigger == "time"
    assert decision.slot == "2026-12-14 09:00"


def test_within_grace_window_runs() -> None:
    decision = _eval(_dt(10, 30))       # 迟到 90 分钟，仍在 120 分钟内
    assert decision.should_run
    assert decision.trigger == "time"


def test_past_grace_window_waits_for_tomorrow() -> None:
    decision = _eval(_dt(12, 0))        # 迟到 180 分钟
    assert not decision.should_run
    assert "宽限" in decision.reason


def test_already_ran_this_slot() -> None:
    decision = _eval(_dt(9, 30), last_slot="2026-12-14 09:00")
    assert not decision.should_run
    assert "今天" in decision.reason


def test_cooldown_only_guards_idle_trigger() -> None:
    """冷却只约束空闲触发：空闲已达标但刚清过 → 不跑。"""
    now = _dt(9, 30)
    decision = _eval(
        now, idle_min=10, idle_sec=15 * 60, last_ts=now.timestamp() - 600
    )
    assert not decision.should_run
    assert "不足" in decision.reason


def test_time_trigger_ignores_cooldown() -> None:
    """08:30 空闲清过一次，不该把 09:00 这个按点时段吞掉（旧逻辑会）。

    注意边界：如果上一次清理发生在 09:00 之后（即本时段内），就不重试了，
    那是 `test_slot_started_already_handled_is_not_retried` 覆盖的另一条。
    """
    decision = _eval(_dt(9, 10), last_ts=_dt(8, 30).timestamp(), cooldown_min=60)
    assert decision.should_run
    assert decision.slot == "2026-12-14 09:00"


def test_idle_trigger_wins_over_time() -> None:
    decision = _eval(_dt(15, 0), idle_min=15, idle_sec=16 * 60)
    assert decision.should_run
    assert decision.trigger == "idle"


def test_idle_not_enough_falls_back_to_time_rule() -> None:
    # 空闲 5 分钟不够 15 分钟阈值；此刻又已过 09:00 的宽限窗口 → 不跑
    decision = _eval(_dt(15, 0), idle_min=15, idle_sec=5 * 60)
    assert not decision.should_run


def test_bad_time_text_does_not_crash() -> None:
    decision = _eval(_dt(10, 0), times=("25:00",))
    assert not decision.should_run
    assert "时刻" in decision.reason


def test_low_activity_threshold() -> None:
    assert is_low_activity(
        cpu_percent=1.0, idle_sec=600, idle_cpu_max=5.0, min_idle_sec=300
    )
    assert not is_low_activity(
        cpu_percent=40.0, idle_sec=600, idle_cpu_max=5.0, min_idle_sec=300
    )
    assert not is_low_activity(
        cpu_percent=1.0, idle_sec=60, idle_cpu_max=5.0, min_idle_sec=300
    )


def test_system_idle_seconds_is_sane() -> None:
    value = system_idle_seconds()
    assert isinstance(value, float)
    assert value >= 0.0


def test_now_iso_handles_zero() -> None:
    assert now_iso(0) == ""
    assert now_iso(_dt(9, 0).timestamp()) == "2026-12-14"


# ----------------------------------------------------------------------
# 配置
# ----------------------------------------------------------------------
def test_schedule_defaults_are_off(config: Config) -> None:
    assert config.get("cleanup.schedule_enabled") is False
    assert config.get("cleanup.schedule_times") == ["09:00"]
    assert config.get("cleanup.schedule_idle_min") == 0
    assert config.get("cleanup.schedule_cooldown_min") == 60
    assert config.get("cleanup.schedule_quiet_only") is True
    assert config.get("meta.schedule_last_ts") == 0.0
    assert config.get("meta.schedule_last_slot") == ""


def test_schedule_times_are_normalized(config: Config) -> None:
    config.set("cleanup.schedule_times", ["9:5", "07:05", "07:05", "25:00"])
    assert config.get("cleanup.schedule_times") == ["07:05"]
    config.set("cleanup.schedule_times", ["22:00", "09:00"])
    assert config.get("cleanup.schedule_times") == ["09:00", "22:00"]
    # 全都不合法 → 回默认；空列表也一样，不能让定时器永远不触发
    config.set("cleanup.schedule_times", ["25:00", "abc"])
    assert config.get("cleanup.schedule_times") == ["09:00"]
    config.set("cleanup.schedule_times", [])
    assert config.get("cleanup.schedule_times") == ["09:00"]


def test_normalize_times_limits_and_sorts() -> None:
    assert normalize_times(["22:00", "9:00", "22:00"]) == ["09:00", "22:00"]
    assert normalize_times(["bad", "", None]) == []
    many = [f"{hour:02d}:00" for hour in range(1, 11)]
    assert len(normalize_times(many)) == MAX_TIMES
    assert normalize_times(many)[0] == "01:00"


def test_schedule_numbers_are_clamped(config: Config) -> None:
    config.set("cleanup.schedule_idle_min", 999)
    assert config.get("cleanup.schedule_idle_min") == 240
    config.set("cleanup.schedule_cooldown_min", 1)
    assert config.get("cleanup.schedule_cooldown_min") == 5


# ----------------------------------------------------------------------
# 控制器
# ----------------------------------------------------------------------
def test_controller_emits_once_then_respects_mark(config: Config) -> None:
    config.set("cleanup.schedule_enabled", True)
    config.set("cleanup.schedule_times", ["09:00"])
    clock = {"ts": _dt(9, 5).timestamp()}
    controller = ScheduleController(
        config, clock=lambda: clock["ts"], idle_provider=lambda: 0.0
    )
    seen: list = []
    controller.due.connect(seen.append)

    decision = controller.tick()
    assert decision.should_run and decision.trigger == "time"
    assert seen == ["time"]

    controller.mark_run()
    # 记的是「设定时刻」09:00，不是实际触发时刻 09:05
    assert config.get("meta.schedule_last_slot") == "2026-12-14 09:00"
    assert config.get("meta.schedule_last_ts") == clock["ts"]

    # 同一个时间点再判：冷却未过 → 不再触发
    assert not controller.tick().should_run
    assert seen == ["time"]


def test_controller_idle_mark_does_not_claim_time_slot(config: Config) -> None:
    """空闲触发只写时间戳：不能把后面的按时段触发吃掉。"""
    config.set("cleanup.schedule_enabled", True)
    clock = {"ts": _dt(3, 0).timestamp()}
    controller = ScheduleController(
        config, clock=lambda: clock["ts"], idle_provider=lambda: 0.0
    )
    controller.mark_run(trigger="idle")
    assert config.get("meta.schedule_last_ts") == clock["ts"]
    assert config.get("meta.schedule_last_slot") == ""


def test_controller_sync_follows_config(config: Config) -> None:
    controller = ScheduleController(config, clock=lambda: 0.0, idle_provider=lambda: 0.0)
    controller.sync()
    assert not controller.running
    config.set("cleanup.schedule_enabled", True)
    controller.sync()
    assert controller.running
    controller.stop()
    assert not controller.running


def test_controller_ignores_disabled_config(config: Config) -> None:
    controller = ScheduleController(
        config, clock=lambda: _dt(9, 30).timestamp(), idle_provider=lambda: 0.0
    )
    seen: list = []
    controller.due.connect(seen.append)
    assert not controller.tick().should_run
    assert seen == []


# ----------------------------------------------------------------------
# 主窗口接线
# ----------------------------------------------------------------------
def test_main_window_schedule_controller_starts_stopped(main_window) -> None:
    assert not main_window.schedule_controller.running
    main_window.config.set("cleanup.schedule_enabled", True)
    main_window._on_behavior_changed()
    assert main_window.schedule_controller.running


def test_schedule_pids_only_takes_low_activity(main_window) -> None:
    from app.core.scanner import AgentStatus, ProcessMatch

    idle = AgentStatus(
        rule_id="idle",
        name="空闲 Agent",
        running=True,
        cpu_percent=0.5,
        idle_sec=600.0,
        processes=[ProcessMatch(pid=111, name="idle.exe", memory_mb=500, private_mb=400)],
    )
    busy = AgentStatus(
        rule_id="busy",
        name="忙碌 Agent",
        running=True,
        cpu_percent=30.0,
        idle_sec=600.0,
        processes=[ProcessMatch(pid=222, name="busy.exe", memory_mb=500, private_mb=400)],
    )
    main_window.statuses = [idle, busy]

    assert main_window._schedule_pids() == [111]

    main_window.config.set("cleanup.schedule_quiet_only", False)
    assert main_window._schedule_pids() == [111, 222]


def test_schedule_pids_skips_skip_list(main_window) -> None:
    from app.core.scanner import AgentStatus, ProcessMatch

    # 必须用真实存在的规则 id：cleanup_skip_ids() 会把失效的 id 过滤掉
    rule_id = str(main_window.config.rules[0]["id"])
    status = AgentStatus(
        rule_id=rule_id,
        name="被跳过",
        running=True,
        cpu_percent=0.0,
        idle_sec=900.0,
        processes=[ProcessMatch(pid=333, name="s.exe", memory_mb=500, private_mb=400)],
    )
    main_window.statuses = [status]
    main_window.config.set("cleanup.schedule_quiet_only", False)
    assert main_window._schedule_pids() == [333]
    main_window.config.set("cleanup.skip_rule_ids", [rule_id])
    assert main_window._schedule_pids() == []


# ----------------------------------------------------------------------
# v0.28.0：条件化触发（电池 / 工作日）
# ----------------------------------------------------------------------
def test_evaluate_skips_on_battery_by_default() -> None:
    """电池供电是环境条件，比时间更硬：连冷却都还没轮到，先说清为什么不清。"""
    decision = _eval(_dt(9, 30), on_battery=True)
    assert not decision.should_run
    assert "电池" in decision.reason


def test_evaluate_runs_on_battery_when_skip_disabled() -> None:
    decision = _eval(_dt(9, 30), on_battery=True, skip_on_battery=False)
    assert decision.should_run and decision.trigger == "time"


def test_evaluate_weekdays_only_blocks_weekend_slot() -> None:
    """2026-12-19 是周六：按点触发不跑，但空闲触发不受影响。"""
    saturday = _dt(9, 30, day=19)
    assert saturday.weekday() == 5
    blocked = _eval(saturday, weekdays_only=True)
    assert not blocked.should_run
    assert "工作日" in blocked.reason

    idle = _eval(saturday, weekdays_only=True, idle_min=10, idle_sec=900.0)
    assert idle.should_run and idle.trigger == "idle"


def test_evaluate_weekdays_only_allows_monday() -> None:
    """2026-12-21 是周一：同一条规则在周一到周五照常生效。"""
    monday = _dt(9, 30, day=21)
    assert monday.weekday() == 0
    assert _eval(monday, weekdays_only=True).should_run


# ----------------------------------------------------------------------
# v0.28.0：下次触发预告
# ----------------------------------------------------------------------
def test_next_run_hint_covers_every_branch() -> None:
    def hint(now, **overrides):
        kwargs = dict(
            enabled=True,
            times=("09:00",),
            idle_min=0,
            last_ts=0.0,
            last_slot="",
        )
        kwargs.update(overrides)
        return next_run_hint(now, **kwargs)

    assert hint(_dt(8, 0), enabled=False) == "定时清理已关闭"
    assert "电池" in hint(_dt(8, 0), on_battery=True)
    # 未到点：今天
    assert "今天 09:00" in hint(_dt(8, 0))
    # 落在宽限窗口内：下一次 tick 就跑
    assert "宽限窗口内" in hint(_dt(9, 30))
    # 这个时段已经清过 → 明天
    assert "明天 09:00" in hint(_dt(9, 30), last_slot="2026-12-14 09:00")
    # 冷却只作为空闲附注：idle 关掉时不该出现「冷却中」
    assert "冷却" not in hint(_dt(9, 30), last_ts=_dt(9, 10).timestamp())
    cooled = hint(_dt(9, 30), last_ts=_dt(9, 10).timestamp(), idle_min=10)
    assert "空闲触发冷却中" in cooled
    assert "今天 09:00" not in cooled     # 这个时段已经处理过，只能说下一次
    # 周六 + 只工作日 → 跳到周一
    weekend = hint(_dt(10, 0, day=19), weekdays_only=True)
    assert "周一" in weekend and "09:00" in weekend
    # 闲空触发开着时，附注会提前触发
    assert "空闲满 20 分钟" in hint(_dt(10, 0), idle_min=20)


def test_controller_reads_battery_and_matches_hint() -> None:
    controller = ScheduleController(
        object(),
        clock=lambda: _dt(9, 30).timestamp(),
        idle_provider=lambda: 0.0,
        battery_provider=lambda: True,
    )
    # 用一个最小的 config 替身：section() 返回普通 dict
    snapshot = {
        "cleanup": {
            "schedule_enabled": True,
            "schedule_times": ["09:00"],
            "schedule_idle_min": 0,
            "schedule_cooldown_min": 60,
            "schedule_weekdays_only": False,
            "schedule_skip_on_battery": True,
        },
        "meta": {"schedule_last_ts": 0.0, "schedule_last_slot": ""},
    }
    controller.config = type("FakeConfig", (), {"section": lambda self, name: snapshot[name]})()
    decision = controller.tick()
    assert not decision.should_run
    assert "电池" in decision.reason
    assert "电池" in controller.hint()
    # 与纯函数口径一致：同一份快照喂给 evaluate 结果相同
    assert evaluate(
        _dt(9, 30),
        enabled=True,
        times=("09:00",),
        idle_min=0,
        idle_sec=0.0,
        last_ts=0.0,
        last_slot="",
        on_battery=True,
    ).should_run == decision.should_run


# ----------------------------------------------------------------------
# v0.29.0：多时段
# ----------------------------------------------------------------------
def test_multi_slot_runs_second_slot_after_first() -> None:
    """09:00 跑过之后，22:00 不能被「今天已跑」吃掉——这是本次改造的核心。"""
    decision = _eval(
        _dt(22, 3),
        times=("09:00", "22:00"),
        last_slot="2026-12-14 09:00",
        last_ts=_dt(9, 0).timestamp(),
    )
    assert decision.should_run
    assert decision.slot == "2026-12-14 22:00"


def test_multi_slot_first_slot_still_runs_before_second() -> None:
    decision = _eval(_dt(9, 5), times=("09:00", "22:00"))
    assert decision.should_run
    assert decision.slot == "2026-12-14 09:00"


def test_multi_slot_picks_latest_due_slot() -> None:
    """两个时段都到点、都在宽限内时只跑最近那个，不补跑早上那次。"""
    decision = _eval(_dt(12, 40), times=("09:00", "12:30"), grace_min=300)
    assert decision.should_run
    assert decision.slot == "2026-12-14 12:30"


def test_multi_slot_does_not_backfill_earlier_slot() -> None:
    """12:30 已经跑过、09:00 仍在宽限内：不要再补跑 09:00。"""
    decision = _eval(
        _dt(12, 40),
        times=("09:00", "12:30"),
        grace_min=300,
        last_slot="2026-12-14 12:30",
    )
    assert not decision.should_run
    assert "已按点清理过" in decision.reason


def test_multi_slot_all_past_grace_waits() -> None:
    decision = _eval(_dt(23, 0), times=("09:00", "12:30"), grace_min=60)
    assert not decision.should_run
    assert "宽限" in decision.reason


def test_multi_slot_hint_mentions_next_slot_today() -> None:
    text = next_run_hint(
        _dt(10, 0),
        enabled=True,
        times=("09:00", "22:00"),
        idle_min=0,
        last_ts=0.0,
        last_slot="2026-12-14 09:00",
    )
    assert "今天 22:00" in text


def test_multi_slot_hint_counts_slots_for_tomorrow() -> None:
    text = next_run_hint(
        _dt(23, 30),
        enabled=True,
        times=("09:00", "22:00"),
        idle_min=0,
        last_ts=0.0,
        last_slot="2026-12-14 22:00",
    )
    assert "明天 09:00" in text
    assert "2 个时段" in text


def test_slot_key_uses_configured_time_not_actual() -> None:
    assert slot_key(_dt(9, 0)) == "2026-12-14 09:00"


def test_slot_started_already_handled_is_not_retried() -> None:
    """这个时段开始后已经处理过一次（含 skip 记账）就不再来：

    否则「上一次清理还没结束」时会每 30 秒打一次，日志和配置都会被刷。
    """
    decision = _eval(
        _dt(9, 20),
        times=("09:00", "22:00"),
        last_ts=_dt(9, 5).timestamp(),   # 09:05 已按 skip 记过账
    )
    assert not decision.should_run
    assert "还没到 22:00" in decision.reason


def test_multi_slot_runs_even_within_cooldown() -> None:
    """09:00 与 09:30 两个时段、冷却 60 分钟：第二个照常跑。

    这正是 v0.29.0 遗留的问题——冷却把用户明确设定的第二个时段吃掉。
    """
    decision = _eval(
        _dt(9, 31),
        times=("09:00", "09:30"),
        last_slot="2026-12-14 09:00",
        last_ts=_dt(9, 0).timestamp(),
        cooldown_min=60,
    )
    assert decision.should_run
    assert decision.slot == "2026-12-14 09:30"


def test_skip_today_blocks_time_slot() -> None:
    decision = _eval(_dt(9, 30), skip_date="2026-12-14")
    assert not decision.should_run
    assert "手动跳过" in decision.reason


def test_skip_today_does_not_block_idle() -> None:
    """跳过的是「按点」，不是「今天都别清」：人离开电脑照样回收。"""
    decision = _eval(_dt(9, 30), skip_date="2026-12-14", idle_min=10, idle_sec=900.0)
    assert decision.should_run and decision.trigger == "idle"


def test_skip_today_ignored_after_date_changes() -> None:
    decision = _eval(_dt(9, 30, day=15), skip_date="2026-12-14")
    assert decision.should_run
    assert decision.slot == "2026-12-15 09:00"


def test_hint_says_skipped_today() -> None:
    text = next_run_hint(
        _dt(9, 30),
        enabled=True,
        times=("09:00", "22:00"),
        idle_min=0,
        last_ts=0.0,
        last_slot="",
        skip_date="2026-12-14",
    )
    assert "已手动跳过" in text
    assert "明天" in text


def test_config_v10_defaults_and_migration(tmp_path) -> None:
    import json

    from app.core.constants import CONFIG_VERSION

    assert CONFIG_VERSION == 11
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"version": 9, "meta": {"schedule_last_slot": ""}}), encoding="utf-8")
    cfg = Config(str(path))
    assert cfg.get("meta.schedule_skip_date") == ""
    assert cfg.get("version") == 11


def test_config_v9_defaults_and_migration(tmp_path) -> None:
    """v9：单值 schedule_time 升级成列表，旧账本（按天）清空成按时段。"""
    import json

    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "version": 8,
                "cleanup": {"schedule_enabled": True, "schedule_time": "22:30"},
                "meta": {"schedule_last_ts": 1.0, "schedule_last_date": "2026-12-13"},
            }
        ),
        encoding="utf-8",
    )
    cfg = Config(str(path))
    assert cfg.get("cleanup.schedule_times") == ["22:30"]
    assert cfg.get("cleanup.schedule_enabled") is True
    assert cfg.get("meta.schedule_last_slot") == ""
    assert cfg.get("version") > 9      # 迁移会一路升到当前版本
    # 旧键必须真的从文件里消失，否则下次读又会被当来源
    cfg.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert "schedule_time" not in saved["cleanup"]
    assert "schedule_last_date" not in saved["meta"]


def test_migration_keeps_existing_times_list(tmp_path) -> None:
    """已经有多时段（或被手改成列表）的配置：迁移不能把它压回单值。"""
    import json

    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "version": 8,
                "cleanup": {"schedule_times": ["22:00", "09:00", "09:00"]},
            }
        ),
        encoding="utf-8",
    )
    cfg = Config(str(path))
    assert cfg.get("cleanup.schedule_times") == ["09:00", "22:00"]