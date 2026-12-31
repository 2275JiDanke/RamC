"""disk_page.py - 磁盘清理页（v0.57.0，阶段 C2）。

流程：选白名单类别与年龄阈值 → 扫描预览 → 手动勾选 → 确认清理 → 优先移入回收站。
页面下方另有大文件与重复文件只读分析，只展示统计结果，不提供删除入口。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n
from ..core.disk_clean import (
    AGE_CHOICES,
    CATEGORIES,
    DEFAULT_AGE_DAYS,
    DEFAULT_REMINDER_DAYS,
    REMINDER_DAY_CHOICES,
    DiskCleanScanner,
    DiskItem,
    DiskLastClean,
    DiskScan,
    DuplicateScan,
    LargeFileScan,
    estimate_reclaim,
    load_last_clean,
    reminder_status,
    save_last_clean,
)
from ..core.format import fmt_bytes, fmt_time
from ..resources import vector
from . import tokens as tk
from .async_bridge import emit_if_alive
from .components import (
    ConsoleBackdrop,
    ConsoleHeader,
    EmptyState,
    GlassCard,
    StatBlock,
    icon_button,
    layout_of,
)
from .error_guidance import with_next_step
from .safe_text import escape_qt_text

AGE_LABELS: Dict[int, str] = {
    0: "全部（不按年龄）",
    1: "1 天",
    7: "7 天",
    14: "14 天",
    30: "30 天",
    90: "90 天",
}


_OS_ERROR_PHRASES = {
    "拒绝访问。": {
        "zh-TW": "存取被拒。",
        "en": "Access denied.",
        "ja": "アクセスが拒否されました。",
    },
    "系统找不到指定的文件。": {
        "zh-TW": "系統找不到指定的檔案。",
        "en": "The system cannot find the file specified.",
        "ja": "指定されたファイルが見つかりません。",
    },
    "系统找不到指定的路径。": {
        "zh-TW": "系統找不到指定的路徑。",
        "en": "The system cannot find the path specified.",
        "ja": "指定されたパスが見つかりません。",
    },
    "另一个程序正在使用此文件，进程无法访问。": {
        "zh-TW": "另一個程式正在使用此檔案，處理程序無法存取。",
        "en": "The process cannot access the file because it is being used by another process.",
        "ja": "別のプロセスがこのファイルを使用しているため、プロセスはファイルにアクセスできません。",
    },
    "文件名、目录名或卷标语法不正确。": {
        "zh-TW": "檔案名稱、目錄名稱或磁碟區標籤語法不正確。",
        "en": "The file name, directory name, or volume label syntax is incorrect.",
        "ja": "ファイル名、ディレクトリ名、またはボリューム ラベルの構文が正しくありません。",
    },
    "文件名或扩展名太长。": {
        "zh-TW": "檔案名稱或副檔名太長。",
        "en": "The file name or extension is too long.",
        "ja": "ファイル名または拡張子が長すぎます。",
    },
}


def _localized_warnings(warnings: Any, limit: int) -> str:
    """扫描核心输出的是简体中文警告，展示前按当前语言逐条翻译。

    OSError 的系统错误文本来自中文版 Windows（例如「拒绝访问。」），
    核心模板翻译后仍会残留；这里按当前语言把常见 WinError 文本一并本地化。
    """
    locale = i18n.current_locale()
    items: List[str] = []
    for raw in list(warnings or [])[: max(0, int(limit))]:
        text = i18n.translate_text(str(raw))
        if locale != "zh-CN":
            for zh_phrase, translations in _OS_ERROR_PHRASES.items():
                if zh_phrase in text:
                    text = text.replace(zh_phrase, translations.get(locale, zh_phrase))
        items.append(text)
    separator = "；" if locale in ("zh-CN", "zh-TW") else "; "
    return separator.join(items)


class _DiskScanBridge(QObject):
    """后台扫描线程 → 主线程的完成通知。"""

    done = Signal(object)
    failed = Signal(str)


class DiskCleanConfirmDialog(QDialog):
    """清理前确认：明确告知文件优先进入回收站，永久删除需显式勾选回退。"""

    def __init__(
        self,
        count: int,
        total_bytes: int,
        categories: Sequence[str],
        age_days: int,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("确认清理")
        self.setModal(True)
        self.setMinimumWidth(480)
        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(22), token.sp(18), token.sp(22), token.sp(16))
        outer.setSpacing(token.sp(12))

        title = QLabel(i18n.tr("确认清理选中的 {count} 个文件？", count=count))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        outer.addWidget(title)

        locale = i18n.current_locale()
        cat_sep = "、" if locale in ("zh-CN", "zh-TW", "ja") else ", "
        translated_categories = [i18n.translate_text(cat) for cat in categories]
        cat_text = cat_sep.join(translated_categories) if translated_categories else "—"
        age_text = i18n.translate_text(AGE_LABELS.get(age_days, f"{age_days} 天"))
        summary = QLabel(
            i18n.tr(
                "合计 {size} · 年龄阈值 {age} · 类别：{categories}",
                size=fmt_bytes(total_bytes),
                age=age_text,
                categories=cat_text,
            )
        )
        summary.setObjectName("FieldDesc")
        summary.setTextFormat(Qt.PlainText)
        summary.setWordWrap(True)
        outer.addWidget(summary)

        note = QLabel(
            i18n.tr(
                "这些文件会优先移入系统回收站，可在回收站中还原。\n"
                "白名单根目录、用户目录本身与程序数据目录永远不会被当作清理目标；"
                "被占用的文件会跳过并列入失败原因。"
            )
        )
        note.setObjectName("Hint")
        note.setTextFormat(Qt.PlainText)
        note.setWordWrap(True)
        outer.addWidget(note)

        self.chk_permanent = QCheckBox("回收站不可用时改为永久删除（不推荐，无法从回收站还原）")
        self.chk_permanent.setChecked(False)
        self.chk_permanent.setToolTip(
            "默认不勾选：回收站调用失败或被占用时直接跳过并报告，不会永久删除文件"
        )
        outer.addWidget(self.chk_permanent)

        footer = QHBoxLayout()
        footer.setSpacing(token.sp(10))
        footer.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)
        self.btn_confirm = QPushButton("确认清理")
        self.btn_confirm.setObjectName("Danger")
        self.btn_confirm.setCursor(Qt.PointingHandCursor)
        self.btn_confirm.clicked.connect(self.accept)
        footer.addWidget(self.btn_confirm)
        outer.addLayout(footer)

    @property
    def allow_permanent(self) -> bool:
        return bool(self.chk_permanent.isChecked())


class DiskPage(QWidget):
    statusMessage = Signal(str)

    def __init__(
        self,
        scanner: Optional[DiskCleanScanner] = None,
        parent: Optional[QWidget] = None,
        *,
        config: Optional[object] = None,
        state_path: Optional[Path] = None,
        now_func: Optional[object] = None,
    ) -> None:
        super().__init__(parent)
        # 兼容旧调用 DiskPage(config)：把具备 get() 的配置对象识别为 config。
        if (
            scanner is not None
            and config is None
            and not hasattr(scanner, "scan")
            and hasattr(scanner, "get")
        ):
            config = scanner
            scanner = None
        self.config: Any = config
        self._state_path = Path(state_path) if state_path is not None else None
        self._now_func = now_func if callable(now_func) else time.time
        self.scanner = scanner or DiskCleanScanner()
        self._scan = DiskScan(age_days=DEFAULT_AGE_DAYS)
        self._scan_done = False
        self._scan_error_message: Optional[str] = None
        self._last_clean_summary: Optional[tuple[int, int, int, str]] = None
        self._last_clean_record: Optional[DiskLastClean] = (
            load_last_clean(self._state_path) if self._state_path is not None else None
        )
        self._items_by_path: Dict[str, DiskItem] = {}
        self._checked_paths: set[str] = set()
        self._rendering = False
        self.large_result: Optional[LargeFileScan] = None
        self.duplicate_result: Optional[DuplicateScan] = None

        token = tk.current()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        outer.setSpacing(token.sp(16))

        self.header = ConsoleHeader(
            "磁盘清理",
            "只读扫描白名单类别；按年龄阈值筛选，确认后优先移入回收站",
            icon_name="layers",
            status_text="只读扫描 · 可恢复",
            status_tone="paused",
        )
        self.btn_refresh = icon_button(
            "refresh",
            "按当前类别与年龄阈值重新扫描",
            icon_size=token.sp(16),
            box=34,
            level="accent",
            object_name="ConsoleIcon",
        )
        self.btn_refresh.clicked.connect(lambda: self.refresh())
        self.header.add_action(self.btn_refresh)
        outer.addWidget(self.header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        self.scroll_area = scroll

        content = ConsoleBackdrop()
        body = QVBoxLayout(content)
        body.setContentsMargins(token.sp(2), token.sp(10), token.sp(10), token.sp(14))
        body.setSpacing(token.sp(18))
        self._body_layout = body
        scroll.setWidget(content)

        # ---- 总览 ----
        summary = GlassCard(spacing=16, padding=22, tone="hero")
        summary_head = QHBoxLayout()
        summary_head.setSpacing(token.sp(10))
        summary_title = QLabel("清理总览")
        summary_title.setObjectName("CardTitle")
        summary_head.addWidget(summary_title)
        self.lbl_scan_chip = QLabel("尚未扫描")
        self.lbl_scan_chip.setTextFormat(Qt.PlainText)
        self.lbl_scan_chip.setObjectName("ChipDim")
        self.lbl_scan_chip.setAlignment(Qt.AlignCenter)
        self.lbl_scan_chip.setFixedHeight(token.sp(24))
        summary_head.addWidget(self.lbl_scan_chip, 0, Qt.AlignVCenter)
        summary_head.addStretch(1)
        summary.body.addLayout(summary_head)
        self.summary_hint = QLabel("选择类别与年龄阈值后点击「扫描可清理文件」。")
        self.summary_hint.setTextFormat(Qt.PlainText)
        self.summary_hint.setObjectName("Hint")
        self.summary_hint.setWordWrap(True)
        summary.body.addWidget(self.summary_hint)
        stats_row = QHBoxLayout()
        stats_row.setSpacing(token.sp(12))
        self.stat_space = StatBlock("可清理空间", "—", "", tile=True)
        self.stat_files = StatBlock("可清理文件", "—", "个", tile=True)
        self.stat_selected = StatBlock("已勾选", "0", "个", tile=True)
        self.stat_selected_bytes = StatBlock("预计释放", "—", "", tile=True)
        for stat in (
            self.stat_space,
            self.stat_files,
            self.stat_selected,
            self.stat_selected_bytes,
        ):
            stats_row.addWidget(stat, 1)
        summary.body.addLayout(stats_row)
        self.lbl_reclaim = QLabel("可回收预估：尚未扫描")
        self.lbl_reclaim.setTextFormat(Qt.PlainText)
        self.lbl_reclaim.setObjectName("Hint")
        self.lbl_reclaim.setWordWrap(True)
        summary.body.addWidget(self.lbl_reclaim)
        self.lbl_warnings = QLabel("")
        self.lbl_warnings.setObjectName("WarnBanner")
        self.lbl_warnings.setTextFormat(Qt.PlainText)
        self.lbl_warnings.setWordWrap(True)
        self.lbl_warnings.setVisible(False)
        summary.body.addWidget(self.lbl_warnings)
        body.addWidget(summary)

        # ---- 白名单类别与年龄阈值 ----
        options = GlassCard(spacing=12, padding=18, hover=False)
        options_head = QHBoxLayout()
        options_head.setSpacing(token.sp(10))
        options_title = QLabel("清理范围")
        options_title.setObjectName("CardTitle")
        options_head.addWidget(options_title)
        self.lbl_category_count = QLabel(i18n.tr("{n} 类白名单", n=len(CATEGORIES)))
        self.lbl_category_count.setTextFormat(Qt.PlainText)
        self.lbl_category_count.setObjectName("ChipDim")
        self.lbl_category_count.setAlignment(Qt.AlignCenter)
        self.lbl_category_count.setFixedHeight(token.sp(24))
        options_head.addWidget(self.lbl_category_count, 0, Qt.AlignVCenter)
        options_head.addStretch(1)
        options.body.addLayout(options_head)
        options_desc = QLabel(
            "只扫描下列白名单目录，不碰文档 / 桌面 / 下载目录；白名单根目录、用户目录本身"
            "与程序数据目录永不纳入待清理列表。"
        )
        options_desc.setObjectName("Hint")
        options_desc.setWordWrap(True)
        options.body.addWidget(options_desc)

        grid = QGridLayout()
        grid.setHorizontalSpacing(token.sp(24))
        grid.setVerticalSpacing(token.sp(8))
        self.category_checks: Dict[str, QCheckBox] = {}
        for index, spec in enumerate(CATEGORIES):
            text = f"{spec.name}（需管理员）" if spec.needs_admin else spec.name
            check = QCheckBox(text)
            check.setChecked(True)
            check.setToolTip(escape_qt_text(spec.description))
            self.category_checks[spec.key] = check
            grid.addWidget(check, index // 3, index % 3)
        options.body.addLayout(grid)

        controls = QHBoxLayout()
        controls.setSpacing(token.sp(10))
        age_label = QLabel("年龄阈值")
        age_label.setObjectName("FieldLabel")
        controls.addWidget(age_label)
        self.cmb_age = QComboBox()
        for days in AGE_CHOICES:
            self.cmb_age.addItem(AGE_LABELS[days], days)
        self.cmb_age.setCurrentIndex(list(AGE_CHOICES).index(DEFAULT_AGE_DAYS))
        self.cmb_age.setToolTip("只列出最后修改时间早于该天数的文件；选「全部」不按年龄过滤")
        controls.addWidget(self.cmb_age)
        self.btn_scan = QPushButton("扫描可清理文件")
        self.btn_scan.setObjectName("Primary")
        self.btn_scan.setCursor(Qt.PointingHandCursor)
        self.btn_scan.clicked.connect(self.refresh_async)
        controls.addWidget(self.btn_scan)
        self._scan_bridge = _DiskScanBridge(self)
        self._scan_bridge.done.connect(self._on_scan_done)
        self._scan_bridge.failed.connect(self._on_scan_failed)
        self._scan_running = False
        controls.addStretch(1)
        self.lbl_scan_note = QLabel("扫描为只读；勾选并确认后才会处理文件")
        self.lbl_scan_note.setTextFormat(Qt.PlainText)
        self.lbl_scan_note.setObjectName("Hint")
        controls.addWidget(self.lbl_scan_note)
        options.body.addLayout(controls)

        # AP85：可选计划提醒（只通知，不自动删除；默认关闭）
        reminder_row = QHBoxLayout()
        reminder_row.setSpacing(token.sp(10))
        self.chk_remind = QCheckBox("计划提醒：定期提醒我检查磁盘清理")
        self.chk_remind.setToolTip(
            "只发送应用内通知提醒你检查磁盘清理，不会自动删除任何文件，也不会自动执行清理。"
        )
        reminder_row.addWidget(self.chk_remind)
        remind_label = QLabel("提醒间隔")
        remind_label.setObjectName("FieldLabel")
        reminder_row.addWidget(remind_label)
        self.cmb_remind_days = QComboBox()
        for days in REMINDER_DAY_CHOICES:
            self.cmb_remind_days.addItem(i18n.tr("{days} 天", days=days), days)
        reminder_row.addWidget(self.cmb_remind_days)
        self.lbl_reminder_status = QLabel("计划提醒未开启；不会自动删除任何文件")
        self.lbl_reminder_status.setTextFormat(Qt.PlainText)
        self.lbl_reminder_status.setObjectName("Hint")
        self.lbl_reminder_status.setWordWrap(True)
        reminder_row.addWidget(self.lbl_reminder_status, 1)
        options.body.addLayout(reminder_row)
        self._load_reminder_controls()
        self.chk_remind.toggled.connect(self._on_reminder_changed)
        self.cmb_remind_days.currentIndexChanged.connect(self._on_reminder_changed)
        body.addWidget(options)

        # ---- 扫描结果列表 ----
        list_card = GlassCard(spacing=12, padding=18, hover=False)
        list_head = QHBoxLayout()
        list_head.setSpacing(token.sp(10))
        list_head.addWidget(self._card_title("扫描结果"))
        self.lbl_list_summary = QLabel("尚未扫描")
        self.lbl_list_summary.setTextFormat(Qt.PlainText)
        self.lbl_list_summary.setObjectName("ChipDim")
        self.lbl_list_summary.setAlignment(Qt.AlignCenter)
        self.lbl_list_summary.setFixedHeight(token.sp(24))
        list_head.addWidget(self.lbl_list_summary, 0, Qt.AlignVCenter)
        list_head.addStretch(1)
        self.btn_select_all = QPushButton("全选")
        self.btn_select_all.setObjectName("RowPill")
        self.btn_select_all.setCursor(Qt.PointingHandCursor)
        self.btn_select_all.setFixedHeight(token.sp(26))
        self.btn_select_all.clicked.connect(lambda: self._set_all_checked(True))
        list_head.addWidget(self.btn_select_all)
        self.btn_select_none = QPushButton("取消全选")
        self.btn_select_none.setObjectName("RowPill")
        self.btn_select_none.setCursor(Qt.PointingHandCursor)
        self.btn_select_none.setFixedHeight(token.sp(26))
        self.btn_select_none.clicked.connect(lambda: self._set_all_checked(False))
        list_head.addWidget(self.btn_select_none)
        list_card.body.addLayout(list_head)

        self.view_stack = QStackedWidget()
        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["文件（勾选）", "类别", "大小", "修改时间", "位置"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.tree.setMinimumHeight(token.sp(300))
        self.tree.setAlternatingRowColors(False)
        header_view = self.tree.header()
        header_view.setFixedHeight(token.sp(36))
        header_view.setSectionResizeMode(0, QHeaderView.Fixed)
        header_view.setSectionResizeMode(1, QHeaderView.Fixed)
        header_view.setSectionResizeMode(2, QHeaderView.Fixed)
        header_view.setSectionResizeMode(3, QHeaderView.Fixed)
        header_view.setSectionResizeMode(4, QHeaderView.Stretch)
        self.tree.setColumnWidth(0, token.sp(280))
        self.tree.setColumnWidth(1, token.sp(150))
        self.tree.setColumnWidth(2, token.sp(100))
        self.tree.setColumnWidth(3, token.sp(150))
        self.tree.itemChanged.connect(self._on_item_changed)
        self.view_stack.addWidget(self.tree)

        self.empty = EmptyState(
            "trash",
            "没有符合条件的文件",
            "可以降低年龄阈值或勾选更多白名单类别后重新扫描；扫描只列出超过阈值的普通文件。",
        )
        self.view_stack.addWidget(self.empty)
        list_card.body.addWidget(self.view_stack, 1)

        clean_row = QHBoxLayout()
        clean_row.setSpacing(token.sp(10))
        self.lbl_clean_hint = QLabel("默认移入回收站，可还原；回收站不可用时跳过并报告失败原因。")
        self.lbl_clean_hint.setObjectName("Hint")
        self.lbl_clean_hint.setWordWrap(True)
        clean_row.addWidget(self.lbl_clean_hint, 1)
        self.btn_clean = QPushButton("清理选中项")
        self.btn_clean.setObjectName("Danger")
        self.btn_clean.setCursor(Qt.PointingHandCursor)
        self.btn_clean.setFixedHeight(token.sp(32))
        self.btn_clean.setEnabled(False)
        self.btn_clean.setToolTip("先勾选要清理的文件；确认后优先移入回收站")
        self.btn_clean.clicked.connect(self._clean_selected)
        clean_row.addWidget(self.btn_clean)
        list_card.body.addLayout(clean_row)
        self.lbl_result = QLabel("")
        self.lbl_result.setObjectName("Hint")
        self.lbl_result.setTextFormat(Qt.PlainText)
        self.lbl_result.setWordWrap(True)
        self.lbl_result.setVisible(False)
        list_card.body.addWidget(self.lbl_result)
        self.lbl_last_clean = QLabel("上次清理：尚无记录")
        self.lbl_last_clean.setObjectName("Hint")
        self.lbl_last_clean.setTextFormat(Qt.PlainText)
        self.lbl_last_clean.setWordWrap(True)
        list_card.body.addWidget(self.lbl_last_clean)
        body.addWidget(list_card)

        # ---- 只读分析：大文件 / 重复文件 ----
        analysis_row = QHBoxLayout()
        analysis_row.setSpacing(token.sp(16))
        analysis_row.addWidget(self._build_large_card(), 1)
        analysis_row.addWidget(self._build_duplicate_card(), 1)
        body.addLayout(analysis_row)
        body.addStretch(1)

        self._refresh_last_clean()
        self._refresh_reminder_status()
        self._update_selection_stats()

    @staticmethod
    def _card_title(text: str) -> QLabel:
        title = QLabel(text)
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        return title

    # ------------------------------------------------------------------
    # 只读分析卡片
    # ------------------------------------------------------------------
    def _build_large_card(self) -> GlassCard:
        token = tk.current()
        card = GlassCard(spacing=12, padding=18, hover=False)
        head = QHBoxLayout()
        head.setSpacing(token.sp(10))
        head.addWidget(self._card_title("大文件（只读分析）"))
        head.addStretch(1)
        self.btn_large = QPushButton("分析大文件")
        self.btn_large.setObjectName("RowPill")
        self.btn_large.setCursor(Qt.PointingHandCursor)
        self.btn_large.setFixedHeight(token.sp(26))
        self.btn_large.clicked.connect(self._analyze_large)
        head.addWidget(self.btn_large)
        card.body.addLayout(head)
        desc = QLabel(
            "统计下载 / 文档 / 桌面 / 图片 / 视频 / 音乐目录中 ≥100 MB 的文件；仅展示，不提供删除。"
        )
        desc.setObjectName("Hint")
        desc.setWordWrap(True)
        card.body.addWidget(desc)
        self.lbl_large_summary = QLabel("尚未分析")
        self.lbl_large_summary.setObjectName("Hint")
        self.lbl_large_summary.setTextFormat(Qt.PlainText)
        self.lbl_large_summary.setWordWrap(True)
        card.body.addWidget(self.lbl_large_summary)
        self.large_stack = QStackedWidget()
        self.large_empty = EmptyState(
            "search", "尚未分析大文件", "点击右上角「分析大文件」进行只读统计。"
        )
        self.large_stack.addWidget(self.large_empty)
        self.large_tree = QTreeWidget()
        self.large_tree.setColumnCount(3)
        self.large_tree.setHeaderLabels(["文件", "大小", "位置"])
        self.large_tree.setRootIsDecorated(False)
        self.large_tree.setSelectionMode(QTreeWidget.NoSelection)
        self.large_tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.large_tree.setMinimumHeight(token.sp(190))
        lh = self.large_tree.header()
        lh.setFixedHeight(token.sp(34))
        lh.setSectionResizeMode(0, QHeaderView.Fixed)
        lh.setSectionResizeMode(1, QHeaderView.Fixed)
        lh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.large_tree.setColumnWidth(0, token.sp(170))
        self.large_tree.setColumnWidth(1, token.sp(96))
        self.large_stack.addWidget(self.large_tree)
        card.body.addWidget(self.large_stack, 1)
        return card

    def _build_duplicate_card(self) -> GlassCard:
        token = tk.current()
        card = GlassCard(spacing=12, padding=18, hover=False)
        head = QHBoxLayout()
        head.setSpacing(token.sp(10))
        head.addWidget(self._card_title("重复文件（只读分析）"))
        head.addStretch(1)
        self.btn_dup = QPushButton("分析重复文件")
        self.btn_dup.setObjectName("RowPill")
        self.btn_dup.setCursor(Qt.PointingHandCursor)
        self.btn_dup.setFixedHeight(token.sp(26))
        self.btn_dup.clicked.connect(self._analyze_duplicates)
        head.addWidget(self.btn_dup)
        card.body.addLayout(head)
        desc = QLabel("按大小 + 内容哈希比对 ≥1 MB 的文件；仅展示重复组与可省空间，不提供删除。")
        desc.setObjectName("Hint")
        desc.setWordWrap(True)
        card.body.addWidget(desc)
        self.lbl_dup_summary = QLabel("尚未分析")
        self.lbl_dup_summary.setObjectName("Hint")
        self.lbl_dup_summary.setTextFormat(Qt.PlainText)
        self.lbl_dup_summary.setWordWrap(True)
        card.body.addWidget(self.lbl_dup_summary)
        self.dup_stack = QStackedWidget()
        self.dup_empty = EmptyState(
            "search", "尚未分析重复文件", "点击右上角「分析重复文件」进行只读统计。"
        )
        self.dup_stack.addWidget(self.dup_empty)
        self.dup_tree = QTreeWidget()
        self.dup_tree.setColumnCount(4)
        self.dup_tree.setHeaderLabels(["首个文件", "份数", "大小", "可省空间"])
        self.dup_tree.setRootIsDecorated(False)
        self.dup_tree.setSelectionMode(QTreeWidget.NoSelection)
        self.dup_tree.setEditTriggers(QTreeWidget.NoEditTriggers)
        self.dup_tree.setMinimumHeight(token.sp(190))
        dh = self.dup_tree.header()
        dh.setFixedHeight(token.sp(34))
        dh.setSectionResizeMode(0, QHeaderView.Stretch)
        dh.setSectionResizeMode(1, QHeaderView.Fixed)
        dh.setSectionResizeMode(2, QHeaderView.Fixed)
        dh.setSectionResizeMode(3, QHeaderView.Fixed)
        self.dup_tree.setColumnWidth(1, token.sp(60))
        self.dup_tree.setColumnWidth(2, token.sp(96))
        self.dup_tree.setColumnWidth(3, token.sp(104))
        self.dup_stack.addWidget(self.dup_tree)
        card.body.addWidget(self.dup_stack, 1)
        return card

    # ------------------------------------------------------------------
    # 扫描与渲染
    # ------------------------------------------------------------------
    def selected_age_days(self) -> int:
        data = self.cmb_age.currentData()
        try:
            return int(data)
        except (TypeError, ValueError):
            return DEFAULT_AGE_DAYS

    def selected_categories(self) -> List[str]:
        return [key for key, box in self.category_checks.items() if box.isChecked()]

    def refresh_async(self) -> None:
        """后台线程扫描，避免大目录阻塞界面导致换页 / 点击卡顿。"""
        if self._scan_running:
            return
        self._scan_running = True
        self._scan_error_message = None
        self.btn_scan.setEnabled(False)
        self.btn_refresh.setEnabled(False)
        self.lbl_scan_note.setText(i18n.tr("正在扫描白名单目录…"))
        age_days = self.selected_age_days()
        categories = self.selected_categories()
        scanner = self.scanner
        bridge = self._scan_bridge

        def work() -> None:
            try:
                result = scanner.scan(age_days=age_days, categories=categories)
            except Exception as exc:  # noqa: BLE001 - 后台线程必须回报错误
                emit_if_alive(bridge, "failed", str(exc))
                return
            emit_if_alive(bridge, "done", result)

        threading.Thread(target=work, name="res-disk-scan", daemon=True).start()

    def _on_scan_done(self, scan: DiskScan) -> None:
        self._scan_running = False
        self._scan_done = True
        self._scan_error_message = None
        self.btn_scan.setEnabled(True)
        self.btn_refresh.setEnabled(True)
        self.lbl_scan_note.setText(i18n.tr("扫描为只读；勾选并确认后才会处理文件"))
        self._scan = scan
        self._checked_paths = set()
        self._render()
        if scan.items:
            self.statusMessage.emit(
                i18n.tr(
                    "磁盘扫描完成：发现 {n} 项可清理文件，合计 {size}",
                    n=scan.total_count,
                    size=fmt_bytes(scan.total_bytes),
                )
            )
        else:
            self.statusMessage.emit(i18n.tr("磁盘扫描完成：当前范围内没有可清理文件"))

    def _on_scan_failed(self, message: str) -> None:
        self._scan_running = False
        self._scan_error_message = message
        self.btn_scan.setEnabled(True)
        self.btn_refresh.setEnabled(True)
        self.lbl_scan_note.setText(
            with_next_step(i18n.tr("扫描失败；可稍后重试"), "disk_scan_failed")
        )
        self.statusMessage.emit(
            with_next_step(i18n.tr("磁盘扫描失败：{message}", message=message), "disk_scan_failed")
        )

    def refresh(self) -> None:
        app = QApplication.instance()
        if app is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._scan = self.scanner.scan(
                age_days=self.selected_age_days(),
                categories=self.selected_categories(),
            )
        finally:
            if app is not None:
                QApplication.restoreOverrideCursor()
        self._scan_done = True
        self._scan_error_message = None
        self.lbl_scan_note.setText(i18n.tr("扫描为只读；勾选并确认后才会处理文件"))
        self._checked_paths = set()
        self._render()

    def selected_items(self) -> List[DiskItem]:
        return [
            self._items_by_path[path] for path in self._items_by_path if path in self._checked_paths
        ]

    def _render(self) -> None:
        scan = self._scan
        token = tk.current()
        self.stat_space.set_value(
            fmt_bytes(scan.total_bytes), "", "accent" if scan.total_bytes else "text"
        )
        self.stat_files.set_value(str(scan.total_count), i18n.tr("个"))
        age_text = (
            i18n.tr("不限制修改时间")
            if scan.age_days == 0
            else i18n.tr("最后修改时间早于 {days} 天", days=scan.age_days)
        )
        self.summary_hint.setText(
            i18n.tr(
                "共扫描 {scanned} 个文件；列出白名单目录中{age}的普通文件，"
                "按大小从高到低最多显示前 1200 项；需手动勾选后确认才会清理。",
                scanned=scan.scanned_files,
                age=age_text,
            )
        )
        if scan.warnings:
            self.lbl_warnings.setText(
                i18n.tr("注意：{items}", items=_localized_warnings(scan.warnings, 4))
            )
            self.lbl_warnings.setVisible(True)
        else:
            self.lbl_warnings.clear()
            self.lbl_warnings.setVisible(False)
        self.lbl_scan_chip.setText(
            i18n.tr("共 {n} 项", n=scan.total_count)
            if scan.total_count
            else i18n.tr("没有可清理文件")
        )
        self.lbl_list_summary.setText(
            i18n.tr(
                "共 {n} 项 · 合计 {size}",
                n=scan.total_count,
                size=fmt_bytes(scan.total_bytes),
            )
            if scan.total_count
            else i18n.tr("本次扫描没有符合条件的文件")
        )

        self._items_by_path = {item.path: item for item in scan.items}
        self._rendering = True
        try:
            self.tree.clear()
            for item in scan.items:
                row = QTreeWidgetItem(
                    [
                        "",
                        i18n.translate_text(item.category_label),
                        fmt_bytes(item.size),
                        fmt_time(item.mtime, "%Y-%m-%d %H:%M"),
                        item.path,
                    ]
                )
                row.setText(0, self._display_name(item.path))
                row.setData(0, Qt.UserRole, item.path)
                row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
                row.setCheckState(
                    0,
                    Qt.Checked if item.path in self._checked_paths else Qt.Unchecked,
                )
                row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
                row.setSizeHint(0, QSize(0, token.sp(42)))
                row.setToolTip(0, escape_qt_text(item.path))
                row.setToolTip(4, escape_qt_text(item.path))
                self.tree.addTopLevelItem(row)
        finally:
            self._rendering = False
        self.view_stack.setCurrentIndex(0 if scan.items else 1)
        has_items = bool(scan.items)
        self.btn_select_all.setEnabled(has_items)
        self.btn_select_none.setEnabled(has_items)
        self._update_selection_stats()

    @staticmethod
    def _display_name(path: str) -> str:
        path_obj = Path(path)
        parent = path_obj.parent.name
        # 哈希分片目录（如 ab / e3）对用户没有辨识度，短目录名不拼进显示名
        return f"{path_obj.name}　·　{parent}" if len(parent) > 3 else path_obj.name

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._rendering or column != 0:
            return
        path = item.data(0, Qt.UserRole)
        if not path:
            return
        if item.checkState(0) == Qt.Checked:
            self._checked_paths.add(str(path))
        else:
            self._checked_paths.discard(str(path))
        self._update_selection_stats()

    def _set_all_checked(self, checked: bool) -> None:
        if not self._scan.items:
            return
        self._rendering = True
        try:
            state = Qt.Checked if checked else Qt.Unchecked
            for index in range(self.tree.topLevelItemCount()):
                row = self.tree.topLevelItem(index)
                if row is not None:
                    row.setCheckState(0, state)
            self._checked_paths = {item.path for item in self._scan.items} if checked else set()
        finally:
            self._rendering = False
        self._update_selection_stats()

    def _update_selection_stats(self) -> None:
        selected = self.selected_items()
        total_bytes = sum(item.size for item in selected)
        self.stat_selected.set_value(
            str(len(selected)), i18n.tr("个"), "accent" if selected else "text"
        )
        self.stat_selected_bytes.set_value(fmt_bytes(total_bytes) if selected else "—", "")
        self.btn_clean.setEnabled(bool(selected))
        self.btn_clean.setText(
            i18n.tr("清理选中项（{n}）", n=len(selected)) if selected else i18n.tr("清理选中项")
        )
        self._refresh_reclaim()

    # ------------------------------------------------------------------
    # AP85：可回收预估、上次清理与计划提醒
    # ------------------------------------------------------------------
    def _load_reminder_controls(self) -> None:
        enabled = False
        days = DEFAULT_REMINDER_DAYS
        if self.config is not None:
            try:
                enabled = bool(self.config.get("cleanup.disk_reminder_enabled", False))
                raw_days = self.config.get("cleanup.disk_reminder_days", DEFAULT_REMINDER_DAYS)
                days = int(raw_days or DEFAULT_REMINDER_DAYS)
            except (TypeError, ValueError, OverflowError):
                days = DEFAULT_REMINDER_DAYS
        blocked_check = self.chk_remind.blockSignals(True)
        blocked_combo = self.cmb_remind_days.blockSignals(True)
        try:
            self.chk_remind.setChecked(enabled)
            index = self.cmb_remind_days.findData(days)
            if index < 0:
                index = self.cmb_remind_days.findData(DEFAULT_REMINDER_DAYS)
            self.cmb_remind_days.setCurrentIndex(max(0, index))
        finally:
            self.chk_remind.blockSignals(blocked_check)
            self.cmb_remind_days.blockSignals(blocked_combo)

    def _on_reminder_changed(self, *_args: object) -> None:
        enabled = self.chk_remind.isChecked()
        try:
            days = int(self.cmb_remind_days.currentData())
        except (TypeError, ValueError):
            days = DEFAULT_REMINDER_DAYS
        if self.config is not None:
            try:
                self.config.set("cleanup.disk_reminder_enabled", enabled, autosave=False)
                self.config.set("cleanup.disk_reminder_days", days, autosave=True)
            except Exception:  # noqa: BLE001 - 设置写盘失败不影响页面状态
                pass
        self._refresh_reminder_status()

    def _refresh_reminder_status(self) -> None:
        if not self.chk_remind.isChecked():
            self.lbl_reminder_status.setText(
                i18n.tr("计划提醒未开启（只提醒，不自动删除任何文件）")
            )
            return
        try:
            days = int(self.cmb_remind_days.currentData())
        except (TypeError, ValueError):
            days = DEFAULT_REMINDER_DAYS
        last_reminder = 0.0
        if self.config is not None:
            try:
                last_reminder = float(self.config.get("meta.disk_last_reminder_ts", 0.0) or 0.0)
            except (TypeError, ValueError, OverflowError):
                last_reminder = 0.0
        record = self._last_clean_record
        last_clean = record.timestamp if record is not None and record.ok_count > 0 else 0.0
        status = reminder_status(
            True,
            days,
            float(self._now_func()),
            last_reminder_ts=last_reminder,
            last_clean_ts=last_clean,
        )
        if status.due:
            text = i18n.tr("计划提醒已到期：将发送应用内通知（只提醒，不自动删除）")
        else:
            text = i18n.tr(
                "下次提醒：{time}（只提醒，不自动删除）",
                time=fmt_time(status.next_due_ts, "%Y-%m-%d %H:%M"),
            )
        self.lbl_reminder_status.setText(text)

    def _refresh_last_clean(self) -> None:
        record = self._last_clean_record
        if record is None:
            self.lbl_last_clean.setText(i18n.tr("上次清理：尚无记录"))
            return
        stamp = fmt_time(record.timestamp, "%Y-%m-%d %H:%M")
        if record.fail_count:
            text = i18n.tr(
                "上次清理：{time} · 清理 {ok} 项，失败 {failed} 项，释放 {size}（优先移入回收站）",
                time=stamp,
                ok=record.ok_count,
                failed=record.fail_count,
                size=fmt_bytes(record.freed_bytes),
            )
        else:
            text = i18n.tr(
                "上次清理：{time} · 清理 {ok} 项，释放 {size}（优先移入回收站）",
                time=stamp,
                ok=record.ok_count,
                size=fmt_bytes(record.freed_bytes),
            )
        self.lbl_last_clean.setText(text)

    def _refresh_reclaim(self) -> None:
        if not self._scan_done:
            self.lbl_reclaim.setText(i18n.tr("可回收预估：尚未扫描"))
            return
        estimate = estimate_reclaim(self._scan, self.selected_items())
        if estimate.item_count == 0:
            self.lbl_reclaim.setText(i18n.tr("可回收预估：0 B（0 项）"))
            return
        if estimate.selected_count:
            text = i18n.tr(
                "可回收预估：{size}（{n} 项）；已勾选预计释放 {selected}；"
                "默认移入回收站，清空回收站前不会真正腾出磁盘空间",
                size=fmt_bytes(estimate.total_bytes),
                n=estimate.item_count,
                selected=fmt_bytes(estimate.selected_bytes),
            )
        else:
            text = i18n.tr(
                "可回收预估：{size}（{n} 项）；默认移入回收站，清空回收站前不会真正腾出磁盘空间",
                size=fmt_bytes(estimate.total_bytes),
                n=estimate.item_count,
            )
        if estimate.truncated:
            text += i18n.tr("；扫描结果已截断，实际可回收空间可能更大")
        self.lbl_reclaim.setText(text)

    def apply_theme(self) -> None:
        """切换主题 / 字号后重排页面，并重绘随主题变化的图标与固定行高。"""
        token = tk.current()
        layout_of(self).setContentsMargins(token.sp(28), token.sp(18), token.sp(28), token.sp(16))
        layout_of(self).setSpacing(token.sp(16))
        self._body_layout.setContentsMargins(token.sp(2), token.sp(10), token.sp(10), token.sp(14))
        self._body_layout.setSpacing(token.sp(18))
        self.header.apply_theme()
        icon_sz = token.sp(16)
        self.btn_refresh.setIcon(vector.icon("refresh", token.accent, icon_sz))
        self.btn_refresh.setIconSize(QSize(icon_sz, icon_sz))
        for chip in (self.lbl_scan_chip, self.lbl_category_count, self.lbl_list_summary):
            chip.setFixedHeight(token.sp(24))
        for btn in (self.btn_select_all, self.btn_select_none, self.btn_large, self.btn_dup):
            btn.setFixedHeight(token.sp(26))
        self.btn_clean.setFixedHeight(token.sp(32))
        self.tree.header().setFixedHeight(token.sp(36))
        self.large_tree.header().setFixedHeight(token.sp(34))
        self.dup_tree.header().setFixedHeight(token.sp(34))
        self._render()

    def retranslate_dynamic(self) -> None:
        """运行期切换语言后按当前语言重算本页状态、统计、结果与只读分析文案。"""
        if self._scan_error_message is not None:
            self.lbl_scan_note.setText(
                with_next_step(i18n.tr("扫描失败；可稍后重试"), "disk_scan_failed")
            )
        elif self._scan_running:
            self.lbl_scan_note.setText(i18n.tr("正在扫描白名单目录…"))
        else:
            self.lbl_scan_note.setText(i18n.tr("扫描为只读；勾选并确认后才会处理文件"))
        self._refresh_last_clean()
        self._refresh_reminder_status()
        if self._scan_done:
            self._render()
            if self.large_result is not None:
                self._render_large(self.large_result)
            if self.duplicate_result is not None:
                self._render_duplicates(self.duplicate_result)
            self._refresh_clean_result()
        else:
            self._refresh_reclaim()

    def _refresh_clean_result(self) -> None:
        if self._last_clean_summary is None:
            return
        ok_count, freed_bytes, fail_count, message = self._last_clean_summary
        if fail_count == 0:
            text = i18n.tr(
                "已清理 {n} 项，释放 {size}（优先移入回收站）",
                n=ok_count,
                size=fmt_bytes(freed_bytes),
            )
        else:
            text = with_next_step(
                i18n.tr(
                    "已处理 {n} 项，释放 {size}；{failed} 项失败：{message}",
                    n=ok_count,
                    size=fmt_bytes(freed_bytes),
                    failed=fail_count,
                    message=message,
                ),
                "disk_clean_failed",
            )
        self.lbl_result.setText(text)
        self.lbl_result.setVisible(True)

    def _ask_confirmation(self, selected: Sequence[DiskItem]) -> Optional[bool]:
        """弹出确认框；返回 None 表示取消，返回 bool 表示是否允许永久删除回退。"""
        categories: List[str] = []
        for item in selected:
            if item.category_label not in categories:
                categories.append(item.category_label)
        dialog = DiskCleanConfirmDialog(
            count=len(selected),
            total_bytes=sum(item.size for item in selected),
            categories=categories,
            age_days=self.selected_age_days(),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return None
        return dialog.allow_permanent

    def _clean_selected(self) -> None:
        selected = self.selected_items()
        if not selected:
            self.statusMessage.emit(i18n.tr("请先勾选要清理的文件"))
            return
        allow_fallback = self._ask_confirmation(selected)
        if allow_fallback is None:
            return
        app = QApplication.instance()
        if app is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            summary = self.scanner.clean_items(
                selected,
                mode="recycle",
                allow_permanent_fallback=allow_fallback,
            )
        finally:
            if app is not None:
                QApplication.restoreOverrideCursor()
        message = summary.failures[0].message if summary.fail_count else ""
        self._last_clean_summary = (
            summary.ok_count,
            summary.freed_bytes,
            summary.fail_count,
            message,
        )
        self._last_clean_record = DiskLastClean(
            timestamp=float(self._now_func()),
            freed_bytes=int(summary.freed_bytes),
            ok_count=int(summary.ok_count),
            fail_count=int(summary.fail_count),
        )
        if self._state_path is not None:
            save_last_clean(self._last_clean_record, self._state_path)
        self._refresh_last_clean()
        self._refresh_reminder_status()
        self._refresh_clean_result()
        text = self.lbl_result.text()
        self.statusMessage.emit(text)
        self.refresh()

    # ------------------------------------------------------------------
    # 只读分析动作
    # ------------------------------------------------------------------
    def _analyze_large(self) -> None:
        app = QApplication.instance()
        if app is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = self.scanner.analyze_large_files()
        finally:
            if app is not None:
                QApplication.restoreOverrideCursor()
        self.large_result = result
        self._render_large(result)

    def _render_large(self, result: LargeFileScan) -> None:
        self.large_tree.clear()
        for big in result.files:
            row = QTreeWidgetItem([self._display_name(big.path), fmt_bytes(big.size), big.path])
            row.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            row.setToolTip(0, escape_qt_text(big.path))
            row.setToolTip(2, escape_qt_text(big.path))
            self.large_tree.addTopLevelItem(row)
        self.large_stack.setCurrentIndex(1 if result.files else 0)
        if result.files:
            text = i18n.tr(
                "共发现 {n} 个大文件（≥{min} MB），合计 {size}，展示前 {shown} 个；已扫描 {scanned} 个文件（只读）",
                n=result.total_large,
                min=result.min_mb,
                size=fmt_bytes(result.total_bytes),
                shown=len(result.files),
                scanned=result.total_scanned,
            )
            if result.warnings:
                text += i18n.tr("；注意：{items}", items=_localized_warnings(result.warnings, 2))
        else:
            text = i18n.tr(
                "未发现 ≥{min} MB 的文件（已扫描 {scanned} 个文件，只读）",
                min=result.min_mb,
                scanned=result.total_scanned,
            )
        self.large_empty.set_text(
            i18n.tr("没有发现大文件"),
            i18n.tr("≥{min} MB 的文件会显示在这里。", min=result.min_mb),
        )
        self.lbl_large_summary.setText(text)

    def _analyze_duplicates(self) -> None:
        app = QApplication.instance()
        if app is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = self.scanner.analyze_duplicates()
        finally:
            if app is not None:
                QApplication.restoreOverrideCursor()
        self.duplicate_result = result
        self._render_duplicates(result)

    def _render_duplicates(self, result: DuplicateScan) -> None:
        self.dup_tree.clear()
        for group in result.groups:
            first = group.files[0] if group.files else "—"
            row = QTreeWidgetItem(
                [
                    self._display_name(first),
                    i18n.tr("{n} 份", n=len(group.files)),
                    fmt_bytes(group.size),
                    fmt_bytes(group.wasted_bytes),
                ]
            )
            row.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            row.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
            all_paths = "\n".join(group.files)
            row.setToolTip(0, escape_qt_text(all_paths))
            row.setToolTip(
                3,
                escape_qt_text(
                    i18n.tr(
                        "理论可省 {size}（只读，不会删除）",
                        size=fmt_bytes(group.wasted_bytes),
                    )
                ),
            )
            self.dup_tree.addTopLevelItem(row)
        self.dup_stack.setCurrentIndex(1 if result.groups else 0)
        if result.groups:
            involved = sum(len(group.files) for group in result.groups)
            text = i18n.tr(
                "发现 {n} 组重复文件（涉及 {files} 个文件），理论可省 {size}；展示前 {shown} 组（只读，不提供删除）",
                n=result.total_groups,
                files=involved,
                size=fmt_bytes(result.total_wasted_bytes),
                shown=len(result.groups),
            )
            if result.warnings:
                text += i18n.tr("；注意：{items}", items=_localized_warnings(result.warnings, 2))
        else:
            text = i18n.tr(
                "未发现 ≥{min} MB 的重复文件（已扫描 {scanned} 个文件，只读）",
                min=result.min_mb,
                scanned=result.total_scanned,
            )
        self.dup_empty.set_text(
            i18n.tr("没有发现重复文件"),
            i18n.tr("≥{min} MB 且内容相同的文件组会显示在这里。", min=result.min_mb),
        )
        self.lbl_dup_summary.setText(text)
