"""界面截图：全站覆盖，深/浅各一套。

用法：`python tools\\shots.py [输出目录]`
不要设 QT_QPA_PLATFORM=offscreen：离屏下中文会变成方框。

覆盖范围（README 引用的图全部包含，文件名对齐 docs/screenshots/）：

- 六个页面：console / history / startup / disk / settings / help（dashboard → console）
- 控制台滚到底的趋势卡：console-trend
- 记录页三个视图 + 下钻：history-agents / history-week / history-filter
- 设置九个分区：appearance / cleanup / monitor / performance / schedule / backup / rules / scene / llm
- 迁移提示：settings-ignore-migration
- 放大字号：console-large-font
- 对话框与告警卡：ignore-dialog / rule-templates / rule-tester / rule-wizard /
  notifications / scan-compare / cleanup-skip-dialog / alert

数据全部是合成的：`datadir.set_override()` 把配置、历史、峰值都收进临时目录，
既不会拍到本机真实清理记录，也不会污染 %APPDATA%。合成而不是靠现场扫描，
是因为这台机器上通常一个 Agent 都没开，空表截图看不出产品在干什么。

注意：窗口尺寸要显式「压」到 1500×1150。高 DPI 或小屏机器上 `show()` 之后
Qt 会按可用桌面区域把窗口缩回去（实测 1500×1150 变成 931×430），截图就变成
一张窄条——所以这里 resize 之后要回读尺寸，不对就再压一次。
"""

from __future__ import annotations

import csv
import math
import random
import sys
import tempfile
import time
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFrame,
    QLabel,
    QScrollArea,
)

from app.core import datadir  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build_check" / "shots"
OUT.mkdir(parents=True, exist_ok=True)
SIZE = QSize(1500, 1150)

TMP = Path(tempfile.mkdtemp(prefix="res_shots_"))
datadir.set_override(TMP)

from app.core.config import Config  # noqa: E402
from app.core.history_store import HistoryStore  # noqa: E402
from app.core.llm import GpuInfo, LlmSnapshot, LoadedModel, ProviderState  # noqa: E402
from app.core.memory import MemorySnapshot  # noqa: E402
from app.core.scanner import AgentStatus, ProcessMatch  # noqa: E402


# ----------------------------------------------------------------------
# 数据夹具：本地模型（v0.54.0）演示快照——截图时不发任何真实网络请求
# ----------------------------------------------------------------------
def _llm_demo_snapshot() -> LlmSnapshot:
    return LlmSnapshot(
        enabled=True,
        scanned_ts=time.time(),
        gpu=GpuInfo("NVIDIA GeForce RTX 4060", 5120, 8188),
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
                        size_bytes=6_591_830_464,
                        vram_bytes=5_333_539_264,
                        detail="8.0B · Q4_K_M",
                    ),
                    LoadedModel(
                        "ollama",
                        "llama3:8b",
                        size_bytes=5_137_025_024,
                        vram_bytes=2_147_483_648,
                        detail="8.0B · Q4_0",
                    ),
                ],
            ),
            ProviderState(
                "lmstudio",
                "LM Studio",
                port=1234,
                reachable=True,
                models=[
                    LoadedModel(
                        "lmstudio",
                        "qwen/qwen3-8b",
                        display_name="Qwen3 8B",
                        size_bytes=5_000_000_000,
                    )
                ],
            ),
            ProviderState(
                "comfyui",
                "ComfyUI",
                port=8188,
                reachable=True,
                note="ComfyUI 不提供已加载模型清单；可一键卸载模型并释放显存与缓存",
            ),
        ],
    )


# ----------------------------------------------------------------------
# 数据夹具
# ----------------------------------------------------------------------
AGENT_FIXTURES = [
    # rule_id, name, vendor, 主进程工作集, 私有提交, 进程数, 空闲秒
    ("claude", "Claude Code", "Anthropic", 1284.0, 1642.0, 6, 940.0),
    ("cursor", "Cursor", "Anysphere", 962.0, 1188.0, 5, 620.0),
    ("codex", "Codex CLI", "OpenAI", 684.0, 812.0, 3, 2100.0),
    ("workbuddy", "WorkBuddy", "字节跳动", 517.0, 604.0, 4, 380.0),
    ("doubao", "豆包桌面端", "字节跳动", 428.0, 556.0, 3, 1240.0),
    ("cline", "Cline", "Cline Bot", 236.0, 288.0, 2, 1500.0),
]

PROC_SUFFIX = ["主进程", "renderer", "helper", "node", "extension-host", "tsserver"]


def build_statuses() -> list[AgentStatus]:
    statuses: list[AgentStatus] = []
    pid = 14820
    for rid, name, vendor, total, private, count, idle in AGENT_FIXTURES:
        share = total / count
        procs = []
        for index in range(count):
            pid += 137
            weight = 1.0 if index == 0 else 0.72 - index * 0.07
            procs.append(
                ProcessMatch(
                    pid=pid,
                    name=f"{name.split()[0].lower()}.exe" if index == 0 else "node.exe",
                    memory_mb=round(share * weight, 1),
                    private_mb=round(private / count * weight, 1),
                    cpu_percent=0.0 if index else round(2.4 + index, 1),
                    cmdline=f"C:\\Program Files\\{name}\\{PROC_SUFFIX[index % len(PROC_SUFFIX)]}.exe",
                    match_reason=f"进程名 {name.split()[0].lower()}.exe",
                )
            )
        statuses.append(
            AgentStatus(
                rule_id=rid,
                name=name,
                vendor=vendor,
                color="#22D3EE",
                builtin=True,
                running=True,
                processes=procs,
                total_memory_mb=total,
                total_private_mb=private,
                cpu_percent=round(sum(p.cpu_percent for p in procs), 1),
                idle_sec=idle,
            )
        )
    return statuses


