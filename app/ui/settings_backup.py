"""
settings_backup.py - 设置页「配置备份」与「诊断包」卡

v0.31.0 从 settings.py 拆出的第七块。两块都是"把一个 zip 交出去/收进来"，
放在一起看比散在 700 行的页面里更好维护：导出备份、恢复备份、导出诊断包。

mixin 不持有页面状态，只声明从 SettingsPage 需要的属性与装配方法；
按钮属性名与备份恢复后的重启信号契约不变。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QWidget,
)

from ..core import i18n
from ..core.backup import BackupError, create_backup, load_backup, restore_backup_snapshot
from ..core.config import Config
from ..core.constants import APP_VERSION, CONFIG_VERSION
from . import tokens as tk
from .components import Card, SettingRow, make_flow_host
from .error_guidance import with_next_step
from .safe_text import escape_qt_text

if TYPE_CHECKING:
    # 同 settings_rules：类型检查时按 QWidget 子类处理，运行时仍是普通 mixin
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


class SettingsBackupMixin(_PageBase):
    """设置 → 运行 → 配置备份 / 诊断包。"""

    # ---- 以下属性与信号由 SettingsPage 提供，mixin 只声明契约 ----
    config: Config
    backupRestored: Signal
    btn_backup: QPushButton
    btn_restore: QPushButton
    btn_diag: QPushButton
    btn_snapshot: QPushButton

    def _card(self, title: str, desc: str = "", stretch: int = 0) -> Card:
        raise NotImplementedError

    def _build_backup(self) -> None:
        card = self._card("配置备份", "把设置与规则打包；换机、重装或改坏配置后恢复")
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tk.current().sp(10))
        self.btn_backup = QPushButton("导出备份")
        self.btn_backup.setObjectName("Soft")
        self.btn_backup.setCursor(Qt.PointingHandCursor)
        self.btn_backup.setToolTip("打包 config.json 与 rules.json 到一个 zip")
        self.btn_backup.clicked.connect(self._export_backup)
        self.btn_restore = QPushButton("从备份恢复")
        self.btn_restore.setObjectName("Ghost")
        self.btn_restore.setCursor(Qt.PointingHandCursor)
        self.btn_restore.setToolTip("校验备份后覆盖当前配置与规则，并自动重启")
        self.btn_restore.clicked.connect(self._restore_backup)
        layout.addWidget(self.btn_backup)
        layout.addWidget(self.btn_restore)
        layout.addStretch(1)
        card.body.addWidget(
            SettingRow(
                "备份与恢复",
                "只含设置与受管应用规则，不含清理历史；恢复前会把当前文件留成 .bak",
                row,
            )
        )

    def _build_diagnostics(self) -> None:
        card = self._card(
            "诊断包",
            "出问题时把环境、脱敏配置、扫描结果与日志尾部打成一个 zip",
        )
        self.btn_diag = QPushButton("导出诊断包…")
        self.btn_diag.setObjectName("Soft")
        self.btn_diag.setCursor(Qt.PointingHandCursor)
        self.btn_diag.setToolTip(
            "包含 summary.txt、脱敏后的 config.json、rules.json、scan.csv、"
            "history.csv 与日志尾部；不含任何密钥"
        )
        self.btn_diag.clicked.connect(self._export_diagnostic)
        self.btn_snapshot = QPushButton("导出问题现场快照…")
        self.btn_snapshot.setObjectName("Soft")
        self.btn_snapshot.setCursor(Qt.PointingHandCursor)
        self.btn_snapshot.setToolTip(
            "包含一次性扫描与近期趋势、最近清理 / 回读、规则命中、自身占用、"
            "关键日志尾部与备注；可保存为 ZIP 或 JSON，路径、用户名与命令行参数值均已脱敏"
        )
        self.btn_snapshot.clicked.connect(self._export_snapshot)
        row = make_flow_host(
            [self.btn_diag, self.btn_snapshot],
            h_spacing=tk.current().sp(10),
            v_spacing=tk.current().sp(8),
        )
        card.body.addWidget(
            SettingRow(
                "一键收集",
                "路径里的家目录与用户名会替换成 <HOME> / <USER>，可直接发给维护者",
                row,
            )
        )

    def _export_snapshot(self) -> None:
        from ..core.scene_snapshot import (
            SnapshotError,
            build_snapshot,
            default_name,
            snapshot_members,
        )

        note, ok = QInputDialog.getMultiLineText(
            self,
            i18n.tr("填写问题备注"),
            i18n.tr("可选：简单描述你遇到的异常（例如卡顿、内存异常、清理失败）"),
            "",
        )
        if not ok:
            return
        default = str(Path.home() / "Documents" / default_name("zip"))
        path, _filter = QFileDialog.getSaveFileName(
            self,
            i18n.tr("导出问题现场快照"),
            default,
            i18n.tr("问题现场快照 (*.zip *.json)"),
        )
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() not in (".zip", ".json"):
            target = target.with_name(target.name + ".zip")
        self.btn_snapshot.setEnabled(False)
        try:
            saved = build_snapshot(self.config, target, scan=True, note=note)
            members = snapshot_members(saved)
        except SnapshotError as exc:
            QMessageBox.warning(
                self, i18n.tr("导出失败"), escape_qt_text(with_next_step(str(exc), "export_failed"))
            )
            return
        except Exception as exc:  # noqa: BLE001 - 兜底：任何意外都要给用户可读提示
            QMessageBox.warning(
                self,
                i18n.tr("导出失败"),
                escape_qt_text(
                    with_next_step(i18n.tr("未预期的错误：{exc}", exc=exc), "export_failed")
                ),
            )
            return
        finally:
            self.btn_snapshot.setEnabled(True)
        QMessageBox.information(
            self,
            i18n.tr("问题现场快照已生成"),
            escape_qt_text(
                i18n.tr(
                    "已写入：\n{path}\n包含 {n} 个文件：\n{members}\n\n"
                    "路径、用户名、凭据与命令行参数值均已脱敏。",
                    path=str(saved),
                    n=len(members),
                    members=i18n.join_list(members),
                )
            ),
        )

    def _export_diagnostic(self) -> None:
        from ..core.diagnostic import (
            DiagnosticError,
            build_pack,
            pack_members,
            preview_items,
        )
        from .settings_dialogs import DiagnosticPreviewDialog

        dialog = DiagnosticPreviewDialog(preview_items(self.config), self)
        if dialog.exec() != DiagnosticPreviewDialog.Accepted:
            return
        selected = dialog.selected_names()
        if not selected:
            return
        default = str(Path.home() / "Documents" / time.strftime("RamC-diag-%Y%m%d-%H%M.zip"))
        path, _filter = QFileDialog.getSaveFileName(
            self, i18n.tr("导出诊断包"), default, i18n.tr("Zip 诊断包 (*.zip)")
        )
        if not path:
            return
        self.btn_diag.setEnabled(False)
        try:
            saved = build_pack(self.config, Path(path), include=selected)
            members = pack_members(saved)
        except DiagnosticError as exc:
            QMessageBox.warning(
                self, i18n.tr("导出失败"), escape_qt_text(with_next_step(str(exc), "export_failed"))
            )
            return
        finally:
            self.btn_diag.setEnabled(True)
        QMessageBox.information(
            self,
            i18n.tr("诊断包已生成"),
            escape_qt_text(
                i18n.tr("已写入：\n{path}\n包含 {n} 个文件：", path=saved, n=len(members))
                + "\n"
                + i18n.join_list(members)
            ),
        )

    def _export_backup(self) -> None:
        default = str(Path.home() / "Documents" / time.strftime("RamC-backup-%Y%m%d-%H%M.zip"))
        path, _filter = QFileDialog.getSaveFileName(
            self, i18n.tr("导出配置备份"), default, i18n.tr("Zip 备份 (*.zip)")
        )
        if not path:
            return
        try:
            info = create_backup(
                Path(self.config.path),
                Path(self.config.rules_path),
                Path(path),
                APP_VERSION,
                CONFIG_VERSION,
            )
        except BackupError as exc:
            QMessageBox.warning(
                self, i18n.tr("备份失败"), escape_qt_text(with_next_step(str(exc), "backup_failed"))
            )
            return
        except Exception as exc:  # noqa: BLE001 - 兜底：任何意外都要给用户可读提示
            QMessageBox.warning(
                self,
                i18n.tr("备份失败"),
                escape_qt_text(
                    with_next_step(i18n.tr("未预期的错误：{exc}", exc=exc), "backup_failed")
                ),
            )
            return
        QMessageBox.information(
            self,
            i18n.tr("备份完成"),
            escape_qt_text(
                i18n.tr(
                    "已备份 {rules} 条规则（含设置）到：\n{path}", rules=info.rules_count, path=path
                )
            ),
        )

    def _restore_backup(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            i18n.tr("选择配置备份"),
            str(Path.home() / "Documents"),
            i18n.tr("Zip 备份 (*.zip)"),
        )
        if not path:
            return
        try:
            snapshot = load_backup(Path(path))
            info = snapshot.info
        except BackupError as exc:
            QMessageBox.warning(
                self,
                i18n.tr("无法恢复"),
                escape_qt_text(with_next_step(str(exc), "restore_failed")),
            )
            return
        except Exception as exc:  # noqa: BLE001 - 兜底
            QMessageBox.warning(
                self,
                i18n.tr("无法恢复"),
                escape_qt_text(
                    with_next_step(i18n.tr("未预期的错误：{exc}", exc=exc), "restore_failed")
                ),
            )
            return
        answer = QMessageBox.question(
            self,
            i18n.tr("从备份恢复"),
            escape_qt_text(
                i18n.tr(
                    "备份来自 RamC {version}（{created}），含 {rules} 条规则。\n"
                    "恢复会覆盖当前设置与规则，并把当前文件备份为 .bak，然后自动重启程序。是否继续？",
                    version=info.app_version,
                    created=info.created_text(),
                    rules=info.rules_count,
                )
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            _info, backup_dir = restore_backup_snapshot(
                snapshot, Path(self.config.path), Path(self.config.rules_path)
            )
        except BackupError as exc:
            QMessageBox.warning(
                self,
                i18n.tr("恢复失败"),
                escape_qt_text(with_next_step(str(exc), "restore_failed")),
            )
            return
        except Exception as exc:  # noqa: BLE001 - 兜底
            QMessageBox.warning(
                self,
                i18n.tr("恢复失败"),
                escape_qt_text(
                    with_next_step(i18n.tr("未预期的错误：{exc}", exc=exc), "restore_failed")
                ),
            )
            return
        # 恢复已落盘，旧内存配置不能再写回：立即锁定保存并停掉待触发合并写盘，
        # 再接下去弹模态提示（嵌套事件循环里可能触发 _on_cleanup_finished 等保存）。
        self.config.block_save(True)
        timer = getattr(self, "_save_timer", None)
        if timer is not None and hasattr(timer, "stop"):
            timer.stop()
        QMessageBox.information(
            self,
            i18n.tr("恢复完成"),
            escape_qt_text(
                i18n.tr(
                    "配置与规则已恢复，原文件留在：\n{path}\n程序将重新启动。",
                    path=backup_dir,
                )
            ),
        )
        self.backupRestored.emit()
