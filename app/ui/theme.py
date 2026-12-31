"""
theme.py - 由设计令牌生成全局 QSS

分工：
  tokens.py 负责「值」（颜色、字体、间距）；
  本文件负责「形」（组件外观），全部通过占位符替换注入令牌值。

这样做的原因：QSS 不适合用 f-string 拼接（花括号冲突），又会因为硬编码颜色
导致主题切换时漏改。统一占位符 + 一次替换，能保证深/浅两套主题与任意主色下
所有控件外观一致。
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Dict

from ..resources import vector
from .tokens import Tokens

# ---------------------------------------------------------------------------
# 指示器资源：QSS 的勾选框状态需要位图，运行时按主题色渲染到临时目录
# ---------------------------------------------------------------------------
_asset_dir: Path | None = None


def _assets(tokens: Tokens) -> Dict[str, str]:
    """生成/复用勾选、半选、展开箭头图像，返回可写入 QSS 的路径。"""
    global _asset_dir
    if _asset_dir is None:
        _asset_dir = Path(tempfile.gettempdir()) / "ramc_ui"
        _asset_dir.mkdir(parents=True, exist_ok=True)
    stamp = (
        f"{tokens.mode}-{tokens.accent.strip('#')}-{tokens.theme_style}-"
        f"{tokens.fs(14)}-{'hc' if tokens.high_contrast else 'std'}"
    )
    assets: Dict[str, str] = {}

    check_pixmap = vector.icon_pixmap("check", tokens.on_accent, tokens.fs(12), stroke=2.6)
    dash_pixmap = vector.icon_pixmap("minus", tokens.on_accent, tokens.fs(12), stroke=2.6)
    closed_pixmap = vector.icon_pixmap(
        "chevron-right", tokens.text_faint, tokens.fs(12), stroke=2.2
    )
    open_pixmap = vector.icon_pixmap("chevron-down", tokens.text_faint, tokens.fs(12), stroke=2.2)

    for name, pixmap in (
        ("check", check_pixmap),
        ("dash", dash_pixmap),
        ("branch_closed", closed_pixmap),
        ("branch_open", open_pixmap),
    ):
        path = _asset_dir / f"{name}_{stamp}.png"
        if not path.exists() or path.stat().st_size == 0:
            pixmap.save(str(path), "PNG")
        assets[name] = path.as_posix()
    return assets


_CSS = r"""
/* ---------- 基础 ---------- */
QWidget {
    color: __TEXT__;
    font-family: "__FONT_UI__";
    font-size: __F13__px;
}
QMainWindow { background: __BG__; }
QWidget#AppRoot, QWidget#ContentArea { background: __BG__; }
QWidget#PageBody { background: transparent; }
QLabel { background: transparent; }
QDialog { background: __BG__; }

/* ---------- 侧边栏 / 标题栏 ---------- */
QFrame#Sidebar { background: __SIDEBAR__; border: none; border-right: 1px solid __BORDER__; }
QFrame#TitleBar { background: __SIDEBAR__; border: none; border-bottom: 1px solid __BORDER__; }
QWidget#StatusBar { background: __BG__; border: none; border-top: 1px solid __BORDER__; }
QFrame#SidebarFooter { background: transparent; border: none; }
QFrame#SidebarCard {
    background: __ACCENT_GLOW__; border: 1px solid __BORDER__; border-radius: __R_SM__px;
}