def write_history() -> None:
    """14 条记录，覆盖四个来源、跨三周，够「按周」视图铺出 3 行。"""
    store = HistoryStore(str(TMP / "history.jsonl"))
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    plan = [
        (0, 3, "一键优化", 1180.0, 1496.0, 42.0, 3),
        (0, 9, "定时清理", 640.0, 812.0, 18.0, 2),
        (1, 15, "Claude Code 提醒清理", 512.0, 654.0, 9.0, 1),
        (1, 20, "选中清理", 284.0, 360.0, 5.0, 1),
        (2, 11, "一键优化", 1320.0, 1688.0, 61.0, 3),
        (3, 9, "定时清理", 596.0, 742.0, 14.0, 2),
        (4, 18, "一键优化", 1486.0, 1902.0, 74.0, 3),
        (5, 9, "定时清理", 688.0, 848.0, 21.0, 2),
        (6, 16, "Cursor 提醒清理", 372.0, 468.0, 7.0, 1),
        (8, 3, "一键优化", 1240.0, 1596.0, 52.0, 3),
        (9, 9, "定时清理", 604.0, 764.0, 16.0, 2),
        (11, 14, "选中清理", 318.0, 402.0, 6.0, 1),
        (13, 10, "一键优化", 1104.0, 1428.0, 38.0, 3),
        (16, 9, "定时清理", 712.0, 884.0, 23.0, 2),
    ]
    rows: list[dict] = []
    for days, hour, scope, freed, reclaimed, cache, procs in plan:
        stamp = (now - timedelta(days=days)).replace(hour=hour)
        pick = AGENT_FIXTURES[: 3 if procs >= 3 else 2]
        agents = [
            {
                "id": rid,
                "name": name,
                "mb": round(freed * weight, 1),
                "procs": 1 if weight < 0.4 else 2,
            }
            for (rid, name, _vendor, _t, _p, _c, _i), weight in zip(
                pick, (0.52, 0.31, 0.17), strict=False
            )
        ]
        record = {
            "ts": stamp.timestamp(),
            "scope": scope,
            "pids": procs,
            "cleaned": procs,
            "skipped": 0 if procs < 3 else 1,
            "freed": freed,
            "reclaimed": reclaimed,
            "cache": cache,
            "level": "L1 + L2" if cache else "L1",
            "system": "缓存待机列表/预取" if cache else "",
            "refaults": int(reclaimed * 0.24),
            "io_read": round(reclaimed * 0.06, 1),
            "io_write": round(reclaimed * 0.03, 1),
            "agents": agents,
        }
        if cache:
            # 带 L2 的那几次补上 60 秒回读结果：记录页的「实测」列才有内容可看
            record["settle"] = {
                "dropped_mb": round(freed * 0.87, 1),
                "freed_mb": freed,
                "rebound_mb": round(freed * 0.06, 1),
            }
        rows.append(record)
    # HistoryStore 按「先写入的是旧的」读回来再反转，所以这里必须按时间正序写
    for record in sorted(rows, key=lambda item: float(item["ts"])):
        store.append(record)


def _wave(
    rng: random.Random,
    hours: float,
    base: float,
    amp: float,
    period_h: float,
    phase: float,
    noise: float,
) -> float:
    point = base + amp * math.sin(2 * math.pi * (hours + phase) / period_h)
    return point + rng.uniform(-noise, noise)


