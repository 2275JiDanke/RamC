"""app_discovery_dialog.py - “发现本机大内存应用”扫描结果与一键添加对话框。"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core import i18n
from ..core.app_discovery import (
    STATUS_ADDED,
    STATUS_AVAILABLE,
    STATUS_NEEDS_CONFIRM,
    DiscoveredApp,
    DiscoveryScanResult,
    add_selected_discoveries,
    scan_discovery,
)
from ..core.config.app_profile_data import CATEGORY_LABELS, CATEGORY_ORDER
from .async_bridge import emit_if_alive
from .safe_text import escape_qt_text


class _ScanBridge(QObject):
    finished = Signal(object, int)
    failed = Signal(str, int)


class AppDiscoveryDialog(QDialog):
    """后台扫描本机进程与已安装程序，让用户勾选后批量添加规则。"""

    rulesAdded = Signal(int)

    def __init__(
        self,
        config: Any,
        parent: Any = None,
        *,
        scan_fn: Optional[Callable[..., DiscoveryScanResult]] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._scan_fn = scan_fn or scan_discovery
        self._items: List[DiscoveredApp] = []
        self._items_by_key: Dict[str, DiscoveredApp] = {}
        self._checked_keys: set[str] = set()
        self._populating = False
        self._scan_started = False
        self._scan_thread: Optional[threading.Thread] = None
        self._scan_generation = 0
        self._cancel_event = threading.Event()
        self._timeout_timer = QTimer(self)
        self._timeout_timer.setSingleShot(True)
        self._timeout_timer.timeout.connect(self._on_timeout)
        self._bridge = _ScanBridge(self)
        self._bridge.finished.connect(self._on_scan_done)
        self._bridge.failed.connect(self._on_scan_failed)
        self._build_ui()

    def _build_ui(self) -> None:
        self.setObjectName("AppDiscoveryDialog")
        self.setWindowTitle(i18n.tr("发现本机大内存应用"))
        self.resize(880, 580)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title = QLabel(i18n.tr("发现本机大内存应用"))
        title.setObjectName("CardTitle")
        title.setTextFormat(Qt.PlainText)
        layout.addWidget(title)
        desc = QLabel(
            i18n.tr(
                "只读扫描运行中的进程与已安装程序，不联网、不提权；共享宿主类应用只做识别观测，不自动清理。"
            )
        )
        desc.setObjectName("CardDesc")
        desc.setWordWrap(True)
        desc.setTextFormat(Qt.PlainText)
        layout.addWidget(desc)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.cmb_category = QComboBox()
        self.cmb_category.setObjectName("DiscoveryCategory")
        self.cmb_category.addItem(i18n.tr("全部分类"), "all")
        for category in CATEGORY_ORDER:
            label = i18n.tr(CATEGORY_LABELS.get(category, category))
            self.cmb_category.addItem(label, category)
        self.cmb_category.currentIndexChanged.connect(self._populate_table)
        controls.addWidget(self.cmb_category)

        self.btn_select_all = QPushButton(i18n.tr("全选可添加"))
        self.btn_select_all.setObjectName("ConsoleGhost")
        self.btn_select_all.setCursor(Qt.PointingHandCursor)
        self.btn_select_all.clicked.connect(self._select_all_addable)
        controls.addWidget(self.btn_select_all)
        self.btn_clear = QPushButton(i18n.tr("全部取消"))
        self.btn_clear.setObjectName("ConsoleGhost")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self._clear_selection)
        controls.addWidget(self.btn_clear)
        controls.addStretch(1)
        self.btn_rescan = QPushButton(i18n.tr("重新扫描"))
        self.btn_rescan.setObjectName("ConsoleSecondary")
        self.btn_rescan.setCursor(Qt.PointingHandCursor)
        self.btn_rescan.clicked.connect(lambda: self.start_scan(force=True))
        controls.addWidget(self.btn_rescan)
        layout.addLayout(controls)

        self.lbl_status = QLabel(i18n.tr("准备扫描…"))
        self.lbl_status.setObjectName("Hint")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.lbl_status)

        self.table = QTableWidget(0, 6)
        self.table.setObjectName("DiscoveryTable")
        self.table.setHorizontalHeaderLabels(
            [
                i18n.tr("选择"),
                i18n.tr("应用名称"),
                i18n.tr("分类"),
                i18n.tr("内存证据"),
                i18n.tr("状态"),
                i18n.tr("策略"),
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.table.setColumnWidth(0, 58)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch(1)
        self.btn_add = QPushButton(i18n.tr("添加所选"))
        self.btn_add.setObjectName("ConsolePrimary")
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.setEnabled(False)
        self.btn_add.clicked.connect(self._add_selected)
        footer.addWidget(self.btn_add)
        self.btn_cancel = QPushButton(i18n.tr("取消"))
        self.btn_cancel.setObjectName("ConsoleGhost")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)
        layout.addLayout(footer)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self._scan_started:
            self._scan_started = True
            QTimer.singleShot(0, self, lambda: self.start_scan(force=False))

    def closeEvent(self, event: Any) -> None:
        self._cancel_event.set()
        self._timeout_timer.stop()
        super().closeEvent(event)

    def start_scan(self, *, force: bool = False) -> None:
        if self._scan_thread is not None and self._scan_thread.is_alive():
            self._cancel_event.set()
        self._cancel_event = threading.Event()
        self._scan_generation += 1
        generation = self._scan_generation
        bridge = self._bridge
        self.btn_rescan.setEnabled(False)
        self.btn_add.setEnabled(False)
        self.lbl_status.setText(i18n.tr("正在扫描本机应用…"))
        cancel_event = self._cancel_event

        def worker() -> None:
            try:
                result = self._scan_fn(
                    self.config,
                    force=force,
                    should_cancel=cancel_event.is_set,
                )
            except Exception as exc:  # noqa: BLE001 - 后台线程必须通过桥回报失败
                emit_if_alive(bridge, "failed", type(exc).__name__, generation)
                return
            # 对话框可能已经关闭销毁；emit_if_alive 静默丢弃，不再抛二次异常。
            emit_if_alive(bridge, "finished", result, generation)

        self._scan_thread = threading.Thread(target=worker, daemon=True)
        self._scan_thread.start()
        self._timeout_timer.start(10000)

    def _on_timeout(self) -> None:
        self._cancel_event.set()
        self.lbl_status.setText(i18n.tr("扫描超时，已取消本次扫描"))
        self.btn_rescan.setEnabled(True)

    def _on_scan_failed(self, error_name: str, generation: Optional[int] = None) -> None:
        if generation is not None and generation != self._scan_generation:
            return
        self._timeout_timer.stop()
        self.btn_rescan.setEnabled(True)
        self.lbl_status.setText(i18n.tr("扫描失败，请稍后重试"))
        self.btn_add.setEnabled(bool(self._checked_keys))

    def _on_scan_done(self, result: Any, generation: Optional[int] = None) -> None:
        if generation is not None and generation != self._scan_generation:
            return
        self._timeout_timer.stop()
        self.btn_rescan.setEnabled(True)
        if not isinstance(result, DiscoveryScanResult):
            self._on_scan_failed("invalid")
            return
        self._items = list(result.items)
        self._items_by_key = {item.key: item for item in self._items}
        self._checked_keys = {item.key for item in self._items if item.default_checked}
        self._populate_table()
        if result.cancelled:
            self.lbl_status.setText(i18n.tr("扫描已取消，显示已发现的结果"))
        elif result.items:
            source_text = i18n.tr("来自缓存") if result.from_cache else i18n.tr("本次扫描")
            self.lbl_status.setText(
                i18n.tr(
                    "找到 {count} 个候选（{source}，进程 {processes} 个，已安装程序 {installed} 个）",
                    count=len(result.items),
                    source=source_text,
                    processes=result.scanned_processes,
                    installed=result.scanned_installed,
                )
            )
        else:
            self.lbl_status.setText(i18n.tr("没有发现可管理的大内存应用"))
        self.btn_add.setEnabled(bool(self._checked_keys))

    def _populate_table(self) -> None:
        if self._populating:
            return
        self._populating = True
        try:
            self.table.setRowCount(0)
            selected_category = str(self.cmb_category.currentData() or "all")
            rows = [
                item
                for item in self._items
                if selected_category == "all" or item.category == selected_category
            ]
            for row, item in enumerate(rows):
                self.table.insertRow(row)
                check_item = QTableWidgetItem("")
                check_item.setData(Qt.UserRole, item.key)
                check_item.setFlags(check_item.flags() | Qt.ItemIsUserCheckable)
                if item.selectable:
                    check_item.setCheckState(
                        Qt.Checked if item.key in self._checked_keys else Qt.Unchecked
                    )
                else:
                    check_item.setFlags(check_item.flags() & ~Qt.ItemIsEnabled)
                    check_item.setCheckState(Qt.Checked)
                self.table.setItem(row, 0, check_item)

                name_item = QTableWidgetItem(item.name)
                tooltip_parts = [item.exe_path or item.install_location]
                if item.publisher:
                    tooltip_parts.append(item.publisher)
                tooltip = "\n".join(part for part in tooltip_parts if part)
                if tooltip:
                    name_item.setToolTip(escape_qt_text(tooltip))
                self.table.setItem(row, 1, name_item)

                category_text = i18n.tr(CATEGORY_LABELS.get(item.category, item.category))
                self.table.setItem(row, 2, QTableWidgetItem(category_text))

                if item.memory_mb > 0:
                    evidence = i18n.tr("{mb} MB", mb=f"{item.memory_mb:.0f}")
                else:
                    evidence = i18n.tr("已安装未运行")
                self.table.setItem(row, 3, QTableWidgetItem(evidence))

                status_text = {
                    STATUS_ADDED: i18n.tr("已添加"),
                    STATUS_AVAILABLE: i18n.tr("可一键添加"),
                    STATUS_NEEDS_CONFIRM: i18n.tr("自定义候选"),
                }.get(item.status, item.status)
                self.table.setItem(row, 4, QTableWidgetItem(status_text))

                if item.status == STATUS_NEEDS_CONFIRM:
                    policy = i18n.tr("需确认后创建，可编辑")
                elif item.auto_trim_allowed:
                    policy = i18n.tr("可启用自动整理")
                else:
                    policy = i18n.tr("仅识别观测")
                self.table.setItem(row, 5, QTableWidgetItem(policy))
                self.table.setRowHeight(row, 34)
        finally:
            self._populating = False
        self.btn_add.setEnabled(bool(self._checked_keys))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        key = str(item.data(Qt.UserRole) or "")
        candidate = self._items_by_key.get(key)
        if candidate is None or not candidate.selectable:
            return
        if item.checkState() == Qt.Checked:
            self._checked_keys.add(key)
        else:
            self._checked_keys.discard(key)
        self.btn_add.setEnabled(bool(self._checked_keys))

    def _select_all_addable(self) -> None:
        for item in self._items:
            if item.status == STATUS_AVAILABLE:
                self._checked_keys.add(item.key)
        self._populate_table()

    def _clear_selection(self) -> None:
        self._checked_keys.clear()
        self._populate_table()

    def _checked_items(self) -> List[DiscoveredApp]:
        selected: List[DiscoveredApp] = []
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            if cell is None or not (cell.flags() & Qt.ItemIsEnabled):
                continue
            if cell.checkState() != Qt.Checked:
                continue
            key = str(cell.data(Qt.UserRole) or "")
            item = self._items_by_key.get(key)
            if item is not None and item.selectable:
                selected.append(item)
        return selected

    def _add_selected(self) -> None:
        selected = self._checked_items()
        if not selected:
            QMessageBox.information(
                self,
                escape_qt_text(i18n.tr("发现本机大内存应用")),
                escape_qt_text(i18n.tr("请先勾选要添加的应用")),
            )
            return
        custom_count = sum(1 for item in selected if item.status == STATUS_NEEDS_CONFIRM)
        if custom_count:
            answer = QMessageBox.question(
                self,
                escape_qt_text(i18n.tr("确认添加自定义规则")),
                escape_qt_text(
                    i18n.tr(
                        "所选中有 {count} 个未收录档案的自定义候选，将创建自定义规则（默认不自动清理）。是否继续？",
                        count=custom_count,
                    )
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        outcome = add_selected_discoveries(self.config, selected)
        if outcome.added <= 0:
            detail = i18n.tr("没有新增规则：可能已被其他规则覆盖或已添加")
            if outcome.conflicts:
                detail += "\n" + "\n".join(outcome.conflicts[:5])
            QMessageBox.warning(
                self,
                escape_qt_text(i18n.tr("没有新增规则")),
                escape_qt_text(detail),
            )
            return
        message = i18n.tr(
            "已添加 {added} 条规则，跳过 {skipped} 条", added=outcome.added, skipped=outcome.skipped
        )
        if outcome.conflicts:
            message += "\n" + i18n.tr("冲突项：") + "；".join(outcome.conflicts[:5])
        QMessageBox.information(
            self,
            escape_qt_text(i18n.tr("发现本机大内存应用")),
            escape_qt_text(message),
        )
        self.rulesAdded.emit(outcome.added)
        self.accept()