/* ---------- 文本层级 ---------- */
QLabel#BrandName { font-size: __F15__px; font-weight: 600; color: __TEXT__; }
QLabel#BrandVersion {
    font-family: "__FONT_MONO__"; font-size: __F10__px; color: __TEXT_FAINT__;
}
QLabel#PageTitle { font-size: __F26__px; font-weight: 600; color: __TEXT__; }
QFrame#AccentBar {
    background: __GRAD_ACCENT_V__;
    border: none; border-radius: __S2__px;
}
QLabel#SidebarSection {
    color: __TEXT_FAINT__; font-size: __F11__px; font-weight: 600;
    letter-spacing: 1px;
    padding: __S6__px __S10__px __S4__px __S10__px;
}
QLabel#PageSub { font-size: __F12__px; color: __TEXT_DIM__; }
QLabel#CardTitle { font-size: __F16__px; font-weight: 600; color: __TEXT__; }
QLabel#CardDesc { font-size: __F12__px; color: __TEXT_DIM__; }
QLabel#FieldLabel { font-size: __F13__px; color: __TEXT__; }
QLabel#FieldDesc { font-size: __F12__px; color: __TEXT_DIM__; }
QLabel#Muted { font-size: __F12__px; color: __TEXT_DIM__; }
QLabel#Hint { font-size: __F11__px; color: __TEXT_FAINT__; }
QLabel#Mono { font-family: "__FONT_MONO__"; }
QLabel#ValueMono {
    font-family: "__FONT_MONO__"; font-size: __F20__px; font-weight: 600; color: __TEXT__;
}
QLabel#StatValue {
    font-family: "__FONT_MONO__"; font-size: __F24__px; font-weight: 600; color: __TEXT__;
}
QLabel#StatLabel { font-size: __F11__px; color: __TEXT_DIM__; }
QLabel#Chip {
    background: __ACCENT_SOFT__; color: __ACCENT_TEXT__; border-radius: __R_PILL__px;
    padding: __S3__px __S9__px; font-size: __F11__px; font-weight: 600;
}
QLabel#ChipDim {
    background: __SURFACE_ALT__; color: __TEXT_DIM__; border-radius: __R_PILL__px;
    padding: __S3__px __S9__px; font-size: __F11__px;
}
QLabel#ChipWarn {
    background: __WARNING_SOFT__; color: __WARNING__; border-radius: __R_PILL__px;
    padding: __S3__px __S9__px; font-size: __F11__px; font-weight: 600;
}
/* 记录 / 启动项等业务页的状态标签与提示条（v0.63.1） */
QLabel#StatusOn {
    background: __SUCCESS_SOFT__; color: __SUCCESS__;
    border-radius: __S11__px; padding: __S3__px __S9__px;
    font-size: __F11__px; font-weight: 600;
}
QLabel#StatusOff {
    background: __SURFACE_ALT__; color: __TEXT_DIM__;
    border-radius: __S11__px; padding: __S3__px __S9__px;
    font-size: __F11__px; font-weight: 500;
}
QLabel#StatusReadonly {
    background: transparent; color: __TEXT_DIM__;
    border: 1px solid __BORDER__; border-radius: __S11__px;
    padding: __S2__px __S9__px; font-size: __F11__px; font-weight: 500;
}
QLabel#WarnBanner {
    background: __WARNING_SOFT__; color: __WARNING__;
    border-radius: __R_SM__px; padding: __S8__px __S12__px;
    font-size: __F12__px;
}
QWidget#AdviceRow {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__;
    border-radius: __R_SM__px;
}
QFrame#PageDivider { background: __BORDER__; border: none; max-height: 1px; min-height: 1px; }

/* ---------- 卡片 ---------- */
QFrame#Card {
    background: __SURFACE__; border: 1px solid __BORDER__; border-radius: __R_CARD__px;
}
/* 卡片内的操作条：把「预估 + 按钮」收进一条浅色底，和筛选行分成两层 */
QFrame#Toolbar {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__; border-radius: __R_SM__px;
}
QFrame#SoftCard {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__; border-radius: __R_SM__px;
}
/* 玻璃卡片由 paintEvent 自绘，QSS 保持透明不抢底层 */
QFrame#GlassCard { background: transparent; border: none; }
QWidget#PageHost { background: transparent; border: none; }
QDialog#AuiDialog { background: __BG__; }
QWidget#GlassWell {
    background: __SURFACE__; border: 1px solid __BORDER__;
    border-radius: __R_SM__px;
}
QFrame#GlassToolbar {
    background: __SURFACE__; border: 1px solid __BORDER__;
    border-radius: __S20__px;
}
/* AP-171：外观设置底部暂存/应用操作条 */
QFrame#AppearanceApplyBar {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__;
    border-radius: __R_SM__px;
}
/* 设置页顶部分区行与运行子页条（v0.65.1）：透明底，不再叠两层满宽白卡 */
QFrame#SettingsNavRow, QFrame#SettingsSubNavRow {
    background: transparent; border: none;
}
QLabel#CardIcon {
    background: __ACCENT_SOFT__; border: 1px solid __ACCENT_LINE__;
    border-radius: __R_SM__px;
}
QLabel#CardTitle[variant="setting"] { font-size: __F15__px; font-weight: 600; }
QLabel#PreviewEyebrow {
    font-size: __F11__px; font-weight: 600; color: __TEXT_FAINT__;
    letter-spacing: 1px;
}
QLabel#PreviewTitle { font-size: __F22__px; font-weight: 600; color: __TEXT__; }
QFrame#DashboardToolbar {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__;
    border-radius: __R_LG__px;
}
QLabel#ConsoleTitle {
    font-size: __F24__px; font-weight: 700; color: __TEXT__; letter-spacing: 0.2px;
}
QLabel#ConsoleSub { font-size: __F12__px; color: __TEXT_DIM__; }
QFrame#StatBlock { background: transparent; border: none; }
/* 设置行之间的一条极淡分隔线：不画外框，避免看起来像一格格表格 */
QWidget#SettingRow { background: transparent; border-bottom: 1px solid __BORDER__; }
QWidget#SettingRow[last="true"] { border-bottom: none; }
QFrame#Divider { background: __BORDER__; border: none; max-height: 1px; min-height: 1px; }
/* Toast 通知堆叠：卡片由 Toast.paintEvent 自绘，这里保持容器透明 */
QFrame#Toast {
    background: transparent; border: none;
}
QLabel#ToastEyebrow {
    font-size: __F10__px; font-weight: 700; color: __TEXT_FAINT__; letter-spacing: 0.8px;
}
/* 告警卡：底色/描边/投影由 AlertPopup.paintEvent 自绘，
   透明顶层窗口不会自动绘制 QSS 背景，故此处保持透明 */