def write_trend(store) -> None:
    """24 小时逐分钟的趋势夹具：一个「只涨不落」、一个「高位未回落」、四个正常波动。

    规则 id 必须用真的（claude-code / codex-cli …），趋势卡按 id 去规则表取颜色，
    AGENT_FIXTURES 里给控制台列表用的 "claude" / "codex" 不是真 id。
    直接用窗口手上那个 TrendStore 写，免得另开连接再关掉。
    """
    rng = random.Random(20261218)
    store.clear()
    end_bucket = int(time.time() // 60) * 60
    for minute in range(-24 * 60, 1):
        stamp = end_bucket + minute * 60
        hours = minute / 60.0

        frac = (minute + 24 * 60) / (24 * 60.0)
        if minute >= -180:
            # 最后 3 小时先冲到 2.5 GB，再停在 2.28 GB 左右：峰值过去了但没回落
            claude = (
                (2280.0 + rng.uniform(-30, 30))
                if minute >= -120
                else (2500.0 + rng.uniform(-30, 30))
            )
        else:
            claude = (
                1400.0
                - 240.0 * frac
                + 110.0 * math.sin(2 * math.pi * minute / 780.0)
                + rng.uniform(-60, 60)
            )
        doubao = 430.0 + 720.0 * frac + rng.uniform(-25, 25)  # 线性爬升：只涨不落
        cursor = _wave(rng, hours, 900.0, 120.0, 9.0, 2.0, 60.0)
        codex = _wave(rng, hours, 640.0, 90.0, 7.0, 1.0, 50.0)
        workbuddy = _wave(rng, hours, 520.0, 70.0, 11.0, 0.0, 40.0)
        cline = _wave(rng, hours, 230.0, 30.0, 8.0, 0.0, 20.0)

        agents = [
            ("claude-code", "Claude Code", claude, claude * 1.2),
            ("cursor", "Cursor IDE", cursor, cursor * 1.1),
            ("codex-cli", "OpenAI Codex CLI", codex, codex * 1.1),
            ("workbuddy", "WorkBuddy", workbuddy, workbuddy * 1.15),
            ("doubao", "豆包桌面端", doubao, doubao * 1.2),
            ("cline", "Cline / Roo Code", cline, cline * 1.1),
        ]
        # 系统已用要跟着 Agent 合计一起动（Agent 也是系统内存的一部分），
        # 否则摘要会出现「Agent 合计涨了 1.8 GB、系统已用却没变」这种自相矛盾
        agent_total = sum(item[2] for item in agents)
        wave = _wave(rng, hours, 0.0, 520.0, 24.0, 6.0, 90.0)
        used = max(6000.0, 7600.0 + agent_total * 1.04 + wave)
        avail = max(300.0, 32768.0 - used - 2600.0)
        pct = used / 32768.0 * 100.0
        store.write_bucket(stamp, used, avail, pct, agents)


def write_scan_csvs() -> tuple[Path, Path]:
    """两次扫描导出：同 6 个 Agent，第二次整体变胖，好让对比表有增有减。"""
    paths = []
    for label, scale in (("before", 1.0), ("after", 1.18)):
        path = TMP / f"scan_{label}.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "agent_id",
                    "agent_name",
                    "vendor",
                    "running",
                    "process_count",
                    "total_mb",
                    "private_mb",
                    "cpu_percent",
                    "idle_sec",
                    "pid",
                    "process_name",
                    "process_mb",
                    "process_private_mb",
                    "can_clean",
                    "keep_hint",
                    "match_reason",
                    "cmdline",
                ]
            )
            for rid, name, vendor, total, private, count, idle in AGENT_FIXTURES:
                factor = scale if rid not in ("cline", "doubao") else scale * 0.92
                writer.writerow(
                    [
                        rid,
                        name,
                        vendor,
                        "是",
                        count,
                        round(total * factor, 1),
                        round(private * factor, 1),
                        "1.8",
                        int(idle),
                        "",
                        "",
                        "",
                        "",
                        "是",
                        "",
                        f"进程名 {name.split()[0].lower()}.exe",
                        "",
                    ]
                )
        paths.append(path)
    return paths[0], paths[1]


# ----------------------------------------------------------------------
# 建窗口
# ----------------------------------------------------------------------
cfg = Config(str(TMP / "config.json"))
cfg.set("monitor.auto_scan", False)
cfg.set("general.minimize_to_tray_on_close", False)
cfg.set("meta.onboarded", True)
write_history()

app = QApplication(sys.argv[:1])
app.setStyle("Fusion")

from app.core import autostart as _autostart  # noqa: E402
from app.core import url_protocol as _url_protocol  # noqa: E402
from app.core import watchdog as _watchdog  # noqa: E402
from app.core.constants import APP_VERSION as _APP_VERSION  # noqa: E402
from app.core.startup_items import RegistryBackend  # noqa: E402
from app.ui import disk_page as _disk_page_module  # noqa: E402
from app.ui import startup_page as _startup_page_module  # noqa: E402
from app.ui.components import AlertPopup  # noqa: E402
from app.ui.ignore_dialog import IgnoreListDialog  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.notifications_dialog import NotificationCenterDialog  # noqa: E402
from app.ui.report_dialog import ReportDialog  # noqa: E402
from app.ui.rule_pack_dialog import RulePackPreviewDialog  # noqa: E402
from app.ui.rule_template_dialog import RuleTemplateDialog  # noqa: E402
from app.ui.rule_tester import RuleTesterDialog  # noqa: E402
from app.ui.rule_wizard import RuleWizardDialog  # noqa: E402
from app.ui.scan_compare_dialog import ScanCompareDialog  # noqa: E402
from app.ui.settings_dialogs import CleanupSkipDialog  # noqa: E402

# 常规卡片里的「开机自启登记情况」读的是本机真实注册表；截图给它一条固定的有效登记，
# 免得文档截图上出现某台机器上的旧版本失效路径
_autostart.describe = lambda: (
    f"已登记：{ROOT / 'release' / f'v{_APP_VERSION}' / f'RamC-{_APP_VERSION}.exe'}",
    True,
)
# 唤醒守护同理：源码运行时 describe() 只说「仅打包版可用」，截图上给它一条固定就绪态
_watchdog.describe = lambda: ("唤醒守护：已就绪（睡眠恢复后自动拉回）", True)
# ramc:// 协议状态读本机注册表；截图固定成「未注册」，避免带出个人机器状态
_url_protocol.protocol_status = lambda: {
    "supported": True,
    "registered": False,
    "command": "",
    "current_command": '"C:\\Apps\\RamC\\RamC.exe" "%1"',
}
_url_protocol.is_registered = lambda: False


class _ShotStartupRegistry(RegistryBackend):
    """启动项截图用的内存注册表：不读真实机器，避免截图带出本机启动项。"""

    def __init__(self) -> None:
        from app.core.autostart import APPROVED_KEY, RUN_KEY, VALUE_NAME

        self.values = {
            ("HKCU", RUN_KEY): {
                "Claude": '"C:\\Apps\\Claude\\claude.exe" --tray',
                "QuarkUpdater": '"C:\\Users\\demo\\AppData\\Local\\QuarkUpdater\\updater.exe"',
                "WeChat": '"C:\\Program Files\\Tencent\\WeChat\\WeChat.exe"',
                VALUE_NAME: '"C:\\Apps\\RamC\\RamC.exe" --autostart',
            },
            (
                "HKLM",
                r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run",
            ): {"Everything": '"C:\\Program Files\\Everything\\Everything.exe" -startup'},
        }
        self.binary: dict = {}
        self.approved = APPROVED_KEY

    def enum_strings(self, root, subkey):
        return list(self.values.get((root, subkey), {}).items())

    def query_binary(self, root, subkey, name):
        return self.binary.get((root, subkey, name))

    def set_binary(self, root, subkey, name, data):
        self.binary[(root, subkey, name)] = data

    def delete_value(self, root, subkey, name):
        self.binary.pop((root, subkey, name), None)


