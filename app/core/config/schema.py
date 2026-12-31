"""schema.py - 配置的类型化骨架。

为什么要有这一层：
  旧版 Config 是「dict + 点路径字符串 + Dict[str, Any]」：拼错键不会报错、
  类型全靠调用方自觉、新增一项设置要同时改默认值、设置页、帮助页，容易漏。
  这里用 dataclass 把每个分组的字段、默认值、取值范围/枚举固定下来，
  默认值、类型校验、键白名单都从同一份定义派生，避免多处不一致。

设计取舍：
  - 对外仍然输出普通 dict（DEFAULTS），所以 Config 的点路径 get/set API 不变；
  - 取值范围与枚举放在 field(metadata=...)，由 coerce_value() 统一执行；
  - 只做「兜底修正」（越界夹取、非法枚举回默认），不做严格拒绝——
    手改坏的配置也不该让程序起不来。
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Tuple, get_type_hints

from ..constants import CONFIG_VERSION
from ..ignore_rules import normalize_entries
from ..schedule import normalize_times
from .rules import DEFAULT_RULES

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# 列表字段的加载/写入上限：防止手改或损坏的 config.json 用超长数组拖慢启动、
# 清理判定与保存。与 rules_store.MAX_RULE_ENTRIES / report.SCHEDULE_LOG_MAX 对齐。
MAX_SKIP_RULE_IDS = 512
MAX_SKIP_ID_CHARS = 128
MAX_PROTECTED_NAMES = 256
MAX_PROTECTED_NAME_CHARS = 128
MAX_SKIP_UNTIL_ENTRIES = 512
MAX_SCHEDULE_LOG_ROWS = 200


def _clean_name_list(items: List[Any], *, limit: int, max_chars: int, lowercase: bool) -> List[str]:
    """去空、限制单项长度 / 条数并保序去重；只扫描有限前缀，坏配置不再放大成本。"""
    cleaned: List[str] = []
    seen: set[str] = set()
    for item in items[: limit * 2]:
        if item is None or isinstance(item, (dict, list, tuple, set)):
            continue
        text = str(item).strip()
        if lowercase:
            text = text.lower()
        text = text[:max_chars]
        if text and text not in seen:
            seen.add(text)
            cleaned.append(text)
            if len(cleaned) >= limit:
                break
    return cleaned


@dataclass
class GeneralSettings:
    minimize_to_tray_on_close: bool = True  # 关闭窗口时驻留托盘
    start_minimized: bool = False  # 开机自启时隐藏窗口（手动启动始终显示）
    run_at_startup: bool = False  # 写注册表 Run 项
    show_tray_icon: bool = True


@dataclass
class MonitorSettings:
    auto_scan: bool = True
    scan_interval_sec: int = field(default=5, metadata={"min": 2, "max": 120})
    # v0.49.0：开机自启后延迟这么久再开始扫描 / 监控，避免和开机高峰抢资源。
    # 0 表示不延迟（手动启动不受影响——延迟只对 --autostart 生效）。
    start_delay_seconds: int = field(default=0, metadata={"min": 0, "max": 600})
    alert_enabled: bool = True
    alert_threshold_mb: int = field(default=800, metadata={"min": 100, "max": 32768})
    alert_cooldown_sec: int = field(default=120, metadata={"min": 10, "max": 3600})
    alert_idle_cpu_max: float = field(default=5.0, metadata={"min": 0.0, "max": 100.0})
    # 空闲需持续多久才认定「冗余」：单次采样抖动不该弹窗
    alert_sustain_sec: int = field(default=60, metadata={"min": 0, "max": 3600})
    # 告警卡自动收起前的停留时长：写死 22 秒时，读长文或手头正忙就来不及点
    alert_dwell_sec: int = field(default=22, metadata={"min": 5, "max": 120})
    # v0.37.0：单 Agent 限值。旧判定要求「内存超阈值 + CPU 空闲 + 空闲持续 60 秒」
    # 三条同时成立，正在干活的 Agent 永远不会触发；这里改成只看内存占用，
    # 一过线就提醒，冷却时间单独放宽到 15 分钟，避免同一个 Agent 反复弹卡。
    agent_limit_enabled: bool = True
    agent_limit_mb: int = field(default=800, metadata={"min": 100, "max": 32768})
    agent_limit_cooldown_sec: int = field(default=900, metadata={"min": 60, "max": 86400})
    # 超限后自动回收该 Agent 的闲置工作集。默认关闭：可能打断用户正在跑的任务。
    agent_limit_auto_clean: bool = False
    system_alert_enabled: bool = False
    system_alert_threshold_pct: int = field(default=90, metadata={"min": 50, "max": 99})
    # 控制台「未识别的大内存进程」里点过忽略的条目，支持 name:/path:/cmdline:
    # 三种范围，最多 100 条；只影响未识别候选，不影响 Agent 规则匹配。
    unmatched_ignore: List[str] = field(default_factory=list)
    # v0.15.0：旧配置里的裸进程名被迁移成 name: 后，提示一次迁移结果。
    # ignore_scope_notice 在用户点「知道了」前保持 True；toast 只弹一次。
    ignore_scope_notice: bool = False
    ignore_scope_toast_shown: bool = False
    # v0.47.0：静默模式——只做自动回收与记录，不弹告警卡 / 系统提示
    silent_mode: bool = False
    # v0.51.0（阶段 B1）：按分钟聚合的内存趋势（trend.db）。
    # trend_enabled 关闭后不再写入新采样，已有数据保留到过期或被清空；
    # trend_retention_days 为滚动保留天数（7–30），每次采样时按它清理过期行。
    trend_enabled: bool = True
    trend_retention_days: int = field(default=14, metadata={"min": 7, "max": 30})
    # v0.68.0（AP80）：本地学习「Agent × 小时时段」基线，仅显著偏离时提醒；
    # 默认开启，可随时关闭；冷却单独放宽，避免持续偏离反复弹卡。
    baseline_alert_enabled: bool = True
    baseline_cooldown_sec: int = field(default=1800, metadata={"min": 60, "max": 86400})
    # beta0.0.9（AP156）：低配 / 省电模式。开启后降低扫描频率、关闭趋势可视化刷新、
    # 减少后台动画与高成本采样，核心守护与手动清理保持可用。
    low_spec_mode: bool = False
    # 自身占用预算（用于设置页 / 诊断展示，超出时降级非核心刷新）。
    own_cpu_budget_pct: float = field(default=3.0, metadata={"min": 0.2, "max": 50.0})
    own_memory_budget_mb: int = field(default=120, metadata={"min": 30, "max": 2048})
    scan_time_budget_ms: int = field(default=1500, metadata={"min": 100, "max": 10000})


@dataclass
class CleanupSettings:
    process_working_set: bool = True
    system_cache_enabled: bool = True
    # 三态：off 不清理 / low 仅低优先级 / all 全量（v4 起，替代旧的两个布尔开关）
    standby_mode: str = field(default="all", metadata={"choices": ("off", "low", "all")})
    clean_modified_list: bool = False
    clean_file_cache: bool = True
    # v6：这些 Agent 在「一键优化」时跳过（手动勾选清理仍然生效）。
    # 只存规则 id，规则被删除后由 Config.cleanup_skip_ids() 自动过滤。
    skip_rule_ids: List[str] = field(default_factory=list)
    # v0.68.0（AP83）：限时跳过到期时间戳（rule_id -> epoch 秒）。
    # 只对 skip_rule_ids 里仍存在的 rule_id 生效；到期后由 Config.expire_cleanup_skips()
    # 自动移出名单，cleanup_skip_ids() 也会在读取时立即过滤掉已到期项。
    skip_until: Dict[str, float] = field(default_factory=dict)
    min_process_memory_mb: int = field(default=50, metadata={"min": 0, "max": 2000})
    # 代价采样窗口（毫秒）：EmptyWorkingSet 之后等多久再读缺页/IO 增量。
    # 250 ms 是「测得到又不至于让一次清理卡住」的折中；重型应用可以调到 1000+ 看真实回补量。
    cost_sample_ms: int = field(default=250, metadata={"min": 0, "max": 3000})
    # v7：定时清理。enabled 为开关；
    # schedule_idle_min 为 0 表示「不按空闲触发」，>0 时系统空闲达到该分钟数即可清一次；
    # schedule_quiet_only 为 True 时只清 CPU 已低下来的 Agent（定时触发没有人工确认，需要更保守）。
    # v9：schedule_times 取代单值 schedule_time，一天可以有几个时刻（升序、最多 6 个）。
    schedule_enabled: bool = False
    schedule_times: List[str] = field(default_factory=lambda: ["09:00"])
    schedule_idle_min: int = field(default=0, metadata={"min": 0, "max": 240})
    schedule_cooldown_min: int = field(default=60, metadata={"min": 5, "max": 720})
    schedule_quiet_only: bool = True
    # v8：条件化触发。weekdays_only 只约束「按点触发」（周末不按点清，空闲触发照旧）；
    # skip_on_battery 在笔记本用电池时整体跳过，避免刚清完又被拉回、白耗续航。
    schedule_weekdays_only: bool = False
    schedule_skip_on_battery: bool = True
    # v0.48.0：场景感知与自动避让。三条只约束「自动路径」（定时清理、空闲触发、
    # 告警自动回收）；手动一键优化与单 Agent 清理永远可用。
    # skip_foreground_agent：前台 Agent 正在被使用时，不自动清它的工作集。
    # pause_on_fullscreen：全屏应用 / 演示模式期间整体让路。
    # pause_on_meeting：摄像头或麦克风被占用（会议 / 录屏）期间整体让路。
    skip_foreground_agent: bool = True
    pause_on_fullscreen: bool = True
    pause_on_meeting: bool = True
    # v0.49.0（阶段 A3）：
    # pause_when_locked：锁屏期间整体让路（登录过程不该被清理抢 IO，也不该弹卡）；
    # schedule_task_backup：把定时清理同步成 Windows 计划任务，程序不在时到点兜底。
    # 默认关：登记系统计划任务属于「写系统状态」，要让用户显式打开。
    pause_when_locked: bool = True
    schedule_task_backup: bool = False
    # v0.50.0（阶段 A4）：保护名单的用户追加项（进程名，小写比较）。
    # 硬保护名单写死在 memory.HARD_PROTECTED_NAMES 里，永远生效且不可移除；
    # 这里只存用户自己加的，清理时合并跳过。
    protected_process_names: List[str] = field(default_factory=list)
    # v0.68.0（AP85）：磁盘清理计划提醒。只发应用内通知，不自动删文件、不自动清理；
    # 默认关闭，开启后按间隔提醒，上次清理/上次提醒会重置计时。
    disk_reminder_enabled: bool = False
    disk_reminder_days: int = field(default=30, metadata={"min": 1, "max": 365})
    # beta0.0.9（AP155）：工作 / 游戏时段自动整理避让；支持跨午夜，手动清理不受影响。
    work_hours_enabled: bool = False
    work_hours_start: str = "09:00"
    work_hours_end: str = "18:00"
    work_hours_weekdays_only: bool = True
    game_hours_enabled: bool = False
    game_hours_start: str = "20:00"
    game_hours_end: str = "23:00"
    game_hours_weekdays_only: bool = False
    # beta0.0.9（AP154）：电池供电时是否暂停自动整理（默认关闭，保持旧行为）。
    pause_on_battery: bool = False


@dataclass
class UISettings:
    theme_mode: str = field(default="light", metadata={"choices": ("dark", "light", "system")})
    # beta0.0.20：界面视觉风格。minimal 为默认扁平原生风，classic 保留微渐变玻璃风。
    theme_style: str = field(default="minimal", metadata={"choices": ("minimal", "classic")})
    # 界面语言：system 跟随 Windows 用户界面语言；其余四种为固定语言。
    # v0.64.0 起在设置页点「应用」即可就地切换，不再要求重启程序。
    language: str = field(
        default="system",
        metadata={"choices": ("system", "zh-CN", "zh-TW", "en", "ja")},
    )
    # 控制台内存占比的仪表样式（v0.64.0）：ring 环形指针 / tide 潮汐液面
    memory_gauge: str = field(default="ring", metadata={"choices": ("ring", "tide")})
    # beta0.0.22：恢复默认黑白主色墨白（与 ui.tokens.DEFAULT_ACCENT 保持一致）
    accent: str = "#18181B"
    # beta0.0.23：精选配色主题（ui.tokens.THEME_PALETTES）。ink 为默认墨白；
    # 其它 id 会同时带出主色、高亮点与极轻表面染色；auto/未知值按自定义 accent 处理。
    theme_palette: str = field(
        default="ink",
        metadata={
            "choices": (
                "ink",
                "violet",
                "rose",
                "coral",
                "amber",
                "lime",
                "emerald",
                "aurora",
                "auto",
            )
        },
    )
    font_family: str = ""
    mono_family: str = ""
    font_scale: int = field(default=100, metadata={"min": 80, "max": 160})
    density: str = field(
        default="standard", metadata={"choices": ("compact", "standard", "comfortable")}
    )
    show_animations: bool = True
    # 动效档位（v0.62.1）：full 完整 / low 低动效 / off 关闭；与旧布尔键双向同步
    motion_level: str = field(default="full", metadata={"choices": ("full", "low", "off")})
    # 高对比模式（v0.68.0 AP92）：auto 跟随 Windows 高对比设置 / on 强制 / off 忽略
    high_contrast: str = field(default="auto", metadata={"choices": ("auto", "on", "off")})
    # beta0.0.7（AP145）：simple 只展示守护核心动作，advanced 展示全部规则/策略/诊断。
    # 只控制显隐，不改任何清理与守护值；首次安装默认 simple，可随时在设置切换。
    experience_mode: str = field(default="simple", metadata={"choices": ("simple", "advanced")})
    expand_by_default: bool = False
    # 控制台 Agent 列表排序：默认/可回收/私有/峰值/名称
    sort_key: str = field(
        default="default",
        metadata={"choices": ("default", "reclaim", "private", "peak", "name")},
    )
    # 设置页停在哪个分区（0 外观 / 1 运行 / 2 规则），下次打开沿用
    settings_section: int = field(default=0, metadata={"min": 0, "max": 2})
    # 窗口不可见（收进托盘 / 最小化）后给自己做一次 EmptyWorkingSet，
    # 把闲置工作集还给系统；可见时不做，否则重绘要付缺页代价。
    trim_on_hide: bool = True


@dataclass
class EcoSettings:
    """持久省内存模式（实验，v0.53.0）：只降低调度机会，不减少内存占用。

    - enabled：总开关，默认关闭；关闭后已作用的进程恢复默认调度。
    - use_eco_qos：Windows 11 EcoQoS（EXECUTION_SPEED），CPU 调度优先级降到「能效」。
    - lower_priority：把进程优先级类降到 BELOW_NORMAL，释放原始优先级类。
    - memory_priority：把内存页优先级降到 2（低于正常 5），系统缺页时先换出它。
    """

    enabled: bool = False
    use_eco_qos: bool = True
    lower_priority: bool = True
    memory_priority: bool = True
    max_targets: int = field(default=200, metadata={"min": 20, "max": 1000})


@dataclass
class LlmSettings:
    """本地 LLM 模型管理（v0.54.0，批次 AP35）。

    - enabled：总开关；关闭后控制台不发任何探测请求，卡片显示「已关闭」。
    - ollama_enabled / lmstudio_enabled / comfyui_enabled：分别控制三个本机服务。
    - *_port：只允许端口可配，主机名固定 127.0.0.1，不提供远端地址配置。
    - show_gpu：是否额外调用本机 nvidia-smi 显示显存；没有显卡时静默隐藏。
    - timeout_sec：单次本机探测超时；短超时避免端口未开时拖慢后台刷新。
    """

    enabled: bool = True
    ollama_enabled: bool = True
    ollama_port: int = field(default=11434, metadata={"min": 1, "max": 65535})
    lmstudio_enabled: bool = True
    lmstudio_port: int = field(default=1234, metadata={"min": 1, "max": 65535})
    comfyui_enabled: bool = True
    comfyui_port: int = field(default=8188, metadata={"min": 1, "max": 65535})
    show_gpu: bool = True
    timeout_sec: float = field(default=0.8, metadata={"min": 0.2, "max": 3.0})


@dataclass
class SceneSettings:
    """场景模式预设与应用内通知中心（v0.55.0，批次 AP36）。

    - preset：当前套用的场景预设键；custom 表示不套用预设。
    - notifications_enabled：是否记录通知中心条目（关闭后不写入新通知）。
    - max_notifications：通知中心最多保留条数（20–300）。
    """

    preset: str = field(
        default="custom",
        metadata={"choices": ("custom", "balanced", "focus", "gaming", "saver")},
    )
    notifications_enabled: bool = True
    max_notifications: int = field(default=100, metadata={"min": 20, "max": 300})


@dataclass
class GuardSettings:
    """性能守护模式（beta0.0.3）：保护任意受管应用，并限制/压制其他进程内存。"""

    enabled: bool = False
    # guard = 守护目标运行时自动启用；global = 用户手动开启后持续压制，直到停止
    mode: str = field(default="guard", metadata={"choices": ("guard", "global")})
    target_rule_ids: List[str] = field(default_factory=list)
    include_target_children: bool = True
    per_app_cap_enabled: bool = True
    per_app_cap_mb: int = field(default=800, metadata={"min": 100, "max": 32768})
    global_cap_enabled: bool = False
    global_cap_mb: int = field(default=4096, metadata={"min": 512, "max": 262144})
    foreground_grace_sec: int = field(default=10, metadata={"min": 0, "max": 300})
    foreground_protect_forever: bool = False
    cooldown_sec: int = field(default=30, metadata={"min": 5, "max": 600})
    idle_only: bool = False
    idle_cpu_max: float = field(default=5.0, metadata={"min": 0.0, "max": 100.0})
    idle_sustain_sec: int = field(default=30, metadata={"min": 0, "max": 3600})
    pause_on_meeting: bool = True
    link_gaming_scene: bool = True
    # beta0.0.9（AP154）：负载感知；CPU/IO 高负载、活跃编译/渲染/调试/游戏、
    # 音频占用时暂停自动回收，信号缺失 fail-closed。
    workload_aware: bool = True
    pause_on_audio: bool = True
    pause_on_battery: bool = False


@dataclass
class UpdateSettings:
    """软件更新通道与自动检查（v0.68.0 AP95）。

    - channel：stable 只接收 stable 清单；beta 同时接收 stable / beta。
    - auto_update：开启后只在本机扫描 feed_dir 里的签名清单并提示可用更新，
      绝不自动替换或启动安装脚本；默认关闭，用户明确控制更新。
    - feed_dir：本地更新源目录（存放签名 manifest 与同目录资产），空表示关闭检查。
    """

    channel: str = field(default="stable", metadata={"choices": ("stable", "beta")})
    auto_update: bool = False
    feed_dir: str = ""


@dataclass
class IntegrationsSettings:
    """外部 Agent 集成（beta0.0.15 AP-180）：本地 stdio MCP Server。

    - mcp_enabled：本地 MCP Server 总开关，默认关闭；关闭时 ``--mcp`` 拒绝服务。
    - mcp_allow_control：写工具（工作集整理 / 设置守护目标）二次授权，默认关闭。
      只读工具不受此开关影响；写工具始终受清理跳过名单、前台/场景避让与
      清理层保护，并记录本地审计日志。
    """

    mcp_enabled: bool = False
    mcp_allow_control: bool = False


@dataclass
class MetaSettings:
    last_cleanup_ts: float = 0.0
    last_cleanup_freed_mb: float = 0.0
    onboarded: bool = False  # 控制台「三步上手」是否已被收起
    # beta0.0.14（AP-178）：首启向导 2.0 完成版本；旧配置为 0
    onboarding_version: int = field(default=0, metadata={"min": 0, "max": 99})
    # v0.0.1：首次启动欢迎弹窗是否已选择「以后不再弹出」
    welcome_notice_dismissed: bool = False
    # v0.68.0（AP81）：首启「按这台电脑推荐默认值」是否已处理（采用或先用默认）
    adaptive_prompt_done: bool = False
    # beta0.0.7（AP146）：首启三步最后选的场景与动作（protect / cleanup / done）
    onboarding_scene: str = ""
    onboarding_action: str = ""
    # v0.68.0（AP82）：场景策略准备状态：进入游戏 / 会议前整理一次并切换预设，
    # 检测到场景结束后恢复原设置。snapshot 保存 before/applied 两份字典，
    # 仅当当前值仍等于 applied 时才回滚，避免覆盖用户在场景期间的主动修改。
    scene_armed: str = ""
    scene_restore_snapshot: Dict[str, Any] = field(default_factory=dict)
    # 清理历史（v5 起）存在 %LOCALAPPDATA%\RamC\history.jsonl，不再进配置
    # v7：定时清理上次触发的时间与日期。日期用来保证「时刻触发每天最多一次」，
    # 时间戳用来做冷却；两者都写在这里，重启后不会因为内存状态丢失而重复清理。
    # v9：账本改成「上次按点触发的时段」（"2026-12-14 09:00"）——多时段下按天记账
    # 会让 22:00 那次被 09:00 吃掉；时间戳仍用来做冷却。
    schedule_last_ts: float = 0.0
    schedule_last_slot: str = ""
    # v10：托盘「今天不再按点清理」写这里（YYYY-MM-DD）；只让按点触发停一天，
    # 空闲触发照旧。跨天后日期对不上，自动失效，不需要定时清理它。
    schedule_skip_date: str = ""
    # v0.47.0：托盘「暂停监控 1 小时」的截止时间戳；0 表示未暂停
    monitor_paused_until: float = 0.0
    # v0.52.0（阶段 B2）：定时清理执行账本，供周报 / 月报算成功率。
    # 每条 {"ts", "trigger", "slot", "ok", "freed_mb", "cleaned"}，只留最近 200 条；
    # 只记「真的执行了」的清理，推迟 / 跳过不记（否则场景避让期间会被刷屏）。
    schedule_log: List[Dict[str, Any]] = field(default_factory=list)
    # v0.68.0（AP85）：上次发出磁盘清理提醒的时间戳（0 表示尚未提醒）
    disk_last_reminder_ts: float = 0.0


SECTIONS: Dict[str, type] = {
    "general": GeneralSettings,
    "monitor": MonitorSettings,
    "cleanup": CleanupSettings,
    "eco": EcoSettings,
    "llm": LlmSettings,
    "scene": SceneSettings,
    "guard": GuardSettings,
    "ui": UISettings,
    "update": UpdateSettings,
    "integrations": IntegrationsSettings,
    "meta": MetaSettings,
}


def _build_specs() -> Dict[str, Tuple[Any, Dict[str, Any]]]:
    """把 dataclass 摊平成 {「分组.字段」: (类型, 约束)}，供校验与文档复用。"""
    specs: Dict[str, Tuple[Any, Dict[str, Any]]] = {}
    for section, cls in SECTIONS.items():
        hints = get_type_hints(cls)
        for item in fields(cls):
            specs[f"{section}.{item.name}"] = (hints[item.name], dict(item.metadata))
    return specs


SPECS = _build_specs()


def default_config() -> Dict[str, Any]:
    """由 dataclass 生成的默认配置；每次返回新对象，避免共享可变状态。"""
    data: Dict[str, Any] = {"version": CONFIG_VERSION}
    for section, cls in SECTIONS.items():
        data[section] = asdict(cls())
    data["agents"] = {"rules": copy.deepcopy(DEFAULT_RULES)}
    return data


DEFAULTS: Dict[str, Any] = default_config()

# 已知键白名单：用于在 set() 时提示拼错的路径（不阻止写入，只告警一次）
KNOWN_KEYS = frozenset(SPECS) | {"version", "agents.rules"}


def _coerce_number(value: Any, tp: type, default: Any, meta: Dict[str, Any]) -> Any:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        # NaN / Infinity 无法安全转成 int，直接回默认值，避免启动时崩溃
        return default
    if tp is int:
        try:
            number = int(round(number))
        except (ValueError, OverflowError):
            return default
    low, high = meta.get("min"), meta.get("max")
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return number


def coerce_value(key: str, value: Any, default: Any = None) -> Any:
    """按 schema 修正一个值：类型不对→回默认，越界→夹取，枚举非法→回默认。"""
    spec = SPECS.get(key)
    if spec is None:
        return value
    tp, meta = spec
    origin = getattr(tp, "__origin__", tp)

    if tp is bool:
        # 手改配置常写成 "false" / "0"，直接 bool() 会得到 True
        if isinstance(value, str):
            return value.strip().lower() not in ("", "0", "false", "no", "off")
        return bool(value)
    if tp in (int, float):
        return _coerce_number(value, tp, default, meta)
    if tp is str:
        text = "" if value is None else str(value)
        choices = meta.get("choices")
        if choices and text not in choices:
            return default
        if key == "ui.accent" and not _HEX_RE.match(text):
            return default
        return text
    if key == "cleanup.skip_until":
        # 手改配置写坏值 / 负时间戳时丢弃坏条目，不因为一条脏数据失去整份限时记录。
        if not isinstance(value, dict):
            return {}
        cleaned_until: Dict[str, float] = {}
        for raw_id, raw_until in value.items():
            if len(cleaned_until) >= MAX_SKIP_UNTIL_ENTRIES:
                break
            rule_id = str(raw_id or "").strip()[:MAX_SKIP_ID_CHARS]
            if not rule_id:
                continue
            try:
                until = float(raw_until)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(until) and until > 0:
                cleaned_until[rule_id] = until
        return cleaned_until
    if origin is list:
        items = value if isinstance(value, list) else list(default or [])
        if key == "cleanup.skip_rule_ids":
            return _clean_name_list(
                items, limit=MAX_SKIP_RULE_IDS, max_chars=MAX_SKIP_ID_CHARS, lowercase=False
            )
        if key == "cleanup.protected_process_names":
            return _clean_name_list(
                items,
                limit=MAX_PROTECTED_NAMES,
                max_chars=MAX_PROTECTED_NAME_CHARS,
                lowercase=True,
            )
        if key == "meta.schedule_log":
            rows = items[-MAX_SCHEDULE_LOG_ROWS:]
            return [row for row in rows if isinstance(row, dict)]
        if key == "guard.target_rule_ids":
            cleaned_ids: List[str] = []
            for item in items[:64]:
                if isinstance(item, (dict, list, tuple, set)):
                    continue
                rule_id = str(item).strip()[:128]
                if rule_id and rule_id not in cleaned_ids:
                    cleaned_ids.append(rule_id)
            return cleaned_ids
        if key == "monitor.unmatched_ignore":
            return normalize_entries(items)
        if key == "cleanup.schedule_times":
            # 手改配置写成 9:0 / 25:00 / 乱序 / 重复 / 超过 6 条，都拉回合法形态；
            # 全都不合法时回默认，别让定时器拿着空列表永远不触发
            return normalize_times(items) or list(default or ["09:00"])
        return items
    return value


def section_defaults(section: str) -> Dict[str, Any]:
    """取某个分组的默认值（拷贝），便于服务层只读快照。"""
    return copy.deepcopy(DEFAULTS.get(section, {}))


def normalize(data: Dict[str, Any]) -> bool:
    """就地修正所有已知键（越界夹取、类型与枚举兜底），返回是否改动。

    手改配置文件写错类型/越界时，这里会自动拉回合法区间，
    而不是让 UI 拿到一个字符串当数字用。AP137：agents.rules 复用
    rules_store._normalize_rule 洗字段并限制条数 / 单项长度，防止恶意超大
    config.json 拖慢启动或让 UI 拿到非法值。
    """
    changed = False
    for key, (_tp, _meta) in SPECS.items():
        section, name = key.split(".", 1)
        node = data.get(section)
        if not isinstance(node, dict) or name not in node:
            continue
        current = node[name]
        fixed = coerce_value(key, current, DEFAULTS[section][name])
        if fixed != current:
            node[name] = fixed
            changed = True
    agents = data.get("agents")
    if isinstance(agents, dict) and "rules" in agents:
        from . import rules_store

        raw_rules = agents.get("rules")
        if not isinstance(raw_rules, list):
            agents["rules"] = copy.deepcopy(DEFAULT_RULES)
            changed = True
        else:
            cleaned: List[Dict[str, Any]] = []
            seen_ids: set[str] = set()
            for item in raw_rules[: rules_store.MAX_RULE_ENTRIES]:
                if not isinstance(item, dict):
                    changed = True
                    continue
                norm = rules_store._normalize_rule(item)
                if norm is None:
                    changed = True
                    continue
                norm["builtin"] = bool(item.get("builtin", False))
                rule_id = str(norm.get("id", ""))
                if rule_id in seen_ids:
                    changed = True
                    continue
                seen_ids.add(rule_id)
                if norm != item:
                    changed = True
                cleaned.append(norm)
            if len(raw_rules) > rules_store.MAX_RULE_ENTRIES:
                changed = True
            agents["rules"] = cleaned
    return changed