QFrame#AlertCard {
    background: transparent; border: none;
}

/* ---------- 按钮 ---------- */
/* 高度统一到约 34px、圆角 9px：比旧版（约 30px / 8px）更松，点起来不局促 */
QPushButton {
    background: __SURFACE_ALT__;
    color: __TEXT__;
    border: 1px solid __BORDER__;
    border-radius: __R_SM__px;
    padding: __S7__px __S16__px;
    min-height: __S20__px;
    font-size: __F13__px;
    font-weight: 500;
}
QPushButton:hover { background: __SURFACE_HOVER__; border-color: __BORDER_STRONG__; }
QPushButton:pressed { background: __ACCENT_SOFT__; }
QPushButton:focus { border: __FOCUS_W__px solid __FOCUS__; }
QPushButton:disabled { color: __TEXT_FAINT__; background: transparent; border-color: __BORDER__; }

QPushButton#Primary {
    background: __ACCENT__; color: __ON_ACCENT__; border: 1px solid __ACCENT__;
    font-weight: 600; padding: __S7__px __S18__px;
}
QPushButton#Primary:hover { background: __ACCENT_HOVER__; border-color: __ACCENT_HOVER__; }
QPushButton#Primary:pressed { background: __ACCENT_PRESS__; border-color: __ACCENT_PRESS__; }
QPushButton#Primary:disabled {
    background: __SURFACE_ALT__; color: __TEXT_FAINT__; border-color: __BORDER__;
}
/* v0.64.0：所有状态都显式带圆角，并且不使用过大的 999px —— 实测 Qt 对
   超出按钮高度的超大圆角会整条忽略，宁可写 18px 的胶囊半径也不能退化成直角 */
QPushButton#ConsolePrimary {
    background: __GRAD_PRIMARY__;
    color: __ON_ACCENT__; border: 1px solid __ACCENT__;
    border-radius: __S18__px; padding: __S8__px __S18__px;
    min-height: __S20__px; font-weight: 700;
}
QPushButton#ConsolePrimary:hover {
    background: __GRAD_PRIMARY_HOVER__;
    border-color: __ACCENT_HOVER__; border-radius: __S18__px;
}
QPushButton#ConsolePrimary:pressed {
    background: __ACCENT_PRESS__; border-color: __ACCENT_PRESS__;
    border-radius: __S18__px;
}
QPushButton#ConsolePrimary:disabled {
    background: __SURFACE_ALT__; color: __TEXT_FAINT__; border-color: __BORDER__;
    border-radius: __S18__px;
}
QPushButton#ConsoleSecondary {
    background: __SURFACE__; color: __TEXT__; border: 1px solid __BORDER_STRONG__;
    border-radius: __S18__px; padding: __S7__px __S14__px;
}
QPushButton#ConsoleSecondary:hover {
    background: __SURFACE_HOVER__; border-color: __ACCENT_LINE__;
    border-radius: __S18__px;
}
QPushButton#ConsoleSecondary:pressed { border-radius: __S18__px; }
QPushButton#ConsoleSecondary:disabled {
    background: transparent; color: __TEXT_FAINT__; border-color: __BORDER__;
    border-radius: __S18__px;
}
QPushButton#ConsoleGhost {
    background: transparent; color: __TEXT_DIM__; border: 1px solid transparent;
    border-radius: __S18__px; padding: __S7__px __S12__px;
}
QPushButton#ConsoleGhost:hover {
    background: __SURFACE_HOVER__; color: __TEXT__; border-radius: __S18__px;
}
QPushButton#ConsoleGhost:pressed { border-radius: __S18__px; }
QPushButton#ConsoleGhost:disabled { border-radius: __S18__px; }
QPushButton#ConsoleIcon {
    background: transparent; border: 1px solid transparent;
    border-radius: __R_SM__px; padding: 0;
    min-width: __S28__px; min-height: __S28__px;
}
QPushButton#ConsoleIcon:hover { background: __ACCENT_SOFT__; border-color: __ACCENT_LINE__; }
QPushButton#ConsoleIcon:focus, QPushButton#ConsolePrimary:focus,
QPushButton#ConsoleSecondary:focus, QPushButton#ConsoleGhost:focus {
    border: __FOCUS_W__px solid __FOCUS__;
}
QPushButton#ConsolePrimary:focus, QPushButton#ConsoleSecondary:focus,
QPushButton#ConsoleGhost:focus { border-radius: __S18__px; }
QPushButton#Soft {
    background: __ACCENT_SOFT__; color: __ACCENT_TEXT__; border: 1px solid transparent;
    font-weight: 600;
}
QPushButton#Soft:hover { background: __ACCENT_SOFT_HOVER__; border-color: __ACCENT_LINE__; }
/* 表格行里的「清理」：沿用 Soft 的配色，但把左右内边距压到 6px ——
   默认的 16px 会把 54px 宽的两字按钮挤到裁字（清字只剩右半）。 */