def _build_shot_startup_manager():
    from app.core.startup_items import (
        DISABLED_BYTES,
        SOURCE_FOLDER_USER,
        StartupManager,
    )

    reg = _ShotStartupRegistry()
    user_dir = TMP / "shot_user_startup"
    common_dir = TMP / "shot_common_startup"
    user_dir.mkdir(parents=True, exist_ok=True)
    common_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "Ollama.lnk").write_text("shot", encoding="utf-8")
    (user_dir / "GameViewer.lnk").write_text("shot", encoding="utf-8")
    (user_dir / "WeChat.lnk").write_text("shot", encoding="utf-8")
    (common_dir / "OneDrive.lnk").write_text("shot", encoding="utf-8")
    tasks = [
        {
            "name": "Office Automatic Updates 2.0",
            "path": "\\Microsoft\\Office\\",
            "state": "Ready",
            "actions": "OfficeC2RClient.exe /update user",
        },
        {
            "name": "AD RMS Rights Policy Template Management",
            "path": "\\Microsoft\\Windows\\",
            "state": "Disabled",
            "actions": "rundll32.exe ...",
        },
    ]
    manager = StartupManager(
        manifest_path=TMP / "startup.json",
        disabled_dir=TMP / "startup_disabled",
        user_folder=user_dir,
        common_folder=common_dir,
        registry=reg,
        task_provider=lambda: (tasks, None),
    )
    # 一条注册表项与一条启动文件夹项处于已禁用状态，界面能同时展示禁用态与「恢复」
    reg.binary[("HKCU", reg.approved, "QuarkUpdater")] = DISABLED_BYTES
    shot_items = manager.scan(include_tasks=False).items
    folder = next(
        item
        for item in shot_items
        if item.source == SOURCE_FOLDER_USER and item.name == "GameViewer.lnk"
    )
    manager.set_enabled(folder, False)
    return manager


_SHOT_STARTUP_MANAGER = _build_shot_startup_manager()
vars(_startup_page_module)["StartupManager"] = lambda: _SHOT_STARTUP_MANAGER


class _ShotDiskScanner:
    """磁盘清理截图用的合成扫描器：不读真实磁盘，所有路径 / 大小均为演示值。"""

    def scan(self, age_days: int = 7, categories=None, **_kwargs):
        from app.core.disk_clean import CATEGORY_LABELS, DiskItem, DiskScan

        now = time.time()
        samples = [
            (
                "browser_cache",
                r"C:\Users\demo\AppData\Local\Google\Chrome\User Data\Default\Cache\Cache_Data\f_0a1c2d",
                386 * 1024 * 1024,
                2,
            ),
            (
                "dev_cache",
                r"C:\Users\demo\AppData\Local\npm-cache\_cacache\content-v2\sha512\ab\cd1234",
                612 * 1024 * 1024,
                9,
            ),
            (
                "dev_cache",
                r"C:\Users\demo\AppData\Local\pip\Cache\http\e3\4f9a7b",
                231 * 1024 * 1024,
                14,
            ),
            (
                "crash_dumps",
                r"C:\Users\demo\AppData\Local\CrashDumps\Code.exe.18420.dmp",
                148 * 1024 * 1024,
                6,
            ),
            (
                "browser_cache",
                r"C:\Users\demo\AppData\Local\Microsoft\Edge\User Data\Default\Code Cache\js\index-dir\v5",
                96 * 1024 * 1024,
                3,
            ),
            (
                "user_temp",
                r"C:\Users\demo\AppData\Local\Temp\pip-build-3x8k\temp_wheel.tmp",
                74 * 1024 * 1024,
                11,
            ),
            (
                "user_temp",
                r"C:\Users\demo\AppData\Local\Temp\res_installer_old.log",
                52 * 1024 * 1024,
                21,
            ),
            (
                "dev_cache",
                r"C:\Users\demo\AppData\Local\Yarn\Cache\v6\npm-qwen-3.1.0-node.tgz",
                41 * 1024 * 1024,
                18,
            ),
            (
                "windows_update",
                r"C:\Windows\SoftwareDistribution\Download\a4c1e0\windows-24h2-msu.tmp",
                33 * 1024 * 1024,
                8,
            ),
            (
                "user_temp",
                r"C:\Users\demo\AppData\Local\Temp\shot_old_cache.dat",
                18 * 1024 * 1024,
                25,
            ),
            (
                "browser_cache",
                r"C:\Users\demo\AppData\Local\Mozilla\Firefox\Profiles\ab12.default\cache2\entries\7F3A",
                12 * 1024 * 1024,
                4,
            ),
            ("user_temp", r"C:\Users\demo\AppData\Local\Temp\tmp9a7c.tmp", 6 * 1024 * 1024, 16),
        ]
        wanted = set(categories or [c for c, *_ in samples])
        items = [
            DiskItem(
                path=path,
                category=category,
                category_label=CATEGORY_LABELS[category],
                size=size,
                mtime=now - days * 86400,
                root=path.rsplit("\\", 1)[0],
            )
            for category, path, size, days in samples
            if category in wanted
        ]
        items.sort(key=lambda item: item.size, reverse=True)
        return DiskScan(
            items=items, categories=[], warnings=[], age_days=age_days, scanned_files=1842
        )

    def clean_items(self, *_args, **_kwargs):
        raise RuntimeError("截图脚本不执行真实清理")

    def analyze_large_files(self, **_kwargs):
        from app.core.disk_clean import LargeFile, LargeFileScan

        now = time.time()
        files = [
            LargeFile(
                r"C:\Users\demo\Downloads\Win11_24H2_Chinese_Simplified_x64.iso",
                int(5.6 * 1024**3),
                now - 12 * 86400,
            ),
            LargeFile(r"D:\Videos\project_render_4k.mp4", int(3.2 * 1024**3), now - 3 * 86400),
            LargeFile(
                r"C:\Users\demo\Documents\backup_2024.zip", int(1.8 * 1024**3), now - 40 * 86400
            ),
            LargeFile(r"D:\Videos\demo_录屏_全段.mkv", int(1.1 * 1024**3), now - 8 * 86400),
        ]
        return LargeFileScan(
            files=files,
            total_large=7,
            total_scanned=18420,
            roots=[r"C:\Users\demo\Downloads", r"C:\Users\demo\Videos"],
            min_mb=100,
        )

    def analyze_duplicates(self, **_kwargs):
        from app.core.disk_clean import DuplicateGroup, DuplicateScan

        groups = [
            DuplicateGroup(
                size=812 * 1024 * 1024,
                files=[
                    r"C:\Users\demo\Downloads\Treainer_Setup.exe",
                    r"C:\Users\demo\Downloads\Treainer_Setup (1).exe",
                ],
            ),
            DuplicateGroup(
                size=360 * 1024 * 1024,
                files=[
                    r"C:\Users\demo\Documents\matlab_r2024a.iso",
                    r"C:\Users\demo\Downloads\matlab_r2024a (1).iso",
                    r"D:\Backup\matlab_r2024a.iso",
                ],
            ),
            DuplicateGroup(
                size=48 * 1024 * 1024,
                files=[
                    r"C:\Users\demo\Pictures\report_export.png",
                    r"C:\Users\demo\Downloads\report_export (copy).png",
                ],
            ),
        ]
        return DuplicateScan(
            groups=groups,
            total_groups=3,
            total_wasted_bytes=sum(group.wasted_bytes for group in groups),
            total_scanned=18420,
            hashed_files=36,
            roots=[r"C:\Users\demo\Downloads", r"C:\Users\demo\Documents"],
            min_mb=1,
        )


