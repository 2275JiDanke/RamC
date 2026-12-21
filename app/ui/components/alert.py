"""alert.py - 右下角告警卡（自绘底/描边/投影 + 滑入动画）。"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from ...core import i18n
from .base import icon_button, icon_label, t


class AlertPopup(QFrame):
    """右下角冗余内存提醒。使用无边框圆角窗口 + 滑入动画。"""

    cleanClicked = Signal(str)
    dismissClicked = Signal(str)
    openClicked = Signal(str)
    muteClicked = Signal(str)
    snoozeClicked = Signal(str)

    def __init__(
        self,
        rule_id: str,
        name: str,
        memory_mb: float,
        stack_index: int = 0,
        screen=None,
        dwell_sec: float = 22.0,
        reason: str = "idle",
        limit_mb: float = 0.0,
        auto_cleaned: bool = False,
        baseline_median_mb: float = 0.0,
        baseline_threshold_mb: float = 0.0,
        baseline_hour: int = 0,
    ) -> None:
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self._rule_id = rule_id
        self._name = name
        self._reason = reason
        self._stack_index = stack_index
        self.setObjectName("AlertCard")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        token = t()
        # 窗口需要留出投影区域；卡片本体由 paintEvent 自绘（QSS 无法为
        # WA_TranslucentBackground 的顶层 QFrame 可靠地填充底色）。
        self._shadow = token.sp(10)
        self.setFixedWidth(token.sp(372) + self._shadow * 2)

        column = QVBoxLayout(self)
        column.setContentsMargins(
            token.sp(18) + self._shadow, token.sp(16) + self._shadow,
            token.sp(18) + self._shadow, token.sp(16) + self._shadow,
        )
        column.setSpacing(token.sp(12))

        head = QHBoxLayout()
        head.setSpacing(token.sp(10))
        mark = icon_label("alert", token.warning, token.sp(18))
        head.addWidget(mark)
        if reason == "limit":
            heading = "超过单 Agent 限值"
        elif reason == "baseline":
            heading = "偏离时段基线"
        else:
            heading = "发现内存冗余"
        title = QLabel(i18n.tr(heading))
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("CardTitle")
        title.setStyleSheet("font-size: 15px;")
        head.addWidget(title)
        head.addStretch(1)
        close = icon_button(
            "x",
            i18n.tr("忽略并关闭（Esc）"),
            icon_size=token.sp(14),
            box=token.sp(26),
            level="dim",
        )
        close.clicked.connect(lambda: self.dismissClicked.emit(self._rule_id))
        head.addWidget(close)
        column.addLayout(head)

        # 拆成两个 QLabel 而不是单个富文本段落：QLabel 富文本的行高/段距
        # 会额外撑高控件，导致正文与按钮之间出现大块空白。
        if reason == "baseline":
            line1 = QLabel(
                i18n.tr(
                    "{name} 当前 {gb} GB，明显高于 {hour} 点时段基线 {base} MB。",
                    name=name,
                    gb=f"{memory_mb / 1024:.2f}",
                    hour=f"{baseline_hour:02d}",
                    base=f"{baseline_median_mb:.0f}",
                )
            )
            line1.setTextFormat(Qt.PlainText)
            line2 = QLabel(
                i18n.tr(
                    "高于触发阈值 {threshold} MB；可能是任务变重或内存未释放，建议先查看详情。",
                    threshold=f"{baseline_threshold_mb:.0f}",
                )
            )
            line2.setTextFormat(Qt.PlainText)
        elif reason == "limit":
            line1 = QLabel(
                i18n.tr(
                    "{name} 占用 {gb} GB，超过你设的 {limit} MB 限值。",
                    name=name,
                    gb=f"{memory_mb / 1024:.2f}",
                    limit=f"{limit_mb:.0f}",
                )
            )
            if auto_cleaned:
                line2 = QLabel(
                    i18n.tr("已按「超限自动回收」发起清理，可在记录页核对本次释放量。")
                )
            else:
                line2 = QLabel(
                    i18n.tr("它可能正在干活；可回收闲置工作集，不影响对话上下文与任务进度。")
                )
        else:
            line1 = QLabel(
                i18n.tr(
                    "{name} 占用 {gb} GB，但 CPU 接近空闲。",
                    name=name,
                    gb=f"{memory_mb / 1024:.2f}",
                )
            )
            line2 = QLabel(
                i18n.tr("可回收其闲置工作集，不影响对话上下文与任务进度。")
            )
        body_box = QVBoxLayout()
        body_box.setContentsMargins(0, 0, 0, 0)
        body_box.setSpacing(token.sp(4))
        for line in (line1, line2):
            line.setTextFormat(Qt.PlainText)
            line.setObjectName("CardDesc")
            line.setWordWrap(True)
            line.setStyleSheet("font-size: 12px;")
            body_box.addWidget(line)
        column.addLayout(body_box)

        # 四个动作按钮两列两排：窄卡片里每个按钮都够宽，英文/日文长文案也不吞字
        actions = QGridLayout()
        actions.setHorizontalSpacing(token.sp(8))
        actions.setVerticalSpacing(token.sp(8))
        clean = QPushButton(i18n.tr("立即回收"))
        clean.setObjectName("Primary")
        clean.setCursor(Qt.PointingHandCursor)
        clean.setToolTip(i18n.tr("立即回收（Enter）"))
        clean.setAccessibleName(i18n.tr("立即回收闲置内存"))
        clean.clicked.connect(lambda: self.cleanClicked.emit(self._rule_id))
        snooze = QPushButton(i18n.tr("稍后 10 分钟"))
        snooze.setObjectName("Ghost")
        snooze.setCursor(Qt.PointingHandCursor)
        snooze.setToolTip(i18n.tr("10 分钟后再提醒；期间不弹这个 Agent 的告警"))
        snooze.setAccessibleName(i18n.tr("10 分钟后提醒此 Agent"))
        snooze.clicked.connect(lambda: self.snoozeClicked.emit(self._rule_id))
        detail = QPushButton(i18n.tr("查看详情"))
        detail.setObjectName("Ghost")
        detail.setCursor(Qt.PointingHandCursor)
        detail.setToolTip(i18n.tr("在控制台定位这个 Agent"))
        detail.setAccessibleName(i18n.tr("在控制台查看详情"))
        detail.clicked.connect(lambda: self.openClicked.emit(self._rule_id))
        mute = QPushButton(i18n.tr("不再提醒"))
        mute.setObjectName("Ghost")
        mute.setCursor(Qt.PointingHandCursor)
        mute.setToolTip(i18n.tr("本次运行期间不再为这个 Agent 弹提醒（托盘菜单可恢复）"))
        mute.setAccessibleName(i18n.tr("本会话不再提醒此 Agent"))
        mute.clicked.connect(lambda: self.muteClicked.emit(self._rule_id))
        for button in (clean, snooze, detail, mute):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setStyleSheet("font-size: 13px;")
            button.setMinimumHeight(34)
        actions.addWidget(clean, 0, 0)
        actions.addWidget(snooze, 0, 1)
        actions.addWidget(detail, 1, 0)
        actions.addWidget(mute, 1, 1)
        actions.setColumnStretch(0, 1)
        actions.setColumnStretch(1, 1)
        self._mute_button = mute
        column.addLayout(actions)
        self._clean_button = clean
        # 告警卡是顶层 Qt.Tool 窗口，必须自己拿焦点，否则键盘事件落不到按钮上
        self.setFocusPolicy(Qt.StrongFocus)
        if reason == "limit":
            accessible = i18n.tr(
                "内存限值提醒：{name} 超过 {limit} MB", name=name, limit=f"{limit_mb:.0f}"
            )
        elif reason == "baseline":
            accessible = i18n.tr("时段基线提醒：{name}", name=name)
        else:
            accessible = i18n.tr("内存冗余提醒：{name}", name=name)
        self.setAccessibleName(accessible)

        screen = screen or QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else self.rect()
        self.adjustSize()
        self._target = QPoint(
            available.right() - self.width() - token.sp(18),
            available.bottom() - (self.height() + token.sp(10)) * (stack_index + 1) - token.sp(18),
        )
        self.move(self._target.x(), self._target.y() + token.sp(16))

        # 用子对象 QTimer，而不是 QTimer.singleShot：后者保存的是绑定方法，
        # 而本窗口设了 WA_DeleteOnClose —— 用户提前关闭卡片后，停留计时器
        # 会命中已析构的 C++ 对象，抛 RuntimeError。子对象定时器随窗口一起销毁。
        self._slide_timer = QTimer(self)
        self._slide_timer.setSingleShot(True)
        self._slide_timer.timeout.connect(self._slide_in)
        self._slide_timer.start(30)

        self._dwell_ms = max(3000, int(dwell_sec * 1000))
        self._close_timer = QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.timeout.connect(self.close)
        self._close_timer.start(self._dwell_ms)

    # --- 停留计时：鼠标在卡片上时不收，读完再走 ---
    # 不转调 super()：QWidget 的 enter/leave 默认空实现，而 PySide6 对
    # QEnterEvent 做严格签名检查，直接透传 QEvent 会抛 TypeError。
    def enterEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if self._close_timer.isActive():
            self._close_timer.stop()
        event.accept()

    def leaveEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if not self._close_timer.isActive():
            self._close_timer.start(self._dwell_ms)
        event.accept()

    def _slide_in(self) -> None:
        if not t().animations:
            self.move(self._target)
            return
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(self._target)
        self._anim.start()

    # --- 键盘 ---
    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        # 焦点放在主按钮：回车直接回收，Tab 切到「查看详情」与关闭
        self._clean_button.setFocus(Qt.OtherFocusReason)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        key = event.key()
        if key == Qt.Key_Escape:
            self.dismissClicked.emit(self._rule_id)
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.cleanClicked.emit(self._rule_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def relocate(self, screen, stack_index: int) -> None:
        """重新排位：关掉旧卡、换屏或新增一张时调用。不播滑入动画。"""
        token = t()
        self._stack_index = stack_index
        available = screen.availableGeometry() if screen is not None else self.rect()
        self._target = QPoint(
            available.right() - self.width() - token.sp(18),
            available.bottom() - (self.height() + token.sp(10)) * (stack_index + 1) - token.sp(18),
        )
        self.move(self._target)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        token = t()
        pad = self._shadow
        rect = QRectF(self.rect()).adjusted(pad, pad, -pad, -pad)
        radius = token.radius("md")

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        # 三层极低透明度黑色叠出柔和投影
        for index, alpha in ((3, 10), (2, 16), (1, 22)):
            path = QPainterPath()
            layer = rect.adjusted(-index, -index + 1, index, index + 2)
            path.addRoundedRect(layer, radius + index, radius + index)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawPath(path)

        card = QPainterPath()
        card.addRoundedRect(rect, radius, radius)
        painter.setBrush(QColor(token.surface))
        painter.setPen(QPen(QColor(token.border_strong), 1))
        painter.drawPath(card)
        painter.end()