QPushButton#RowAction {
    background: __ACCENT_SOFT__; color: __ACCENT_TEXT__; border: 1px solid transparent;
    font-weight: 600; padding: 0 __S6__px;
}
QPushButton#RowAction:hover { background: __ACCENT_SOFT_HOVER__; border-color: __ACCENT_LINE__; }
QPushButton#RowAction:disabled { background: transparent; color: __TEXT_FAINT__; }
QPushButton#Ghost {
    background: transparent; border: 1px solid transparent; color: __TEXT_DIM__;
}
QPushButton#Ghost:hover { background: __SURFACE_HOVER__; color: __TEXT__; }
QPushButton#Ghost:checked { background: __ACCENT_SOFT__; color: __ACCENT_TEXT__; }
/* 启动项等表格行内的轻量胶囊按钮（v0.63.1） */
QPushButton#RowPill, QPushButton#RowPillAccent {
    border-radius: __S12__px; padding: 0 __S11__px; min-height: 0;
    font-size: __F11__px; font-weight: 500;
}
QPushButton#RowPill {
    background: __SURFACE_ALT__; color: __TEXT__; border: 1px solid __BORDER__;
}
QPushButton#RowPill:hover { background: __SURFACE_HOVER__; border-color: __BORDER_STRONG__; }
QPushButton#RowPill:focus { border: __FOCUS_W__px solid __FOCUS__; }
QPushButton#RowPillAccent {
    background: __ACCENT_SOFT__; color: __ACCENT_TEXT__; border: 1px solid transparent;
    font-weight: 600;
}
QPushButton#RowPillAccent:hover { background: __ACCENT_SOFT_HOVER__; border-color: __ACCENT_LINE__; }
QPushButton#RowPillAccent:focus { border: __FOCUS_W__px solid __FOCUS__; }
/* 操作条里的次要按钮：底下的 Toolbar 本身是 surface_alt，默认按钮底色与它同色，
   只剩一圈几乎看不见的描边，看上去像两段纯文字。这里反过来用卡片面色提起来 */
QPushButton#ToolbarButton {
    background: __SURFACE__; color: __TEXT__;
    border: 1px solid __BORDER_STRONG__;
}
QPushButton#ToolbarButton:hover { background: __SURFACE_HOVER__; border-color: __ACCENT_LINE__; }
QPushButton#ToolbarButton:disabled {
    background: transparent; color: __TEXT_FAINT__; border-color: __BORDER__;
}
/* 可点击的时段胶囊（定时清理）、以及「只剩一个时段」时的静态版：
   两者外观必须一致，否则用户分不清哪个能点 */
QPushButton#Chip {
    background: __SURFACE_ALT__; color: __TEXT__; border: 1px solid __BORDER__;
    border-radius: __S12__px; padding: __S6__px __S10__px; min-height: 0;
    font-size: __F12__px; font-weight: 500;
}
QPushButton#Chip:hover { background: __ACCENT_SOFT__; border-color: __ACCENT_LINE__; color: __ACCENT_TEXT__; }
QPushButton#Chip:focus { border-color: __FOCUS__; border-radius: __S12__px; }
QPushButton#Chip:disabled {
    background: transparent; border-color: __BORDER__; color: __TEXT_FAINT__;
    border-radius: __S12__px;
}
QLabel#ChipStatic {
    background: __SURFACE_ALT__; color: __TEXT__; border: 1px solid __BORDER__;
    border-radius: __S12__px; padding: __S6__px __S10__px; font-size: __F12__px;
}
QPushButton#Danger { background: transparent; border: 1px solid __DANGER__; color: __DANGER__; }
QPushButton#Danger:hover { background: __DANGER_SOFT__; }
QPushButton#IconBtn {
    background: transparent; border: 1px solid transparent; border-radius: __R_SM__px;
    padding: 0; min-height: 0;
}
QPushButton#IconBtn:hover { background: __SURFACE_HOVER__; border-color: transparent; }
QPushButton#NavItem {
    background: transparent; border: 1px solid transparent; border-radius: __R_SM__px;
    padding: 0 __S14__px; text-align: left; min-height: 0;
    color: __TEXT_DIM__; font-size: __F13__px; font-weight: 500;
}
QPushButton#NavItem:hover {
    background: transparent; color: __TEXT__;
}
/* v0.64.0 GooeyNavDock：选中态由父轨道自绘墨色粘滞胶囊托底，
   按钮只保留文字与图标换色，不再自己画底，避免胶囊与按钮底色打架 */