_SHOT_DISK_SCANNER = _ShotDiskScanner()
vars(_disk_page_module)["DiskCleanScanner"] = lambda: _SHOT_DISK_SCANNER

window = MainWindow(cfg)
window.resize(SIZE)
window.show()

STATUSES = build_statuses()
SNAPSHOT = MemorySnapshot.capture()


def pump(ms: int = 240) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.008)


def fit_window() -> None:
    for _ in range(12):
        if window.size() == SIZE:
            return
        window.resize(SIZE)
        pump(150)


pump(700)
fit_window()

# 先跑一次真扫描：设置页「扫描性能」那张卡的分段耗时只认真实一轮的数字，
# 编一组假的写进文档截图不合适。扫完再把手上的合成状态喂回控制台，
# 这样控制台是「示例数据」、性能卡是「这台机器的真数」。
pump(500)
window.scan_service.request_scan()
pump(2500)

# 页面里本来要走「扫描 → 回调」才会填的数据，这里直接喂进去
window.statuses = list(STATUSES)
window.dashboard.set_statuses(list(STATUSES))
window.dashboard.update_memory(SNAPSHOT)
window.history_page.refresh()
# 真扫描会往 trend.db 写当前这一分钟的真实样本，这里清掉重写 24 小时夹具；
# 然后把窗口手上的 store 摘掉，免得后面的状态回调又往临时库里写
SHOT_TREND_STORE = None
if getattr(window, "trend_store", None) is not None:
    write_trend(window.trend_store)
    window.dashboard.refresh_trend()
    SHOT_TREND_STORE = window.trend_store
window.trend_store = None  # type: ignore[assignment]
pump(300)


def save(name: str, pixmap) -> None:
    path = OUT / f"{name}.png"
    pixmap.save(str(path), "PNG")
    print(f"{path.name:38s} {pixmap.width()}x{pixmap.height()} {path.stat().st_size:,} B")


def shot(name: str) -> None:
    fit_window()
    save(name, window.grab())


def _settings_area() -> QScrollArea | None:
    page = window.settings_page
    if page.pages.currentIndex() == 1:
        current = page._runtime_stack.currentWidget()
        return current if isinstance(current, QScrollArea) else None
    area = page.pages.currentWidget()
    return area if isinstance(area, QScrollArea) else None


def card_by_title(title: str) -> QFrame | None:
    area = _settings_area()
    if area is None:
        return None
    for label in area.findChildren(QLabel, "CardTitle"):
        if label.text().strip() == title:
            parent = label.parentWidget()
            return parent if isinstance(parent, QFrame) else None
    return None


def scroll_to(title: str) -> None:
    area = _settings_area()
    card = card_by_title(title)
    if not isinstance(area, QScrollArea) or card is None:
        print(f"  ! 找不到卡片「{title}」")
        return
    body = area.widget()
    if body is None:
        return
    y = card.mapTo(body, QPoint(0, 0)).y()
    area.verticalScrollBar().setValue(max(0, y - 6))
    pump(220)


def grab_dialog(name: str, dialog, size: tuple[int, int] | None = None) -> None:
    if size is not None:
        dialog.resize(*size)
    dialog.show()
    pump(360)
    save(name, dialog.grab())
    dialog.close()
    dialog.deleteLater()
    pump(120)


