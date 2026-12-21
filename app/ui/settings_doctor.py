"""
settings_doctor.py - 设置页「自检」卡（v0.50.0，阶段 A4）

为什么单独一块：自检结论有十来条，每条都要带「为什么 + 下一步」，
塞进清理策略卡会把那一屏撑爆；单独成卡也方便以后加「复制结论」这类动作。

mixin 不持有页面状态，只声明从 SettingsPage 需要的属性。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from ..core import doctor, i18n
from ..core.config import Config
from . import tokens as tk
from .components import Card, SettingRow

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget as _PageBase
else:
    _PageBase = object


def format_checks(checks: List[doctor.Check]) -> str:
    """把检查结果排成人能读的文本：先摘要，再逐条「为什么 / 下一步」。

    正常项压成一行，避免十几条全展开把卡片撑到两三屏；需要看的项才展开。
    """
    if not checks:
        return i18n.tr("还没有结果。")
    lines = [doctor.summary_text(checks)]
    attention = [check for check in checks if check.level != doctor.LEVEL_OK]
    normal = [check for check in checks if check.level == doctor.LEVEL_OK]
    for check in attention:
        lines.append("")
        lines.append(
            i18n.tr("【{level}】{title}", level=check.level_label, title=check.title)
        )
        lines.append(f"  {check.why}")
        lines.append(i18n.tr("下一步：") + check.next_step)
    if normal:
        lines.append("")
        for check in normal:
            lines.append(f"· {check.title}")
    return "\n".join(lines)


class SettingsDoctorMixin(_PageBase):
    """设置 → 运行 → 自检。"""

    config: Config
    btn_doctor: QPushButton
    lbl_doctor: QLabel

    def _card(self, title: str, desc: str = "", stretch: int = 0) -> Card:
        raise NotImplementedError

    def _build_doctor(self) -> None:
        card = self._card(
            "自检",
            "逐条说明「为什么没清到 / 为什么清了没用」，每条都给出下一步",
        )
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tk.current().sp(10))
        self.btn_doctor = QPushButton("开始自检")
        self.btn_doctor.setObjectName("Soft")
        self.btn_doctor.setCursor(Qt.PointingHandCursor)
        self.btn_doctor.setToolTip("现场扫一次，检查权限、规则、名单、定时与回读有效率")
        self.btn_doctor.clicked.connect(self._run_doctor)
        layout.addWidget(self.btn_doctor)
        layout.addStretch(1)
        card.body.addWidget(SettingRow(
            "运行检查",
            "只读：不改配置、不动进程；结果也会写进诊断包的 doctor.json",
            row,
        ))

        self.lbl_doctor = QLabel("点「开始自检」查看结论。")
        self.lbl_doctor.setTextFormat(Qt.PlainText)
        self.lbl_doctor.setObjectName("Hint")
        self.lbl_doctor.setWordWrap(True)
        self.lbl_doctor.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._last_doctor_inputs: Optional[doctor.Inputs] = None
        self._last_doctor_checks: List[doctor.Check] = []
        card.body.addWidget(self.lbl_doctor)

    def retranslate_doctor(self) -> None:
        """语言切换后按当前语言重排最近一次自检结论；尚未自检时保留静态占位。"""
        if self._last_doctor_inputs is not None:
            self._last_doctor_checks = doctor.diagnose(self._last_doctor_inputs)
            self.lbl_doctor.setText(format_checks(self._last_doctor_checks))
        elif self._last_doctor_checks:
            self.lbl_doctor.setText(format_checks(self._last_doctor_checks))

    def _run_doctor(self) -> None:
        from ..core.scanner import AgentScanner

        self.btn_doctor.setEnabled(False)
        self.lbl_doctor.setText("正在扫描…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            statuses = []
            scan_ok = True
            scan_ms = 0.0
            try:
                scanner = AgentScanner(self.config)
                statuses = scanner.scan(self.config.enabled_rules())
                scan_ms = scanner.last_scan_ms
            except Exception:  # noqa: BLE001 - 扫描失败也要出结论（doctor 会标红）
                scan_ok = False
            inputs = doctor.collect_inputs(
                self.config, statuses, scan_ok=scan_ok, scan_ms=scan_ms
            )
            self._last_doctor_inputs = inputs
            checks = doctor.diagnose(inputs)
            self._last_doctor_checks = checks
            self.lbl_doctor.setText(format_checks(checks))
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_doctor.setEnabled(True)