QPushButton#NavItem:checked {
    background: transparent; color: __ON_ACCENT__;
    border: 1px solid transparent; font-weight: 600;
}
QFrame#NavRail {
    background: __SURFACE__; border: 1px solid __BORDER__;
    border-radius: __R_LG__px;
}
/* AP86 帮助页关键流程一步一图 */
QFrame#GuidePanel {
    background: __SURFACE__; border: 1px solid __BORDER__;
    border-radius: __R_LG__px;
}
QFrame#GuideStep {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__;
    border-radius: __R_CARD__px;
}
QLabel#GuideStepNumber {
    color: __ACCENT_TEXT__; font-size: __F11__px; font-weight: 700;
    background: transparent;
}
QPushButton#GuideFlow {
    background: __SURFACE_ALT__; color: __TEXT_DIM__;
    border: 1px solid __BORDER__; border-radius: __R_PILL__px;
    padding: __S5__px __S12__px; min-height: 0;
    font-size: __F12__px; font-weight: 600;
}
QPushButton#GuideFlow:hover { background: __SURFACE_HOVER__; color: __TEXT__; }
QPushButton#GuideFlow:checked {
    background: __ACCENT_SOFT__; color: __ACCENT_TEXT__; border-color: __ACCENT_LINE__;
}
QPushButton#WinBtn {
    background: transparent; border: none; border-radius: 6px;
    color: __TEXT_DIM__; padding: 0; min-height: 0; font-size: __F12__px;
}
QPushButton#WinBtn:hover { background: __SURFACE_HOVER__; color: __TEXT__; }
QPushButton#WinClose:hover { background: #E5484D; color: #FFFFFF; }

/* ---------- 键盘焦点可见（v0.60.0） ---------- */
/* 各按钮的 #objectName 规则会覆盖通用 QPushButton:focus，这里逐个补齐
   2px 主色焦点环；图标按钮与标题栏按钮尺寸小，用 1px 内描边避免裁切。 */
QPushButton#Primary:focus, QPushButton#Soft:focus, QPushButton#Ghost:focus,
QPushButton#Danger:focus, QPushButton#ToolbarButton:focus, QPushButton#RowAction:focus,
QPushButton#Chip:focus, QCheckBox:focus, QRadioButton:focus {
    border: __FOCUS_W__px solid __FOCUS__;
}
QCheckBox:focus, QRadioButton:focus { border-radius: __R_SM__px; padding: 1px 2px; }
QPushButton#IconBtn:focus, QPushButton#WinBtn:focus, QPushButton#WinClose:focus {
    border: __FOCUS_SM__px solid __FOCUS__;
}
QPushButton#NavItem:focus {
    border: __FOCUS_SM__px solid __FOCUS__;
}
QPushButton#GuideFlow:focus { border: __FOCUS_W__px solid __FOCUS__; }
/* v0.65.0：点击后的按钮会保留键盘焦点，:focus 不能再把选中态文字改回 __TEXT__，
   否则文字与墨色/主色胶囊几乎同色；选中 + 焦点必须继续用胶囊上的对比色。
   AP92：选中态焦点不再隐藏描边，改用胶囊内可读的文字对比色描边。 */
QPushButton#NavItem:checked:focus {
    border: __FOCUS_W__px solid __ON_ACCENT__; color: __ON_ACCENT__;
}

/* ---------- 输入控件 ---------- */
QLineEdit, QComboBox, QFontComboBox, QSpinBox, QDoubleSpinBox {
    background: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: __R_SM__px;
    padding: __S6__px __S11__px;
    min-height: __S20__px;
    color: __TEXT__;
    font-size: __F13__px;
    selection-background-color: __ACCENT_SOFT__;
    selection-color: __ACCENT_TEXT__;
}
QLineEdit:hover, QComboBox:hover, QFontComboBox:hover,
QSpinBox:hover, QDoubleSpinBox:hover { border-color: __BORDER_STRONG__; }
QLineEdit:focus, QComboBox:focus, QFontComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus {
    border: __FOCUS_SM__px solid __FOCUS__; background: __SURFACE__;
}
QTreeView:focus, QTableView:focus, QListWidget:focus, QListView:focus {
    border: __FOCUS_W__px solid __FOCUS__;
}
QSlider:focus::groove:horizontal { background: __FOCUS__; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: __TEXT_FAINT__; }
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    width: 0px; height: 0px; border: none;
}
/* 下拉箭头的热区：以前写成 width: 0，箭头区没有可点的像素，点右侧只会把焦点
   丢给编辑框（可编辑下拉的表现就是「点箭头 = 进编辑」）。现在给它一个真实宽度，
   箭头本身由 _ComboPaint 自绘（与这块热区居中对齐），默认箭头用 0 尺寸隐藏 */