def switch_settings(section: int, card: str | None = None) -> None:
    window._switch_page(2)
    # 分区头的分段控件要跟着走：只调 _switch_section 的话，界面显示的是「运行」，
    # 上面那排还亮着「外观」，截图一眼就能看出来（这也是脚本先发现的问题）
    window.settings_page.seg_section.setCurrentIndex(section, animate=False)
    window.settings_page._switch_section(section)
    if section == 1:
        from app.ui.settings import RUN_TAB_GROUPS

        tab_index = 0
        if card:
            for idx, (_name, names) in enumerate(RUN_TAB_GROUPS):
                if card in names:
                    tab_index = idx
                    break
            else:
                # 有些截图按卡片标题滚动（如「省内存模式（实验）」「本地模型管理」
                # 属于「清理策略」，「配置备份」属于「备份」），按实际卡片所在
                # 的运行子页定位，避免切错页签后找不到卡片。
                for idx, _group in enumerate(RUN_TAB_GROUPS):
                    scroll = window.settings_page._runtime_stack.widget(idx)
                    if scroll is None:
                        continue
                    titles = {
                        lab.text().strip() for lab in scroll.findChildren(QLabel, "CardTitle")
                    }
                    if card in titles:
                        tab_index = idx
                        break
        window.settings_page.seg_runtime.setCurrentIndex(tab_index, animate=False)
        window.settings_page._switch_runtime_tab(tab_index)
    pump(260)
    if card:
        scroll_to(card)


def switch_history(view: int = 0, agent: tuple[str, str] | None = None) -> None:
    window._switch_page(1)
    page = window.history_page
    page.seg_view.setCurrentIndex(view, animate=False)
    page._on_view_changed(view)
    if agent is not None:
        page.filter_agent(*agent)
    pump(300)


def capture_mode(mode: str) -> None:
    cfg.set("ui.theme_mode", mode)
    cfg.set("ui.font_scale", 100)
    window._apply_theme()
    with suppress(Exception):  # 截图工具本身不应因设置页未构建而失败
        window.settings_page.seg_mode.setCurrentIndex(
            ["dark", "light", "system"].index(mode), animate=False
        )
    pump(420)

    # ---- 控制台 ----
    window._switch_page(0)
    window.dashboard.set_llm_snapshot(_llm_demo_snapshot())
    # v0.55.0：通知中心未读角标（每次模式重建演示通知，避免越积越多）
    window.notification_store.clear()
    _now_ts = time.time()
    window.notification_store.add(
        "alert",
        "「Claude Code」超过单 Agent 限值",
        "当前占用 1,284 MB，限值 800 MB；可右键 Agent 调整阈值。",
        level="warn",
        rule_id="claude",
        ts=_now_ts - 90,
    )
    window.notification_store.add(
        "scene",
        "场景避让：检测到全屏应用",
        "自动清理与告警已暂避让，场景结束后自动恢复；手动一键优化仍可用。",
        ts=_now_ts - 600,
    )
    window.notification_store.add(
        "clean",
        "一键优化完成 · 释放 842 MB",
        "清的是：Claude Code、Cursor、Trae CN。",
        level="ok",
        ts=_now_ts - 3600,
    )
    window.dashboard.set_notifications_unread(window.notification_store.unread_count())
    pump(280)
    shot(f"console-{mode}")
    # 趋势卡与本地模型卡在控制台底部（首屏让给「谁在占 + 一键优化」），各拍一张
    scroll_bar = window.dashboard._scroll_area.verticalScrollBar()
    content = window.dashboard._scroll_area.widget()
    if content is not None:
        trend_y = window.dashboard.trend_card.mapTo(content, QPoint(0, 0)).y() - 10
        scroll_bar.setValue(max(0, min(trend_y, scroll_bar.maximum())))
    pump(260)
    shot(f"console-trend-{mode}")
    scroll_bar.setValue(scroll_bar.maximum())
    pump(260)
    shot(f"console-llm-{mode}")
    scroll_bar.setValue(0)
    pump(120)

    # ---- 记录页三视图 + 下钻 ----
    switch_history(0)
    shot(f"history-{mode}")
    switch_history(2)
    shot(f"history-week-{mode}")
    switch_history(1)
    shot(f"history-agents-{mode}")
    switch_history(0)
    window.history_page.filter_agent("claude", "Claude Code")
    pump(300)
    shot(f"history-filter-{mode}")
    window.history_page.clear_agent_filter()
    pump(200)

    # ---- 启动项页 ----
    window._switch_page(4)
    pump(120)
    for _ in range(60):
        if not window.startup_page._scan_running:
            break
        pump(100)
    pump(200)
    shot(f"startup-{mode}")

    # ---- 磁盘清理页（合成扫描器，不触碰真实磁盘） ----
    window._switch_page(5)
    pump(120)
    for _ in range(60):
        if not window.disk_page._scan_running:
            break
        pump(100)
    pump(200)
    disk_page = window.disk_page
    # 勾选前两行展示「已勾选 / 预计释放」统计与可用的清理按钮
    for index in range(min(2, disk_page.tree.topLevelItemCount())):
        row = disk_page.tree.topLevelItem(index)
        if row is not None:
            row.setCheckState(0, Qt.CheckState.Checked)
    pump(160)
    shot(f"disk-{mode}")
    disk_page._analyze_large()
    disk_page._analyze_duplicates()
    pump(240)
    disk_bar = disk_page.scroll_area.verticalScrollBar()
    disk_bar.setValue(disk_bar.maximum())
    pump(260)
    shot(f"disk-analysis-{mode}")
    disk_bar.setValue(0)
    pump(120)

    # ---- 帮助 ----
    window._switch_page(3)
    pump(320)
    help_page = window.help_page
    help_page.strip._hover = -1
    help_page.strip._animate_to(help_page.strip._equal_weights(), 0)
    pump(120)
    shot(f"help-{mode}")
    help_page._show_detail(1)
    pump(360)
    shot(f"help-detail-{mode}")
    help_page._back_to_cards()
    pump(280)

    # ---- 设置：八个分区 ----
    for section, card, name in (
        (0, None, "settings-appearance"),
        (1, None, "settings-general"),
        (1, "场景模式与通知中心", "settings-scene"),
        (1, "清理策略", "settings-cleanup"),
        (1, "省内存模式（实验）", "settings-eco"),
        (1, "本地模型管理", "settings-llm"),
        (1, "监控与告警", "settings-monitor"),
        (1, "扫描性能", "settings-performance"),
        (1, "定时清理", "settings-schedule"),
        (1, "配置备份", "settings-backup"),
        (1, "自检", "settings-doctor"),
        (2, None, "settings-rules"),
    ):
        switch_settings(section, card)
        shot(f"{name}-{mode}")
        if name == "settings-rules":
            wheel_dialog = window.settings_page._make_rule_action_wheel_dialog()
            grab_dialog(f"rule-wheel-{mode}", wheel_dialog, (420, 470))

    # ---- 忽略名单迁移提示（只在这里打开，别污染 monitor 那张） ----
    cfg.set("monitor.ignore_scope_notice", True)
    window.settings_page.refresh_ignore_scope_notice()
    switch_settings(1, "监控与告警")
    shot(f"settings-ignore-migration-{mode}")
    cfg.set("monitor.ignore_scope_notice", False)
    window.settings_page.refresh_ignore_scope_notice()

    # ---- 对话框 ----
    grab_dialog(
        f"ignore-dialog-{mode}",
        IgnoreListDialog(
            [
                "name:Code.exe",
                "path:C:\\Users\\demo\\AppData\\Local\\Programs\\Microsoft VS Code",
                "name:node.exe",
                "path:D:\\Tools\\ollama",
            ],
            window,
        ),
        (900, 640),
    )
    grab_dialog(f"rule-templates-{mode}", RuleTemplateDialog(window), (1180, 720))
    grab_dialog(f"rule-pack-preview-{mode}", _rule_pack_preview(), (880, 660))
    grab_dialog(f"rule-wizard-{mode}", _rule_wizard(), (720, 640))
    grab_dialog(f"rule-tester-{mode}", _rule_tester())
    grab_dialog(
        f"notifications-{mode}",
        NotificationCenterDialog(window.notification_store, window),
        (680, 560),
    )
    # 跳过名单先填两条，否则打开是一个几百像素高的空框，看不出它在管什么
    for skipped in ("cursor", "codex-cli", "chatgpt"):
        cfg.set_cleanup_skip(skipped, True)
    grab_dialog(f"cleanup-skip-dialog-{mode}", CleanupSkipDialog(cfg, window), (640, 520))
    for skipped in ("cursor", "codex-cli", "chatgpt"):
        cfg.set_cleanup_skip(skipped, False)
    grab_dialog(f"scan-compare-{mode}", _scan_compare())

    # v0.52.0：周报 / 月报（跳过名单先加 cursor 展示「已采纳」，再塞几条定时账本）
    cfg.set_cleanup_skip("cursor", True)
    _now = datetime.now().replace(second=0, microsecond=0)
    cfg.set(
        "meta.schedule_log",
        [
            {
                "ts": (_now - timedelta(hours=3)).timestamp(),
                "trigger": "time",
                "slot": f"{(_now - timedelta(hours=3)).strftime('%Y-%m-%d %H:%M')}",
                "ok": True,
                "freed_mb": 640.0,
                "cleaned": 2,
            },
            {
                "ts": (_now - timedelta(days=1)).timestamp(),
                "trigger": "time",
                "slot": f"{(_now - timedelta(days=1)).strftime('%Y-%m-%d %H:%M')}",
                "ok": True,
                "freed_mb": 596.0,
                "cleaned": 2,
            },
            {
                "ts": (_now - timedelta(days=2)).timestamp(),
                "trigger": "time",
                "slot": f"{(_now - timedelta(days=2)).strftime('%Y-%m-%d %H:%M')}",
                "ok": False,
                "freed_mb": 0.0,
                "cleaned": 0,
            },
        ],
        autosave=False,
    )
    grab_dialog(f"report-dialog-{mode}", ReportDialog(cfg, SHOT_TREND_STORE), (1040, 820))
    cfg.set_cleanup_skip("cursor", False)
    cfg.set("meta.schedule_log", [], autosave=False)

    # ---- 告警卡 ----
    popup = AlertPopup("claude", "Claude Code", 1284.0, 0, QGuiApplication.primaryScreen())
    popup.show()
    pump(420)
    save(f"alert-{mode}", popup.grab())
    popup.close()
    popup.deleteLater()
    pump(150)

    # v0.37.0：单 Agent 限值告警——只看内存有没有过线，不等 CPU 空闲
    limit_popup = AlertPopup(
        "claude",
        "Claude Code",
        1284.0,
        0,
        QGuiApplication.primaryScreen(),
        reason="limit",
        limit_mb=800,
    )
    limit_popup.show()
    pump(420)
    save(f"alert-limit-{mode}", limit_popup.grab())
    limit_popup.close()
    limit_popup.deleteLater()
    pump(150)