QComboBox::drop-down, QFontComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: __S28__px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow, QFontComboBox::down-arrow {
    image: none; width: 0px; height: 0px;
}
QComboBox QAbstractItemView {
    background: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: __R_SM__px;
    padding: __S4__px;
    outline: none;
    selection-background-color: __ACCENT_SOFT__;
    selection-color: __TEXT__;
}
QComboBox QAbstractItemView::item { padding: __S5__px __S8__px; min-height: __S20__px; }

/* ---------- 勾选 / 表格指示器 ---------- */
QCheckBox, QRadioButton { spacing: __S8__px; color: __TEXT__; background: transparent; }
QTreeView::indicator, QCheckBox::indicator, QTableWidget::indicator,
QTableView::indicator, QListView::indicator {
    width: __S16__px; height: __S16__px;
    border: 1px solid __BORDER_STRONG__;
    border-radius: 4px;
    background: __INPUT__;
}
QTreeView::indicator:hover, QCheckBox::indicator:hover,
QTableWidget::indicator:hover { border-color: __ACCENT__; }
QTreeView::indicator:checked, QCheckBox::indicator:checked,
QTableWidget::indicator:checked, QTableView::indicator:checked {
    background: __ACCENT__; border-color: __ACCENT__; image: url("__IMG_CHECK__");
}
QTreeView::indicator:indeterminate, QCheckBox::indicator:indeterminate,
QTableWidget::indicator:indeterminate {
    background: __ACCENT__; border-color: __ACCENT__; image: url("__IMG_DASH__");
}
QTreeView::indicator:disabled, QCheckBox::indicator:disabled {
    background: __SURFACE_ALT__; border-color: __BORDER__;
}

/* ---------- 树 / 表 ---------- */
QTreeWidget, QTreeView, QTableWidget, QTableView {
    background: transparent;
    border: none;
    outline: none;
    alternate-background-color: transparent;
    selection-background-color: transparent;
}
QTreeView::item, QTableView::item, QTableWidget::item {
    border: none;
    padding: __S6__px __S8__px;
    color: __TEXT__;
    background: transparent;
}
QTreeView::item:hover, QTableWidget::item:hover { background: __SURFACE_ALT__; }
QTreeView::item:selected, QTableWidget::item:selected {
    background: __ACCENT_SOFT__; color: __TEXT__;
}
/* 列表控件（目前只有「一键优化跳过名单」用）：不补这段会回落 Fusion 默认灰板 */
QListWidget {
    background: __SURFACE_ALT__; border: 1px solid __BORDER__;
    border-radius: __R_SM__px; padding: __S4__px; outline: none;
}
QListWidget::item {
    padding: __S6__px __S8__px; border-radius: __R_SM__px; color: __TEXT__;
}
QListWidget::item:hover { background: __SURFACE_HOVER__; }
QListWidget::item:selected { background: __ACCENT_SOFT__; color: __TEXT__; }

QHeaderView { background: transparent; border: none; }
QHeaderView::section {
    background: transparent;
    color: __TEXT_FAINT__;
    border: none;
    border-bottom: 1px solid __BORDER__;
    padding: __S8__px __S10__px;
    font-size: __F11__px;
    font-weight: 600;
    letter-spacing: 0.4px;
}
QTableCornerButton::section { background: transparent; border: none; }

QTreeView::branch { background: transparent; }
QTreeView::branch:has-children:closed { image: url("__IMG_BRANCH_CLOSED__"); }
QTreeView::branch:has-children:open { image: url("__IMG_BRANCH_OPEN__"); }

/* ---------- 滚动 ---------- */
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QAbstractScrollArea::corner { background: transparent; }
QScrollBar:vertical { background: transparent; width: 6px; margin: 3px 1px; }
QScrollBar::handle:vertical {
    background: __BORDER_STRONG__; border-radius: 3px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: __TEXT_FAINT__; }
QScrollBar:horizontal { background: transparent; height: 6px; margin: 1px 3px; }
QScrollBar::handle:horizontal {
    background: __BORDER_STRONG__; border-radius: 3px; min-width: 28px;
}
QScrollBar::handle:horizontal:hover { background: __TEXT_FAINT__; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; background: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
/* GlassScrollBar 自绘通透胶囊拇指：这里只给 12px 命中区，并把默认手柄让成透明 */
QScrollBar#GlassScrollBar:vertical { background: transparent; width: 12px; margin: 0; border: none; }
QScrollBar#GlassScrollBar:horizontal { background: transparent; height: 12px; margin: 0; border: none; }
QScrollBar#GlassScrollBar::handle:vertical { background: transparent; border: none; min-height: 28px; }
QScrollBar#GlassScrollBar::handle:horizontal { background: transparent; border: none; min-width: 28px; }
QScrollBar#GlassScrollBar::add-line, QScrollBar#GlassScrollBar::sub-line {
    width: 0; height: 0; background: none; border: none;
}
QScrollBar#GlassScrollBar::add-page, QScrollBar#GlassScrollBar::sub-page {
    background: transparent; border: none;
}

/* ---------- 菜单 / 提示 ---------- */
QMenu {
    background: __SURFACE__; border: 1px solid __BORDER__; border-radius: __R_SM__px;
    padding: __S4__px;
}
QMenu::item {
    padding: __S7__px __S18__px; border-radius: 7px; color: __TEXT__;
    font-size: __F13__px;
}
QMenu::item:selected { background: __ACCENT_SOFT__; color: __TEXT__; }
QMenu::item:disabled { color: __TEXT_FAINT__; }
QMenu::separator { height: 1px; background: __BORDER__; margin: __S4__px __S8__px; }
QToolTip {
    background: __SURFACE__; color: __TEXT__; border: 1px solid __BORDER_STRONG__;
    border-radius: __R_SM__px;
    padding: __S6__px __S10__px; font-size: __F12__px;
}

/* ---------- 其它 ---------- */
QSlider::groove:horizontal { height: 4px; background: __BORDER_STRONG__; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0; border-radius: 8px;
    background: __SURFACE__; border: 1.5px solid __ACCENT__;
}
QSlider::handle:horizontal:hover { border-color: __TEXT__; }
QSlider::sub-page:horizontal { background: __ACCENT__; border-radius: 2px; }

QProgressBar {
    background: __SURFACE_ALT__; border: none; border-radius: 4px;
    height: 8px; text-align: center; color: transparent;
}
QProgressBar::chunk {
    background: __GRAD_PROGRESS__;
    border-radius: 4px;
}

QTextBrowser, QTextEdit {
    background: transparent; border: none; color: __TEXT__;
}
/* 空表提示：贴在表格视口上的一层文字，不占布局 */
QLabel#TreeEmpty { color: __TEXT_FAINT__; font-size: __F13__px; background: transparent; }

QStatusBar { background: transparent; border: none; color: __TEXT_FAINT__; }
QStatusBar::item { border: none; }
QLabel#StatusLabel { color: __TEXT_FAINT__; font-size: __F11__px; font-family: "__FONT_MONO__"; }

/* ---------- v0.65.2 周报 / 通知中心 / 规则页 ---------- */
QLabel#ReportConclusion { font-size: __F15__px; font-weight: 600; color: __TEXT__; }
QTreeWidget#ReportTree { background: transparent; border: none; outline: none; }
QTreeWidget#ReportTree::item {
    padding: __S6__px __S8__px;
    border-bottom: 1px solid __BORDER__;
    color: __TEXT__;
}
QTreeWidget#ReportTree QHeaderView::section {
    background: transparent;
    color: __TEXT_FAINT__;
    border: none;
    border-bottom: 1px solid __BORDER__;
    padding: __S6__px __S8__px;
    font-size: __F11__px;
    font-weight: 600;
}

QLabel#NotifTitle { font-size: __F13__px; font-weight: 600; color: __TEXT__; }
QLabel#NotifNew {
    background: __ACCENT__; color: __ON_ACCENT__;
    border-radius: 9px; padding: 0 __S4__px;
    font-size: __F10__px; font-weight: 700;
}
QPushButton#NotifDelete {
    background: transparent; border: 1px solid transparent;
    border-radius: 14px; padding: 0;
}
QPushButton#NotifDelete:hover { background: __DANGER_SOFT__; border-color: transparent; }
QPushButton#NotifDelete:focus { border: __FOCUS_SM__px solid __FOCUS__; }