def _rule_tester():
    dialog = RuleTesterDialog(list(cfg.rules), window)
    dialog.resize(760, 560)
    dialog.edt_name.setText("Doubao.exe")
    dialog.edt_cmd.setText(r"C:\Users\demo\AppData\Local\Doubao\Doubao.exe --type=renderer")
    dialog.edt_exe.setText(r"C:\Users\demo\AppData\Local\Doubao")
    # setText 会把光标放到末尾，QLineEdit 就滚到右边、只露出路径的后半截
    for editor in (dialog.edt_cmd, dialog.edt_exe):
        editor.setCursorPosition(0)
    pump(120)
    return dialog


def _rule_wizard():
    dialog = RuleWizardDialog(list(cfg.rules), parent=window)
    dialog.resize(740, 660)
    for row in range(dialog.list_start.count()):
        item = dialog.list_start.item(row)
        if item is not None and item.data(Qt.ItemDataRole.UserRole) == "tpl-vllm":
            dialog.list_start.setCurrentRow(row)
            break
    dialog._go_next()
    dialog._go_next()
    dialog.edt_test_name.setText("python.exe")
    dialog.edt_test_cmd.setText(
        "python -m vllm.entrypoints.openai.api_server --model qwen2.5-7b-instruct"
    )
    dialog.edt_test_exe.setText(r"D:\models\venv\Scripts\python.exe")
    for editor in (dialog.edt_test_cmd, dialog.edt_test_exe):
        editor.setCursorPosition(0)
    dialog._refresh_verify()
    pump(150)
    return dialog


def _rule_pack_preview():
    """规则包预览截图：合成的已验签但公钥未受信任状态，带 3 条新增 + 1 条重复。"""
    from app.core.rule_pack import PackPreview

    fresh = [
        {
            "name": "LocalAI Worker",
            "vendor": "LocalAI",
            "process_names": ["localai-worker.exe"],
            "cmdline_keywords": ["--serve"],
            "mcp": False,
        },
        {
            "name": "Open Interpreter",
            "vendor": "Open Interpreter",
            "process_names": ["interpreter.exe"],
            "cmdline_keywords": ["--local"],
            "mcp": False,
        },
        {
            "name": "Agent Shell MCP",
            "vendor": "Community",
            "mcp": True,
            "cmdline_keywords": ["mcp-server"],
            "parent_names": ["node.exe"],
        },
    ]
    duplicate = {
        "name": "已有 Agent（条件重复，将跳过）",
        "vendor": "Community",
        "process_names": ["doubao.exe"],
        "cmdline_keywords": [],
    }
    preview = PackPreview(
        ok=True,
        path=r"D:\Rules\team-agents.rpack.json",
        pack_id="pack_team_agents_2026",
        name="团队 Agent 规则包",
        version="1.2.0",
        publisher="RamC 社区",
        description="常见本地 AI Agent 的进程与命令行匹配条件；导入时生成新 id，不覆盖内置规则。",
        checksum_ok=True,
        checksum="a3f1c9d84b2e7f6051d0c4a9b8e2f7316c5d4e3b2a1908f7e6d5c4b3a291807f",
        signature_status="valid_untrusted",
        signature_detail="签名有效，但公钥尚未受信任（9f3c2a1b7d4e6f80）",
        signer_key_id="9f3c2a1b7d4e6f80",
        signer_public_key={"n": "00", "e": "010001"},
        rules=[*fresh, duplicate],
        fresh=list(fresh),
        skipped=1,
        warnings=[
            "签名公钥未受信任：确认导入时可勾选信任该公钥，之后同一发布者会显示为已受信任",
        ],
    )
    dialog = RulePackPreviewDialog(preview, window)
    dialog.resize(880, 660)
    pump(150)
    return dialog


def _scan_compare():
    before, after = write_scan_csvs()
    dialog = ScanCompareDialog(window)
    dialog.resize(1240, 780)
    dialog.set_files(str(before), str(after))
    dialog._compare()
    pump(150)
    return dialog


def capture_large_font(mode: str) -> None:
    cfg.set("ui.theme_mode", mode)
    cfg.set("ui.font_scale", 130)
    window._apply_theme()
    pump(420)
    window._switch_page(0)
    pump(280)
    shot(f"console-large-font-{mode}")
    # README 一直引用的是不带后缀的 console-large-font.png，用深色那张顶上
    if mode == "dark":
        shot("console-large-font")
    cfg.set("ui.font_scale", 100)


for mode_name in ("dark", "light"):
    capture_mode(mode_name)
    capture_large_font(mode_name)

# v0.60.0：英文界面（验证主窗口 / 设置 / 无障碍链路；默认语言仍是简体中文）
from app.core import i18n as _i18n  # noqa: E402
from app.ui.accessibility import apply_ui_support  # noqa: E402

_i18n.set_language("en")
apply_ui_support(window)
cfg.set("ui.theme_mode", "dark")
window._apply_theme()
switch_settings(0)
shot("settings-appearance-en-dark")
cfg.set("ui.theme_mode", "light")
window._apply_theme()
pump(300)
switch_settings(0)
shot("settings-appearance-en-light")

# v0.63.2：英文业务页（验证树表 / 表头 / 动态文案与帮助英文手册）
for page_index, page_name, attr in (
    (0, "console", "dashboard"),
    (1, "history", "history_page"),
    (3, "help", "help_page"),
    (4, "startup", "startup_page"),
    (5, "disk", "disk_page"),
):
    window._switch_page(page_index)
    pump(260)
    page = getattr(window, attr, None)
    if page is not None:
        apply_ui_support(page)
        pump(160)
    shot(f"{page_name}-en-light")

window.close()
print("done")