QLabel#RuleHeroIcon { background: __ACCENT__; border-radius: 14px; }
QFrame#ToolbarDivider { background: __BORDER__; border: none; }
QFrame#RuleTableWrap {
    background: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: __R_CARD__px;
}
QTableWidget#RuleTable { background: transparent; border: none; outline: none; padding: 0; }
QTableWidget#RuleTable::item {
    padding: __S4__px __S10__px;
    border: none;
    border-bottom: 1px solid __BORDER__;
    color: __TEXT__;
    background: transparent;
}
QTableWidget#RuleTable::item:hover { background: __SURFACE_ALT__; }
QTableWidget#RuleTable::item:selected { background: __ACCENT_SOFT__; color: __TEXT__; }
QTableWidget#RuleTable QHeaderView::section {
    background: transparent;
    color: __TEXT_FAINT__;
    border: none;
    border-bottom: 1px solid __BORDER__;
    padding: __S8__px __S10__px;
    font-size: __F11__px;
    font-weight: 600;
    letter-spacing: 0.4px;
}
QLineEdit#RuleSearch {
    background: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 17px;
    padding: __S6__px __S12__px __S6__px __S32__px;
}
QLineEdit#RuleSearch:focus { border: __FOCUS_SM__px solid __FOCUS__; }
QLineEdit#SettingsSearch {
    background: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 17px;
    padding: __S6__px __S12__px;
}
QLineEdit#SettingsSearch:focus { border: __FOCUS_SM__px solid __FOCUS__; }
QFrame#SettingsSearchPanel {
    background-color: __SURFACE__;
    border: 1px solid __BORDER_STRONG__;
    border-radius: __R_SM__px;
}
QListWidget#SettingsSearchList {
    background: transparent;
    border: none;
    outline: none;
}
QListWidget#SettingsSearchList::item {
    border-radius: __R_SM__px;
    padding: __S4__px;
}
QListWidget#SettingsSearchList::item:selected { background: __ACCENT_SOFT__; }
QLabel#SearchResultTitle { color: __TEXT__; font-weight: 600; }
"""


def build_stylesheet(tokens: Tokens) -> str:
    assets = _assets(tokens)
    flat = bool(getattr(tokens, "flat", False))
    accent_bar_bg = (
        tokens.accent
        if flat
        else (
            f"qlineargradient(x1:0, y1:0, x2:0, y2:1, "
            f"stop:0 {tokens.accent}, stop:1 {tokens.accent_press})"
        )
    )
    primary_bg = (
        tokens.accent
        if flat
        else (
            f"qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            f"stop:0 {tokens.accent}, stop:1 {tokens.accent_hover})"
        )
    )
    primary_hover_bg = (
        tokens.accent_hover
        if flat
        else (
            f"qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            f"stop:0 {tokens.accent_hover}, stop:1 {tokens.accent})"
        )
    )
    progress_bg = (
        tokens.accent
        if flat
        else (
            f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {tokens.accent_press}, "
            f"stop:0.55 {tokens.accent}, stop:1 {tokens.accent_hover})"
        )
    )
    replacements: Dict[str, str] = {
        "__GRAD_ACCENT_V__": accent_bar_bg,
        "__GRAD_PRIMARY__": primary_bg,
        "__GRAD_PRIMARY_HOVER__": primary_hover_bg,
        "__GRAD_PROGRESS__": progress_bg,
        "__BG__": tokens.bg,
        "__SIDEBAR__": tokens.sidebar,
        "__SURFACE__": tokens.surface,
        "__SURFACE_ALT__": tokens.surface_alt,
        "__SURFACE_HOVER__": tokens.surface_hover,
        "__INPUT__": tokens.input,
        "__BORDER__": tokens.border,
        "__BORDER_STRONG__": tokens.border_strong,
        "__TEXT__": tokens.text,
        "__TEXT_DIM__": tokens.text_dim,
        "__TEXT_FAINT__": tokens.text_faint,
        "__ACCENT__": tokens.accent,
        "__FOCUS__": tokens.focus,
        "__FOCUS_W__": "3" if tokens.high_contrast else "2",
        "__FOCUS_SM__": "3" if tokens.high_contrast else "1",
        "__ACCENT_HOVER__": tokens.accent_hover,
        "__ACCENT_PRESS__": tokens.accent_press,
        "__ACCENT_SOFT__": tokens.spot_soft,
        "__ACCENT_SOFT_HOVER__": tokens.spot_soft_hover,
        "__ACCENT_LINE__": tokens.spot_line,
        "__ACCENT_TEXT__": tokens.spot_text,
        "__ACCENT_GLOW__": tokens.spot_glow,
        "__ON_ACCENT__": tokens.on_accent,
        "__WARNING__": tokens.warning,
        "__DANGER__": tokens.danger,
        "__DANGER_SOFT__": tokens.danger_soft,
        "__WARNING_SOFT__": tokens.warning_soft,
        "__SUCCESS__": tokens.success,
        "__SUCCESS_SOFT__": tokens.success_soft,
        "__FONT_UI__": tokens.font_ui,
        "__FONT_MONO__": tokens.font_mono,
        "__R_SM__": str(tokens.radius("sm")),
        "__R_CARD__": str(tokens.radius("md")),
        "__R_LG__": str(tokens.radius("lg")),
        "__R_PILL__": "999",
        "__IMG_CHECK__": assets["check"],
        "__IMG_DASH__": assets["dash"],
        "__IMG_BRANCH_CLOSED__": assets["branch_closed"],
        "__IMG_BRANCH_OPEN__": assets["branch_open"],
    }
    for size in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32):
        replacements[f"__S{size}__"] = str(tokens.sp(size))
    for size in (10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 26, 28):
        replacements[f"__F{size}__"] = str(tokens.fs(size))

    css = _CSS
    # 先替换长键，避免 __ACCENT__ 抢先匹配 __ACCENT_SOFT__
    for key in sorted(replacements, key=len, reverse=True):
        css = css.replace(key, replacements[key])
    return css
