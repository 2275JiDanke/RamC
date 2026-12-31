"""帮助页 - 使用说明与参数含义。"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFontMetrics,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..core import i18n, onboarding
from ..core.help_guides import flow_for_section
from ..resources import vector
from . import motion
from . import tokens as tk
from .components import (
    ConsoleBackdrop,
    ConsoleHeader,
    GlassCard,
    install_glass_scrollbar,
    layout_of,
)
from .help_guides import HelpGuidePanel
from .help_i18n import build_help_html_en, guide_notice, notice_items


def build_help_html(tokens: tk.Tokens, version: str = "") -> str:
    """用当前主题令牌生成文档样式，保证深浅两套下都可读。

    `version` 仅为兼容旧调用保留；帮助页不再展示版本记录。
    """
    _ = version
    text = tokens.text
    dim = tokens.text_dim
    faint = tokens.text_faint
    accent = tokens.accent
    border = tokens.border
    surface_alt = tokens.surface_alt
    warning = tokens.warning
    mono = tokens.font_mono
    ui = tokens.font_ui
    threshold_map = html.escape(onboarding.threshold_mapping_text()).replace("\n", "<br>")

    def h2(number: str, title: str) -> str:
        return (
            f'<h2 style="font-family:{ui}; font-size:19px; font-weight:600; color:{text};'
            f' border-bottom:1px solid {border}; padding-bottom:8px; margin:32px 0 14px 0;">'
            f'<span style="color:{accent};">{number}</span>&nbsp;&nbsp;{title}</h2>'
        )

    def cell(content: str, color: Optional[str] = None, width: str = "") -> str:
        style = (
            f"padding:11px 14px; border-bottom:1px solid {border}; color:{color or text};"
            " font-size:13px; line-height:175%;"
        )
        if width:
            style += f" width:{width};"
        return f'<td style="{style}">{content}</td>'

    def head_cell(content: str) -> str:
        return (
            f'<td style="padding:10px 14px; border-bottom:1px solid {border}; color:{faint};'
            f' font-size:12px; font-weight:600;">{content}</td>'
        )

    def kbd(text_value: str) -> str:
        return (
            f'<span style="font-family:{mono}; font-size:11px; background:{surface_alt};'
            f' color:{text}; padding:1px 6px;">{text_value}</span>'
        )

    def callout(content: str) -> str:
        # 表格单元格不会继承外层 line-height，正文需单独包一层段落，
        # 否则 12px 中文会挤在一起。
        return (
            f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:16px 0;">'
            f'<tr><td style="background:{surface_alt}; border-left:3px solid {warning};'
            f' padding:14px 18px; color:{text}; font-size:13px; border-radius:8px;">'
            f'<p style="margin:0; line-height:190%;">{content}</p></td></tr></table>'
        )

    toc = " &nbsp;·&nbsp; ".join(
        f'<a href="#{anchor}" style="color:{dim}; text-decoration:none; font-size:11px;">{label}</a>'
        for anchor, label in (
            ("start", "快速上手"),
            ("levels", "内存分级"),
            ("clean", "清理层级"),
            ("look", "外观与字体"),
            ("detect", "识别不到"),
            ("tray", "后台提醒"),
            ("security", "安全与权限"),
            ("faq", "常见问题"),
        )
    )

    # 排序项与「运行」分区顺序直接从界面定义读取，界面改了帮助页自动同步
    from .dashboard import SORT_ITEMS
    from .settings import RUN_SECTION_ORDER

    sort_labels_text = " / ".join(label for label, _key in SORT_ITEMS)
    run_sections_text = "、".join(RUN_SECTION_ORDER)

    doc = f"""
<div style="font-family:{ui}; color:{text}; font-size:14px; line-height:1.9;">
  <div style="color:{faint}; font-size:12px; letter-spacing:0.6px;">使用说明</div>
  <h1 style="font-size:30px; font-weight:600; color:{text}; margin:4px 0 6px 0;">RamC 使用指南</h1>
  <p style="color:{dim}; margin:0 0 4px 0; font-size:14px;">
    受管应用运行时内存优化工具
  </p>
  <p style="margin:10px 0 0 0;">{toc}</p>

  <p style="color:{dim}; margin-top:16px;">
    长时间运行的 AI 工具（WorkBuddy、Claude Code、Cursor、ChatGPT 等）、IDE、工程计算与设计软件
    会积累大量不活跃的工作集。本工具识别这些受管应用，
    把闲置物理页归还系统，<b style="color:{text};">不终止进程、不丢失对话上下文</b>。
  </p>

  {h2("01", "快速上手")}
  <a name="start"></a>
  <ol style="margin:6px 0 0 0; padding-left:20px;">
    <li>打开「控制台」，列表默认按规则顺序排列，搜索框右侧可切「{sort_labels_text}」排序
        （运行中的永远在前）；<span style="color:{accent};">●</span> 表示运行中，
        <span style="color:{faint};">○</span> 表示未使用。</li>
    <li>点击受管应用名称前的三角展开，可以看到它名下的每个进程及内存分级。</li>
    <li>勾选目标后点「清理选中」，或直接点「一键优化」回收全部可清理进程并清理系统缓存。</li>
    <li>想回顾某类清理，去「记录」页：右上角「来源」下拉可按「一键优化 / 定时清理 / 提醒清理 /
        选中清理」过滤，和右侧的时间范围是「同时成立」的关系；「按应用/ 按周」汇总也跟着这个来源走，
        所以「这个月定时清理到底省了多少」一次就能算出来。</li>
    <li>顶部「自动扫描」开关控制后台轮询；关闭后仅手动刷新时才扫描，后台开销最低。</li>
    <li>关闭窗口默认驻留托盘，单击或双击托盘图标唤回窗口，右键菜单也可用键盘（Alt+S / Alt+O / Alt+A…）。</li>
    <li>键盘：<code>F5</code> 或 <code>Ctrl+R</code> 扫描，<code>Ctrl+1~6</code> 切页，<code>Ctrl+,</code> 打开设置，
        <code>F1</code> 打开帮助，<code>Ctrl+Tab</code> / <code>Ctrl+Shift+Tab</code> 按侧栏顺序切换，<code>Ctrl+F</code> 聚焦搜索框，
        <code>Ctrl+Shift+M</code> 弹出托盘菜单；侧栏按钮可用上下方向键 / Home / End 切页，帮助详情按 <code>Esc</code> 返回主题总览；
        告警卡上 <code>Esc</code> 关闭、<code>Enter</code> 立即回收。</li>
  </ol>

  {h2("02", "内存分级怎么看")}
  <a name="levels"></a>
  <p style="color:{
        dim
    }; margin-top:4px;">展开受管应用后会出现两列内存，理解它们的区别就不会误清：</p>
  <table width="100%" cellspacing="0" cellpadding="0">
    <tr>{head_cell("列")}{head_cell("含义")}{head_cell("清理是否改变")}</tr>
    <tr>{cell(f'<span style="color:{accent};">私有</span>', accent, "22%")}
        {cell("进程独占的提交内存（Private Bytes），代表它真实需要的量")}
        {cell("不变")}</tr>
    <tr>{cell(f'<span style="color:{accent};">可回收</span>', accent, "22%")}
        {cell("进程工作集（Working Set），即此刻驻留的物理页")}
        {cell("释放的就是这一项")}</tr>
  </table>
  <p style="color:{
        dim
    };">标记为「保留」的进程不建议清理（WebView 宿主、cmd / powershell 等命令解释器），
     默认不勾选，避免打断正在执行的任务。</p>

  {h2("03", "清理层级")}
  <a name="clean"></a>
  <table width="100%" cellspacing="0" cellpadding="0">
    <tr>{head_cell("层级")}{head_cell("机制")}{head_cell("权限与影响")}</tr>
    <tr>{cell("L1 进程级", accent, "18%")}{cell("EmptyWorkingSet（回收进程工作集）")}
        {cell("无需管理员；只影响被选中的进程，安全可反复执行")}</tr>
    <tr>{cell("L2 系统级", accent, "18%")}{
        cell("NtSetSystemInformation 清理 Standby / Modified / 文件缓存")
    }
        {cell("需管理员；影响整机缓存，通常可释放 10–50% 的缓存占用")}</tr>
  </table>
  {
        callout(
            f'<b style="color:{warning};">提示</b> &nbsp; 未以管理员身份运行时，L2 会自动跳过并在状态栏说明，L1 不受影响。'
            f"右键程序 → 以管理员身份运行即可解锁 L2。"
        )
    }

  {h2("04", "外观与字体")}
  <a name="look"></a>
  <p style="margin-top:4px;">设置页分「外观 / 运行 / 规则」三块，顶部切换（也能用左右方向键切）；「运行」里按顺序是
     {run_sections_text}，每块都独立成一个模块维护（「清理策略」含跳过名单与新手引导）。
     「场景避让」决定自动路径要不要给你让路：全屏游戏 / 全屏视频、PPT 演示、摄像头或麦克风被占用、
     锁屏、以及你正在用的那个应用，都会让定时清理与告警自动回收跳过；手动一键优化与单应用清理不受限。
     判定不读窗口标题、画面与声音，探测失败时按「没有场景」处理。
     定时清理支持多个固定时刻（一天最多 6 个，每个都享受 120 分钟宽限）、空闲触发、只在工作日、
     电池供电时跳过四种条件，卡片底部会实时显示下次预计时间与该天共有几个时段。
     勾上「用系统计划任务兜底」后，程序没开着也能按点清一次：每个时段登记一个用户级 Windows 计划任务，
     到点用隐藏命令行清一次（同样过电池、场景、低活跃与「今天已清过」这些闸门），
     主程序正好在跑时不会双份清理，卡片底部显示「已就绪 / 未登记 / 待同步」。
     开机自启时可以设「开机后延迟开始监控」（0–600 秒，0 表示不延迟）：这段时间里不扫描、不弹告警，
     等系统稳定下来再开始；这期间你打开主窗口会立刻结束等待。
     「空闲触发至少间隔」这个冷却<b style="color:{
        text
    };">只约束空闲触发</b>——人一直在用电脑、刚清完又闲置下来时不至于
     反复清；按点触发严格按你设的时刻走，09:00 与 09:30 都设了就都会清。托盘菜单还有
     「今天不再按点清理」，勾上之后今天只停按点、空闲触发照旧，第二天自动恢复。
     外观提供七项视觉参数（另有界面语言与内存仪表两项独立设置），全部即时生效：</p>
  <ul style="margin:6px 0 0 0; padding-left:22px; color:{dim};">
    <li><b style="color:{text};">明暗模式</b>：深色 / 浅色 / 跟随系统（读取 Windows应用主题）。</li>
    <li><b style="color:{
        text
    };">主题色</b>：七个预设 + 任意 HEX 输入，主色只用于主按钮、选中态、仪表与开关。</li>
    <li><b style="color:{
        text
    };">界面字体</b>：直接列出系统已安装的字体，支持任选替换；点旁边的「自动」恢复推荐字体。</li>
    <li><b style="color:{
        text
    };">等宽字体</b>：数值与代码样式文本使用的字体，同样可从系统字体列表选择。</li>
    <li><b style="color:{text};">字号缩放</b>：80%–160%，适配高分辨率屏或视力需求。</li>
    <li><b style="color:{text};">界面密度</b>：紧凑 / 标准 / 舒适，控制内边距与行高。</li>
    <li><b style="color:{
        text
    };">界面动效</b>：完整 / 低动效 / 关闭三档；关闭后全部静态，窗口隐藏到托盘、
        最小化或切到别的应用时也会自动暂停动效，进一步降低后台开销。</li>
    <li><b style="color:{text};">界面语言</b>：跟随系统 / 简体中文 / 繁體中文 / English / 日本語，
        选好后点右侧「应用」立即切换，无需重启程序。</li>
    <li><b style="color:{text};">内存仪表</b>：控制台内存占比可切换为环形指针或潮汐液面。</li>
  </ul>
  <p style="margin-top:8px;">调乱了也不要紧：卡片末尾的<b style="color:{
        text
    };">「恢复默认外观」</b>会先确认一次，
     然后把上面外观参数一起还原成浅色 · 墨白 · 系统字体 · 100% · 标准密度 · 完整动效。它只碰外观，
     清理策略、定时清理与应用规则都不受影响。</p>

  {h2("05", "识别不到我的应用？")}
  <a name="detect"></a>
  <p style="margin-top:4px;">「设置 → 规则 → 添加应用」，填写进程名或命令行关键字，两者是「或」关系：</p>
  <ul style="margin:6px 0 0 0; padding-left:20px; color:{dim};">
    <li>进程名：精确匹配，例如 {kbd("myagent.exe")}，可在任务管理器「详细信息」中查看。</li>
    <li>命令行关键字：命令行包含即命中，例如 {
        kbd("my-agent serve")
    }，适合 node / python 等通用宿主。</li>
    <li>常用本地 AI 工具可以先点「模板库」：Ollama、LM Studio、Jan、GPT4All、Cherry Studio、
        Chatbox、Open WebUI、n8n 等模板会预填匹配依据，保存前仍可改并试算。</li>
    <li>团队里已经有人配好规则时，可以用「导入模板」直接载入；「导出模板」只带匹配条件，
        不带本机 id，不会覆盖别人的内置规则。</li>
    <li>需要版本、校验与签名时用「导出规则包 / 导入规则包」：规则包带包名称、版本号与
        SHA-256 校验，可选 RSA-SHA256 签名；导入前会弹出预览，逐条标出新增与跳过，
        未签名或公钥未受信任都会明确提示，确认后才写配置。</li>
    <li>模板不会把 node.exe / python.exe 当唯一依据；宿主类工具只按更具体的命令行关键字识别。</li>
    <li>添加后回到控制台点刷新即可看到。</li>
  </ul>

  {h2("06", "后台运行与提醒")}
  <a name="tray"></a>
  <p style="margin-top:4px;">默认每 5 秒扫描一次，稳定后单轮通常 10–20 毫秒；首轮要为存活进程建立命令行缓存，
     可能几百毫秒到 1 秒，之后不会重复读取。窗口隐藏时不做图表绘制。
     当某受管应用内存超过阈值且 CPU 空闲时，右下角弹出提醒，可直接回收或忽略，
     同一应用在冷却期内不会重复打扰。参数均可在「设置 → 运行 → 告警」调整。</p>
  <p style="color:{dim};">界面里四个常用说法对应（配置文件仍沿用旧字段，行为不变）：<br>{
        threshold_map
    }</p>
  <p style="color:{dim};">想知道时间花在哪：设置 → 运行 →「扫描性能」会拆分枚举进程、读取命令行、
     规则匹配、采集内存、子进程归属、未识别探测与状态汇总的耗时和占比，可一键复制诊断。</p>
  <p style="color:{dim};">Windows 11 会把新图标折叠进任务栏右侧的 {kbd("^")} 区域，
     如果没看到图标，点开折叠区把闪电图标拖到任务栏固定即可。</p>

  {h2("07", "安全与权限")}
  <a name="security"></a>
  <p style="margin-top:4px;">RamC 默认只在本机工作：不联网下载、不上传遥测，也没有云端账户。清理、更新与维护操作遵守以下边界：</p>
  <ul style="margin:6px 0 0 0; padding-left:20px; color:{dim};">
    <li><b style="color:{
        text
    };">权限最小化</b>：日常扫描与 L1 清理不需要管理员权限；仅 L2 系统缓存、安装到 Program Files 或部署机器级企业策略时才需要管理员，程序不常驻系统服务。</li>
    <li><b style="color:{
        text
    };">不结束进程</b>：只回收闲置工作集，不终止进程、不改写应用配置，也不读取对话内容；保护名单、关键系统进程与程序自身始终跳过。</li>
    <li><b style="color:{
        text
    };">清理边界</b>：只清理已启用的清理层级。磁盘清理只扫描六类白名单目录，拒绝目录联接 / 重解析点越界，确认后默认移入回收站，可在回收站还原；未确认不会永久删除。</li>
    <li><b style="color:{
        text
    };">规则包、更新与链接</b>：规则包与离线更新只读取本地文件并校验 SHA-256，可选 RSA-SHA256 签名；未签名或公钥未受信任都会明确提示，不会自动应用。<code>ramc://</code> 只打开本地只读预览，不联网下载，拒绝网络共享与路径穿越。</li>
    <li><b style="color:{
        text
    };">企业策略</b>：策略只读，读取前校验目录属主、ACL 与无重解析点；运行期忽略环境变量改写策略路径；策略不锁定外观、规则与清理记录。</li>
    <li><b style="color:{
        text
    };">本地数据与诊断</b>：配置、历史、趋势、日志与通知保存在本机数据目录（可用 <code>--data-dir</code> 迁移）；诊断包对用户名、家目录与计算机名脱敏且不含密钥，外发前仍建议自行确认内容。</li>
    <li><b style="color:{
        text
    };">发布包签名现状</b>：当前官方发布包未配置 Authenticode 代码签名证书（NotSigned），Windows 可能显示「未知发布者」或 SmartScreen 提示；请先从官方发布页核对 <code>SHA256SUMS.txt</code>，不要绕过系统警告运行来源不明的副本。</li>
  </ul>
  {
        callout(
            '<b style="color:'
            + warning
            + ';">提醒</b> &nbsp; 安全加固不能替代来源判断：只从官方渠道获取安装包，保留系统更新，并以当前 Windows 账户的最小权限使用本程序。'
        )
    }

  {h2("08", "常见问题")}
  <a name="faq"></a>
  <p><b style="color:{text};">Q：清理后内存很快又涨回去？</b><br>
     <span style="color:{
        dim
    };">A：应用仍在活跃使用内存是正常现象。本工具只回收闲置页，不干预进程自身行为；
     真正的浪费来自长时间空闲后仍驻留的工作集，那部分回收后不会立即回来。</span></p>
  <p><b style="color:{text};">Q：为什么某些进程显示「保留」？</b><br>
     <span style="color:{
        dim
    };">A：WebView 宿主、命令解释器等被回收后可能触发界面重载或打断应用任务，
     收益低于风险，因此默认保护。可在清理策略中调整。</span></p>
  <p><b style="color:{text};">Q：后台占用高吗？</b><br>
     <span style="color:{
        dim
    };">A：扫描器对命令行做进程级缓存，进程存活期间只读一次；界面隐藏时停绘图表，
     已识别应用的扫描通常低于 20 毫秒。未识别进程需要额外读取内存，每 30 秒探测一次，
     单次多花约百毫秒，且只在后台线程执行，不会卡住窗口。</span></p>
  <p><b style="color:{text};">Q：第一次扫描为什么比后面慢？</b><br>
     <span style="color:{
        dim
    };">A：首轮要为每个存活进程读取一次命令行并缓存，之后同一进程只复用缓存；
     设置 → 运行 →「扫描性能」能直接看到「读取命令行」这一段的首轮开销。Windows 的进程枚举
     已改用 Toolhelp 快照，创建时间改用 GetProcessTimes，避开 psutil 逐进程打开句柄的冷启动开销。</span></p>
  <p><b style="color:{text};">Q：清理记录在哪里？</b><br>
     <span style="color:{
        dim
    };">A：左侧「记录」页保留最近 120 次清理的时间、范围与释放量，可随时清空；
     右上角能在「时间序 / 按应用」之间切换——后者按累计释放排序，直接回答「谁最费」；
     双击某个应用，时间序会只留下它参与的清理，点「显示全部」还原。</span></p>
  <p><b style="color:{text};">Q：告警卡自己消失了怎么办？</b><br>
     <span style="color:{
        dim
    };">A：鼠标停在卡片上时不会自动收起；停留时长在「设置 → 运行 → 监控与告警」
     里可调（5～120 秒，默认 22 秒）。</span></p>
  <p><b style="color:{text};">Q：规则太多，找不到某一条？</b><br>
     <span style="color:{
        dim
    };">A：「设置 → 规则」顶部有搜索框，按名称、厂商、进程名或命令行关键字过滤，
     <code>Esc</code> 清空；搜索只影响显示，不会改动规则本身。</span></p>
  <p><b style="color:{text};">Q：排序改错了想恢复怎么办？</b><br>
     <span style="color:{
        dim
    };">A：规则表工具栏有「撤销排序」，或让表格获得焦点后按 <code>Ctrl+Z</code>，
     都能一步退回最近一次上移、下移、拖放或 <code>Ctrl+↑/↓</code> 之前的顺序。
     只保留最近一步；增删规则后旧顺序会失效，需要重新调整。</span></p>
  <p><b style="color:{text};">Q：不想被某个应用反复提醒？</b><br>
     <span style="color:{
        dim
    };">A：点告警卡上的「不再提醒」，本次运行期间它不会再弹；需要恢复时用托盘菜单
     「恢复提醒」一次撤销（重启程序也会自动恢复）。</span></p>
  <p><b style="color:{text};">Q：「峰值 ↓」里的数字是哪来的？</b><br>
     <span style="color:{
        dim
    };">A：只记实际观测到的最高工作集；退出时保存，下次启动载入（保留 14 天）。
     本次观测到更高值会覆盖旧值，不会拿当前值反推。</span></p>

  <p><b style="color:{text};">Q：「未识别的大内存进程」是什么？</b><br>
     <span style="color:{dim};">A：没有命中任何应用规则、但工作集超过 400 MB 的进程。
     它可能只是普通大程序，也可能是还没收录的新应用；系统目录、资源管理器与浏览器会被排除。
     列表每 30 秒刷新一次，点「建规则」会带着进程名跳到规则页，确认后就能把它纳入监控。</span></p>

  <p><b style="color:{text};">Q：不想再看到某个未识别进程？</b><br>
     <span style="color:{dim};">A：点该行的「忽略」，默认「仅忽略此路径」，
     同名但装在别处的进程仍会出现；确定整类程序都不用监控时，再选「忽略所有同名进程」。
     忽略名单保存在本地配置里，重启也有效；到「设置 → 运行 → 监控与告警 → 管理…」
     可以按进程名、路径或命令行关键字逐条添加和移除。</span></p>

  <p><b style="color:{text};">Q：规则包和模板有什么区别？ramc:// 链接安全吗？</b><br>
     <span style="color:{dim};">A：模板只带匹配条件，适合随手分享；规则包还带包名称、版本号、
     SHA-256 校验与可选 RSA-SHA256 签名，适合跨机器分发。规则包与 <code>ramc://import?path=…</code>
     链接都只负责「打开只读预览」：先在预览框看包信息、校验结果、签名状态以及每条规则是新增还是跳过，
     点「确认导入」才写入；未签名包会黄色提示且不会自动更新，带签名的包若公钥尚未受信任可勾选
     「信任此发布者公钥」。链接只接受本地绝对路径，不联网下载，也不支持网络共享路径。
     想用链接唤起本程序，到「设置 → 运行」点「注册链接协议」（只写当前用户注册表，无需管理员权限）。</span></p>

  <p><b style="color:{
        text
    };">Q：公司想统一设定扫描间隔 / 告警阈值 / 定时清理，用户还能改吗？</b><br>
     <span style="color:{dim};">A：可以由管理员部署机器级企业策略：把 JSON 放到
     <code>%ProgramData%\\RamC\\policy.json</code>（用 <code>tools\\deploy_policy.ps1 -Source 文件</code>，需要管理员权限），
     或用组策略模板在 <code>HKLM\\SOFTWARE\\Policies\\RamC</code> 下发；优先级是 默认值 &lt; 用户 config.json &lt; policy.json &lt; 组策略。
     受管项会覆盖用户设置，在「设置 → 常规 → 企业策略」里灰显并标注来源，本地修改不会生效，也不会写进用户的 config.json；
     移除策略并重启后恢复用户原来的值。策略文件格式不符或任一项非法会整份忽略并在状态卡说明；
     可用命令行 <code>--export-policy-template</code> 导出模板、<code>--validate-policy</code> 校验、<code>--policy-status</code> 查看生效项。
     策略只允许常规 / 监控与告警 / 清理与定时 / 省内存 / 本地 LLM / 通知分组，不会锁定外观、规则或清理记录。</span></p>

  <p><b style="color:{text};">Q：界面语言在哪里改？支持哪些语言？切换需要重启吗？</b><br>
     <span style="color:{
        dim
    };">A：设置 → 外观 →「界面语言」可选「跟随系统 / 简体中文 / 繁體中文 / English / 日本語」，
     选好后点右侧「应用」立即切换当前界面，无需重启程序；选择本身会保存到配置。「跟随系统」在 Windows 上
     读取用户界面语言（繁体中文 / 日文 / 其他语言回退英文）。
     主窗口、侧栏、标题栏、状态条、托盘菜单、全部业务页面与运行时弹出的对话框都会按当前语言显示，
     并为交互控件补齐无障碍名称；个别尚未接入翻译目录的动态状态会保留原文，不会出现空白。</span></p>

  <p><b style="color:{text};">Q：键盘能完成主要操作吗？焦点在哪里看得见吗？</b><br>
     <span style="color:{
        dim
    };">A：可以。Ctrl+1–6 切换页面（焦点自动落到该页搜索框 / 列表 / 主按钮），F5 / Ctrl+R 重新扫描，
     F1 打开帮助，Ctrl+Tab / Ctrl+Shift+Tab 按侧栏顺序循环切页，Ctrl+F 回到控制台并聚焦搜索框，Ctrl+, 打开设置，
     Ctrl+Shift+M 弹出托盘菜单；侧栏按钮获得焦点后可用上下方向键 / Home / End 切页，帮助详情按 Esc 返回；
     标题栏、侧栏、按钮、输入框、下拉框、滑块、表格获得焦点时显示 2px 主色焦点环；
     自绘的开关支持空格 / 回车，分段控件支持方向键 / Home / End，主题色板支持方向键 / Home / End 直接换色。</span></p>

  <p><b style="color:{text};">Q：模板库、模板文件和 rules.json 有什么区别？</b><br>
     <span style="color:{dim};">A：模板库是内置的常见工具清单，选中后仍会打开编辑框；
     「导出模板 / 导入模板」用于把规则分享给同事，只带匹配条件，导入时生成新 id；
     <code>rules.json</code> 是本机覆盖层，可以按 id 改内置规则，适合高级用户和脚本。</span></p>

  <p><b style="color:{text};">Q：忽略名单能带走吗？</b><br>
     <span style="color:{dim};">A：能。「设置 → 运行 → 管理…」里的「导出… / 导入…」把名单存成 JSON；
     导入只做合并，重复条目自动跳过，不会覆盖现有名单。导入前会先检查路径级条目：
     本机找不到文件的会列出来，可一键「跳过失效条目」（命令行 <code>--skip-stale</code>）。
     <b>路径级条目是本机绝对路径</b>，换机器后多半失效，跨机器分享时建议只留进程名或命令行。</span></p>

  <p><b style="color:{text};">Q：怎么让程序只用一个文件夹存数据（U 盘 / 测试环境）？</b><br>
     <span style="color:{dim};">A：启动时加 <code>--data-dir 路径</code>，或设环境变量
     <code>RAMC_DATA_DIR</code>。设置、规则、历史、峰值、日志都会落到该目录，
     图形界面同样生效；<code>--paths</code> 可以先确认实际落点。
     命令行参数优先于环境变量。</span></p>

  <p><b style="color:{text};">Q：想对比「开了两个 IDE 之后应用多占了多少」，怎么留证据？</b><br>
     <span style="color:{dim};">A：控制台右上角的下载图标会把当前这一屏扫描结果写成 CSV：
     一行一个进程，含工作集 / 私有提交 / CPU / 是否可清理 / 命令行，未运行的应用也留一行。
     文件是 UTF-8 带 BOM，Excel 双击直接打开不乱码；脚本用
     <code>--export-scan 路径</code> 定时落盘即可。开关 IDE 前后各导一次，再用旁边的
     「对比扫描」选这两份文件，就能看到每个应用涨了多少、进程多了几个；
     命令行对应 <code>--compare-scan 之前.csv 之后.csv --min-delta 50</code>。</span></p>

  <p><b style="color:{text};">Q：新建规则时提示「可能重叠」，是什么意思？</b><br>
     <span style="color:{dim};">A：同一进程被两条规则同时匹配时，扫描只取排在前面的那条，
     后面的规则就会永远命中不到。保存前会按进程名、路径关键字、命令行关键字检查包含关系，
     有重叠先提示；确认无误仍可保存，之后用「规则试算」验证真实归属。</span></p>

  <p><b style="color:{text};">Q：记录页的「释放」和「实测」为什么对不上？</b><br>
     <span style="color:{dim};">A：「释放」是清理那一刻系统报告的工作集回收量；
     「实测」是 60 秒后再扫一次、应用 合计真正少了多少。应用 还在跑时，
     系统会把刚清掉的页面重新读回来，于是出现「回弹」。两个数并排看，
     才知道这次清理是真省下了，还是只是把数字搬了个位置。</span></p>

  <p><b style="color:{
        text
    };">Q：控制台的「内存趋势」是什么？为什么会说某个应用「只涨不落」？</b><br>
     <span style="color:{dim};">A：程序每分钟把系统已用内存和各运行中应用的占用记一条到本机
     <code>trend.db</code>（默认保留 14 天，可在设置 → 运行 →「监控与告警」里改保留天数或关掉记录），
     只存在这台电脑上，不上传。趋势卡把最近 1 小时 / 24 小时 / 7 天画成堆叠面积图。
     「只涨不落」是过去 24 小时拟合下来每小时还在涨至少 25 MB、累计涨了 150 MB 以上，
     而且现在仍在最高点附近；「高位未回落」是峰值超过 500 MB、已经过去半小时以上，
     现在仍在峰值的 85% 以上，并且明显比前半天高——在基线附近正常起伏的应用不会被报。
     它只是从数字上看出来的迹象，不等于程序有内存泄漏；关掉记录后已有曲线仍可查看。</span></p>

  <p><b style="color:{text};">Q：「周报 / 月报」在哪打开？里面的数字怎么算？</b><br>
     <span style="color:{
        dim
    };">A：控制台右上角有一个列表图标，点开就是「周报 / 月报」，可切换「本周」
     （周一 00:00 到此刻）与「本月」（1 号 00:00 到此刻），并可导出 HTML / Markdown / PNG，
     全部在本机生成，不联网、不上传。关键口径：「报告释放」是清理那一刻报告的量；
     「60 秒实测回落」只统计做完了 60 秒回读的清理；「有效回落率」= 实测回落 ÷ 这些带回读清理的报告释放；
     「内存·时长（估算）」按趋势库逐分钟看参与应用的工作集是否维持在清理前的 90% 以下，
     回升或缺少采样就停，单次最多算 6 小时，没有数据时显示「—」；
     报告口径：回弹 = 报告 − 实测，是应用重新取页造成的，不是清理失败；
     「定时清理成功率」来自定时清理账本，账本启用之前的时间段会显示没有记录；
     回弹偏高的应用会给出加入「一键优化跳过名单」的建议，并标出是否已采纳。
     报告是按需打开的，不会每周一自动弹窗。</span></p>

  <p><b style="color:{text};">Q：「省内存模式（实验）」是什么？为什么开了内存没变少？</b><br>
     <span style="color:{
        dim
    };">A：它只在 Windows 11 上显示、默认关闭，做的是让后台程序「减少调度机会」——
     打开 EcoQoS 能效调度（CPU 调度降到能效档）、把进程优先级降到「低于正常」、
     把内存页优先级降到 2（正常 5，内存吃紧时优先换出它的页面），把 CPU 与内存页优先权让给前台。
     它不会把内存腾出来（要腾内存请用清理），所以任务管理器里的占用数字通常不变。
     开关在 设置 → 运行 → 清理策略 →「省内存模式（实验）」；在控制台右键某个应用可单独开启或恢复；
     前台窗口所属进程、保护名单与本程序自身始终跳过。关闭总开关、退出程序或下次启动发现残留时，
     程序会把作用过的进程恢复默认调度（按记录的原优先级写回），账本在本机 <code>eco.json</code>。</span></p>

  <p><b style="color:{text};">Q：「本地模型」卡是做什么的？会不会把我的数据发出去？</b><br>
     <span style="color:{
        dim
    };">A：它只访问本机 <code>127.0.0.1</code>，用来看 Ollama / LM Studio / ComfyUI
     当前加载了哪些模型并一键卸载：Ollama 读 <code>/api/ps</code>、卸载走 <code>/api/generate</code>
     （<code>keep_alive: 0</code>）；LM Studio 读 <code>/api/v1/models</code>（旧版自动回退
     <code>/api/v0/models</code>）、卸载走 <code>/api/v1/models/unload</code>；ComfyUI 读
     <code>/system_stats</code>、释放走 <code>/free</code>。主机名写死 <code>127.0.0.1</code>，
     只有端口可改，请求不走系统代理、不跟随任何重定向，也不连接外网；
     端口、单服务开关、总开关与单次超时（默认 0.8 秒）在 设置 → 运行 →「本地模型管理」。
     探测在后台线程执行，只在你打开窗口时刷新（45 秒一次、15 秒节流），收进托盘后零请求；
     某个服务没开或超时只影响它自己的状态显示，不影响扫描、清理和告警。
     勾选「显示 NVIDIA 显存」时会只读调用本机 <code>nvidia-smi</code>，没有 N 卡就自动隐藏。</span></p>

  <p><b style="color:{text};">Q：程序行为不对，怎么把现场发给你？</b><br>
     <span style="color:{dim};">A：设置 → 运行 → 「导出诊断包…」会生成一个 zip：
     里面有环境摘要（版本、路径、扫描耗时）、脱敏后的 config.json 与 rules.json、
     当次扫描 CSV、清理历史、60 秒回读结果、自检结论（<code>doctor.json</code>）、
     趋势摘要与当前嫌疑（<code>trend.json</code>，存在 <code>trend.db</code> 时才写）
     和日志尾部 400 行。
     家目录、用户名、计算机名已替换成占位符，不含密钥，可以直接外发；
     不想开界面时用 <code>--diag-pack D:/diag.zip</code>。</span></p>

  <p><b style="color:{text};">Q：两条规则都能匹配同一个进程，谁生效？</b><br>
     <span style="color:{dim};">A：看规则表的行顺序——同一进程被多条启用规则命中时，只取排在
     最前面的那条，后面的规则等于没命中。想让自己新加的规则优先，选中它点「上移」，
     或直接拖动整行到目标位置；顺序会写回配置并立即重扫。搜索过滤时先清空搜索再拖。
     保存前的冲突提示里，括号前会标出现有规则排在第几条。</span></p>

  <p><b style="color:{text};">Q：清理后底部出现「回读 N 次」是什么意思？</b><br>
     <span style="color:{dim};">A：说明还有 N 次「60 秒后复扫」没结算。显示「等 60 秒」
     时计时器正在走，显示「等待扫描」时复扫已经发起、等结果回来；结算完标签自动消失。
     如果复扫失败、超过 30 秒没返回，或回读结果写盘失败，标签会变成「扫描失败」并出现
     「重试回读」按钮；点一下会重新扫描并补结算，下一次正常扫描也会自动补上。
     不想等可以直接关掉程序，待回读记录会在下次启动前丢弃，不影响已写下的历史。</span></p>

  <p><b style="color:{text};">Q：记录页为什么说我「清了也白清」？</b><br>
     <span style="color:{dim};">A：那是按 60 秒回读累计出来的：同一个应用清理过至少 2 次、
     累计释放超过 300 MB，而实测回落长期不到一半——说明清掉的页面很快又被它读回来了。
     标红只代表这一段时间的规律，不是永久结论；样本变多、回弹降下来后提示会自动消失。
     想清它之前，先看看它是不是正在跑任务。</span></p>

  <p><b style="color:{text};">Q：既不想让「一键优化」清它，又偶尔想手动清怎么办？</b><br>
     <span style="color:{dim};">A：在清理建议右侧点「一键优化跳过」，这个应用就会加入
     设置 → 运行 → 「一键优化跳过名单」；之后「一键优化」不再清它，手动勾选后点
     「清理选中」仍然照常执行。名单里的条目可以点「管理…」按名称搜索并逐条移出，
     也可以在设置页点「全部恢复」。</span></p>

  <p><b style="color:{text};">Q：场景预设和通知中心放在哪里？</b><br>
     <span style="color:{dim};">A：设置 → 运行 →「场景模式与通知中心」可以一键套用均衡 / 会议专注 /
     游戏 / 省电四套行为组合（只改告警冷却、静默、扫描间隔与自动清理避让，不动规则、
     定时时段与保护名单，也不含降频 / 关机等系统级动作）；切回「自定义」只改状态、
     保留当前值。控制台右上角列表图标是通知中心：最近的告警、稍后提醒、场景避让、
     自动回收与定时清理都会留一条，未读角标直接显示条数，最多保留 100 条
     （可在设置里改 20–300 或整体关闭）；记录只存在本机 <code>notifications.json</code>，
     不保存命令行与路径。</span></p>

  <p><b style="color:{text};">Q：规则除了进程名和命令行关键字，还能按什么识别？</b><br>
     <span style="color:{dim};">A：还可以按父进程名（如 cursor.exe 拉起的扩展宿主）、
     发布者（exe 版本资源里的 CompanyName，包含匹配）、命令行通配符（对整条命令行做
     <code>*</code> / <code>?</code> 匹配）与 MCP 服务器标记（<code>@modelcontextprotocol/</code>、
     <code>mcp-server</code>、<code>fastmcp</code> 等）。规则页工具栏新增「建规则向导」：
     选模板或空白 → 填条件 → 用假想进程试算并预检冲突 → 保存；「试算匹配」对话框也支持
     输入父进程名和发布者。发布者只在本机存在带 publishers 的规则时才会读取，并按 exe
     路径缓存，没有这类规则时扫描开销不变。模板库新增 vLLM、llama.cpp、SD WebUI Forge、
     Continue、LiteLLM、LocalAI、Text Generation WebUI、TabbyAPI / TabbyML。</span></p>

  <p><b style="color:{text};">Q：侧栏的「启动项」页能改什么？禁用会不会删掉我的启动项？</b><br>
     <span style="color:{
        dim
    };">A：启动项页只读扫描三类位置：注册表 Run（HKCU、HKLM 64 位与 32 位）、
     当前用户与所有用户的「启动」文件夹、任务计划程序里带登录触发器的任务。
     注册表 Run 项的「禁用 / 恢复」只写系统 <code>StartupApproved</code> 状态，
     与任务管理器里关启动项的机制相同，不删除 Run 值本身；启动文件夹条目的禁用是把文件
     移到数据目录下的 <code>startup_disabled\\</code> 并在 <code>startup.json</code> 里记账，
     原文件保留、可一键恢复；登录任务由系统任务计划程序管理，本页只读展示。
     RamC 自己的自启项仍请在「设置 → 运行 → 开机自启」里统一管理。</span></p>

  <p><b style="color:{text};">Q：「磁盘清理」页会删掉我的文档吗？清理后还能恢复吗？</b><br>
     <span style="color:{
        dim
    };">A：清理扫描不会扫描文档、桌面、下载目录，只扫描六类白名单目录：用户临时文件、
     浏览器缓存、开发工具缓存、崩溃转储、Windows 更新缓存与系统临时文件（年龄阈值默认「全部」即 0 天）；
     白名单根目录、用户目录本身与程序数据目录永远不会进入待清理列表。文件必须早于所选年龄阈值并手动勾选，
     确认后默认移入系统回收站，可在回收站还原；回收站不可用或被占用时默认跳过并列出失败原因，
     只有确认框里显式勾选才会尝试永久删除。大文件与重复文件只读分析会统计下载 / 文档 / 桌面 / 图片 /
     视频 / 音乐目录，但只展示统计，不提供删除入口；计划提醒仅发应用内通知，不会自动删除任何文件。</span></p>

</div>
"""

    # Qt 富文本不会把 line-height 继承给子块元素，段落的行距必须逐段声明，
    # 否则中文两行以上就会贴在一起。
    doc = doc.replace('<p style="', '<p style="line-height:175%; ')
    doc = doc.replace("<p>", '<p style="line-height:175%;">')
    doc = doc.replace("<li>", '<li style="margin:5px 0;">')
    return doc


@dataclass(frozen=True)
class HelpSection:
    """说明页的一张主题卡片 + 对应详情 HTML。"""

    number: str
    title: str
    summary: str
    icon: str
    html: str


_SECTION_ICONS: Tuple[str, ...] = (
    "bolt",
    "layers",
    "droplet",
    "sliders",
    "search",
    "monitor",
    "shield",
    "help",
)
_ZH_META: Tuple[Tuple[str, str], ...] = (
    ("快速上手", "扫描、勾选、清理与快捷键，一分钟跑通主流程。"),
    ("内存分级怎么看", "看懂「私有」与「可回收」，避免误清正在执行的任务。"),
    ("清理层级", "L1 进程级与 L2 系统缓存分别做什么、需要什么权限。"),
    ("外观与字体", "主题、语言、字体、字号、密度与动效，全部即时生效。"),
    ("识别不到我的应用？", "用进程名、命令行、父进程、发布者与模板补一条规则。"),
    ("后台运行与提醒", "自动扫描、托盘常驻、告警避让与定时任务如何配合。"),
    ("安全与权限", "权限、清理边界、更新校验、本地数据与发布包签名现状。"),
    ("常见问题", "回弹、回读、规则冲突、清理边界与本地数据存放。"),
)
_EN_META: Tuple[Tuple[str, str], ...] = (
    ("Quick start", "Scan, select, clean and use keyboard shortcuts in one pass."),
    (
        "Understanding memory levels",
        "Tell Private and Reclaimable apart, so active tasks stay safe.",
    ),
    ("Cleanup tiers", "What L1 process trim and L2 system cache release need."),
    (
        "Appearance, language and fonts",
        "Theme, language, fonts, scale, density and motion apply instantly.",
    ),
    (
        "Rules, unmatched processes and rule packs",
        "Add rules by process, command line, parent, publisher or template.",
    ),
    (
        "Tray, alerts, automation and privacy",
        "How auto scan, tray, alerts, scheduling and privacy work.",
    ),
    (
        "Security and permissions",
        "Least privilege, cleanup boundaries, update checks, local data and signing.",
    ),
    ("FAQ", "Rebound, read-back, rule conflicts, cleanup scope and local data."),
)
_GUIDE_LABELS = {"zh-TW": "快速指南", "ja": "クイックガイド"}
_MANUAL_NOTES = {
    "zh-TW": "以下為完整逐步說明（簡體中文）",
    "ja": "以下は詳しい手順書です（簡体字中国語）",
}


def _split_help_sections(html: str) -> List[str]:
    """把整份手册按 <h2> 切成 8 段正文（不含标题本身）。"""
    matches = list(re.finditer(r"<h2[^>]*>.*?</h2>", html, flags=re.S))
    end_all = html.rfind("</div>")
    if end_all < 0:
        end_all = len(html)
    chunks: List[str] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else end_all
        chunks.append(html[start:end].strip())
    return chunks


def _first_sentence(text: str, limit: int = 88) -> str:
    for sep in ("。", "."):
        if sep in text:
            head = text.split(sep, 1)[0] + sep
            if len(head) <= limit + 16:
                return head
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def build_help_sections(locale: str, tokens: tk.Tokens) -> List[HelpSection]:
    """构建当前语言的 8 个主题卡片（标题 / 简介 / 详情 HTML）。"""
    zh_chunks = _split_help_sections(build_help_html(tokens))
    if locale == "en":
        en_chunks = _split_help_sections(build_help_html_en(tokens))
        chunks = en_chunks or zh_chunks
        meta = _EN_META
        html_chunks = chunks
    elif locale in ("zh-TW", "ja"):
        items = notice_items(locale)
        meta = tuple(
            (items[i][0], _first_sentence(items[i][1])) if i < len(items) else _ZH_META[i]
            for i in range(len(_ZH_META))
        )
        html_chunks = []
        for index in range(len(_ZH_META)):
            body = items[index][1] if index < len(items) else ""
            body_html = (
                f'<div style="border:1px solid {tokens.border}; background:{tokens.surface_alt};'
                f' border-radius:12px; padding:16px 20px; margin:0 0 18px 0;">'
                f'<div style="color:{tokens.accent}; font-size:12px; font-weight:600;">'
                f"{_GUIDE_LABELS.get(locale, '')}</div>"
                f'<p style="margin:6px 0 0 0; font-size:14px; line-height:190%;'
                f' color:{tokens.text};">{body}</p></div>'
            )
            flow = flow_for_section(locale, index)
            flow_html = ""
            if flow is not None:
                steps_html = "".join(
                    f'<li style="margin:5px 0; line-height:180%;"><b>{step.title}</b>：{step.detail}</li>'
                    for step in flow.steps
                )
                flow_html = (
                    f'<div style="margin:0 0 8px 0;">'
                    f'<h3 style="margin:0 0 4px 0; font-size:15px; color:{tokens.text};">{flow.title}</h3>'
                    f'<p style="margin:0 0 6px 0; color:{tokens.text_dim}; font-size:13px;">{flow.summary}</p>'
                    f'<ol style="margin:0; padding-left:20px; color:{tokens.text};">{steps_html}</ol></div>'
                )
            html_chunks.append(body_html + flow_html)
    else:
        meta = _ZH_META
        html_chunks = zh_chunks

    sections: List[HelpSection] = []
    count = min(len(_ZH_META), len(meta) if meta else len(_ZH_META))
    for index in range(count):
        title, summary = meta[index] if index < len(meta) else _ZH_META[index]
        body = html_chunks[index] if index < len(html_chunks) else ""
        detail = f'<div style="font-size:14px; line-height:1.9; color:{tokens.text};">{body}</div>'
        sections.append(
            HelpSection(
                number=f"{index + 1:02d}",
                title=title,
                summary=summary,
                icon=_SECTION_ICONS[index],
                html=detail,
            )
        )
    return sections


def _fit_card_title_font(
    token: tk.Tokens, text: str, width: float, sizes: Sequence[Tuple[int, int]]
):
    """在给定宽度内为卡片标题挑选字号，优先避免英文长单词被从中间拆开。"""
    words = [word for word in text.split() if word]
    for size, weight in sizes:
        font = token.font(size, weight)
        metrics = QFontMetrics(font)
        if not words:
            return font
        longest = max(metrics.horizontalAdvance(word) for word in words)
        if longest <= max(1.0, width):
            return font
    return token.font(*sizes[-1])


class HelpCardStrip(QWidget):
    """八张主题卡片：悬停时把相邻卡片挤开显示简介，点击后放大到全宽。"""

    chosen = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = tk.current()
        self._sections: List[HelpSection] = []
        self._weights: List[float] = []
        self._from: List[float] = []
        self._to: List[float] = []
        self._hover = -1
        self._focus_index = 0
        self._focus_visible = False
        self._selecting = False
        self._pending_index = -1
        self._click_hint = ""
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(token.sp(380))
        self.setAccessibleName("说明主题卡片")
        motion.hub.activityChanged.connect(self._on_activity_changed)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._finish_anim)

    # ---------- 内容与权重 ----------
    def set_content(self, sections: Sequence[HelpSection], click_hint: str) -> None:
        self._anim.stop()
        self._sections = list(sections)
        n = len(self._sections)
        self._weights = [1.0 / n] * n if n else []
        self._from = list(self._weights)
        self._to = list(self._weights)
        self._hover = -1
        self._focus_index = 0
        self._selecting = False
        self._pending_index = -1
        self._click_hint = str(click_hint)
        self.setAccessibleName(self._click_hint or "说明主题卡片")
        self.setAccessibleDescription(" / ".join(section.title for section in self._sections))
        self.update()

    def apply_theme(self) -> None:
        self.setMinimumHeight(tk.current().sp(380))
        self.update()

    def _equal_weights(self) -> List[float]:
        n = len(self._sections)
        return [1.0 / n] * n if n else []

    def _hover_targets(self, index: int) -> List[float]:
        n = len(self._sections)
        if n == 0:
            return []
        if index < 0 or index >= n:
            return self._equal_weights()
        raw = [1.0] * n
        raw[index] = 2.0
        total = sum(raw)
        return [value / total for value in raw]

    def _animate_to(self, target: Sequence[float], ms: int, selecting: bool = False) -> None:
        target_list = list(target)
        self._from = list(self._weights) if self._weights else list(target_list)
        self._to = target_list
        self._selecting = selecting
        dur = motion.duration(ms)
        if dur <= 0 or len(self._from) != len(target_list):
            self._anim.stop()
            self._weights = list(target_list)
            self.update()
            if selecting:
                self._finish_anim()
            return
        self._anim.stop()
        self._anim.setDuration(dur)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_anim(self, value) -> None:
        progress = max(0.0, min(1.0, float(value)))
        self._weights = [
            start + (end - start) * progress
            for start, end in zip(self._from, self._to, strict=False)
        ]
        self.update()

    def _finish_anim(self) -> None:
        if not self._selecting:
            return
        index = self._pending_index
        self._selecting = False
        self._pending_index = -1
        if index >= 0:
            self.chosen.emit(index)

    def _on_activity_changed(self, active: bool) -> None:
        if not active and self._anim.state() == QVariantAnimation.State.Running:
            self._anim.stop()
            self._weights = list(self._to)
            self.update()
            self._finish_anim()

    def reset_to_grid(self, animate: bool = True) -> None:
        self._anim.stop()
        self._selecting = False
        self._pending_index = -1
        self._hover = -1
        target = self._equal_weights()
        if animate:
            self._animate_to(target, 200)
        else:
            self._weights = list(target)
            self._from = list(target)
            self._to = list(target)
            self.update()

    # ---------- 布局与命中 ----------
    def _layout_rects(self, weights: Sequence[float]) -> List[Tuple[int, QRectF]]:
        n = len(weights)
        if n == 0 or self.width() <= 0 or self.height() <= 0:
            return []
        gap = float(tk.current().sp(12))
        visible = [i for i, weight in enumerate(weights) if weight > 0.001]
        if not visible:
            return []
        total = sum(weights[i] for i in visible) or 1.0
        avail = max(0.0, float(self.width()) - gap * (len(visible) - 1))
        x = 0.0
        rects: List[Tuple[int, QRectF]] = []
        for i in visible:
            width = avail * weights[i] / total
            rects.append((i, QRectF(x, 0.0, width, float(self.height()))))
            x += width + gap
        return rects

    def _hit(self, pos) -> int:
        for index, rect in self._layout_rects(self._weights):
            if rect.contains(pos):
                return index
        return -1

    def _choose(self, index: int) -> None:
        if self._selecting or not (0 <= index < len(self._sections)):
            return
        n = len(self._sections)
        target = [0.0] * n
        target[index] = 1.0
        self._pending_index = index
        self._focus_index = index
        self._animate_to(target, 210, selecting=True)

    # ---------- 交互 ----------
    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._selecting:
            index = self._hit(event.position())
            if index != self._hover:
                self._hover = index
                if index >= 0:
                    self._focus_index = index
                self._animate_to(self._hover_targets(index), 210)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if not self._selecting and self._hover != -1:
            self._hover = -1
            self._animate_to(self._equal_weights(), 190)
        super().leaveEvent(event)

    def clear_hover(self) -> None:
        """失焦 / 弹窗抢占 / 切页隐藏时还原卡片网格，避免悬停权重残留。"""
        if not self._selecting and self._hover != -1:
            self._hover = -1
            self._animate_to(self._equal_weights(), 190)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = event.reason() in (
            Qt.TabFocusReason,
            Qt.BacktabFocusReason,
            Qt.ShortcutFocusReason,
        )
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focus_visible = False
        super().focusOutEvent(event)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and not self._selecting:
            self.setFocus()
            index = self._hit(event.position())
            if index >= 0:
                self._hover = index
                self._choose(index)
                event.accept()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        n = len(self._sections)
        if n and event.key() in (Qt.Key_Left, Qt.Key_Right):
            step = -1 if event.key() == Qt.Key_Left else 1
            self._focus_index = max(0, min(n - 1, self._focus_index + step))
            self._hover = self._focus_index
            self._animate_to(self._hover_targets(self._focus_index), 190)
            self.update()
            event.accept()
            return
        if n and event.key() in (Qt.Key_Home, Qt.Key_End):
            self._focus_index = 0 if event.key() == Qt.Key_Home else n - 1
            self._hover = self._focus_index
            self._animate_to(self._hover_targets(self._focus_index), 190)
            self.update()
            event.accept()
            return
        if n and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._choose(self._focus_index)
            event.accept()
            return
        super().keyPressEvent(event)

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._sections:
            return
        token = tk.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        n = len(self._sections)
        gap = float(token.sp(12))
        equal_w = max(1.0, (float(self.width()) - gap * (n - 1)) / n)
        pad = float(token.sp(12))
        radius = float(token.sp(18))

        for index, rect in self._layout_rects(self._weights):
            if rect.width() < 3.0:
                continue
            section = self._sections[index]
            hovered = index == self._hover or (self._selecting and index == self._pending_index)
            grow = rect.width() / equal_w
            expanded = grow > 1.14

            if (hovered or expanded) and not token.flat:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 12 if not token.is_dark else 30))
                painter.drawRoundedRect(rect.adjusted(0, 2.5, 0, 2.5), radius, radius)
                painter.setBrush(QColor(0, 0, 0, 8 if not token.is_dark else 22))
                painter.drawRoundedRect(rect.adjusted(1, 5.0, -1, 5.0), radius, radius)

            if token.flat:
                draw_brush = QBrush(
                    QColor(token.surface_hover if (hovered or expanded) else token.surface_alt)
                )
            else:
                bg = QLinearGradient(0, rect.top(), 0, rect.bottom())
                if hovered or expanded:
                    if token.is_dark:
                        bg.setColorAt(0.0, QColor(tk.mix(token.surface, token.text, 0.11)))
                        bg.setColorAt(1.0, QColor(tk.mix(token.surface, token.text, 0.045)))
                    else:
                        bg.setColorAt(0.0, QColor("#FFFFFF"))
                        bg.setColorAt(1.0, QColor(tk.mix(token.surface, token.surface_alt, 0.35)))
                else:
                    if token.is_dark:
                        bg.setColorAt(0.0, QColor(tk.mix(token.surface_alt, token.surface, 0.35)))
                        bg.setColorAt(1.0, QColor(token.surface_alt))
                    else:
                        bg.setColorAt(0.0, QColor(tk.mix(token.surface_alt, token.surface, 0.45)))
                        bg.setColorAt(1.0, QColor(token.surface_alt))
                draw_brush = QBrush(bg)
            border_color = token.border_strong if (hovered or expanded) else token.border
            painter.setPen(QPen(QColor(border_color), 1.0))
            painter.setBrush(draw_brush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

            painter.save()
            painter.setClipRect(rect.adjusted(1, 1, -1, -1))
            inner_w = max(1.0, rect.width() - pad * 2)
            left = rect.left() + pad

            # 左上角图标胶囊 + 右上角编号
            icon_box = float(token.sp(36))
            icon_rect = QRectF(left, rect.top() + pad, icon_box, icon_box)
            painter.setPen(QPen(QColor(token.border), 1.0))
            painter.setBrush(QColor(tk.mix(token.surface_alt, token.text, 0.07)))
            painter.drawRoundedRect(icon_rect, icon_box / 2, icon_box / 2)
            icon_px = token.sp(17)
            painter.drawPixmap(
                int(round(icon_rect.center().x() - icon_px / 2)),
                int(round(icon_rect.center().y() - icon_px / 2)),
                vector.icon_pixmap(section.icon, token.text, token.sp(17), 1.9),
            )
            painter.setFont(token.font(11, 600, mono=True))
            painter.setPen(QColor(token.text_faint))
            painter.drawText(
                QRectF(
                    rect.right() - pad - float(token.sp(56)),
                    rect.top() + pad,
                    float(token.sp(56)),
                    float(token.sp(18)),
                ),
                int(Qt.AlignRight | Qt.AlignVCenter),
                section.number,
            )

            if expanded:
                title_font = _fit_card_title_font(
                    token, section.title, inner_w, ((15, 700), (14, 700), (13, 700))
                )
                painter.setFont(title_font)
                painter.setPen(QColor(token.text))
                title_top = rect.top() + pad + icon_box + token.sp(16)
                title_rect = QRectF(left, title_top, inner_w, float(token.sp(58)))
                painter.drawText(
                    title_rect,
                    int(Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap),
                    section.title,
                )
                summary_font = token.font(12, 400)
                painter.setFont(summary_font)
                painter.setPen(QColor(token.text_dim))
                summary_top = title_rect.bottom() + token.sp(6)
                summary_bottom = rect.bottom() - pad - token.sp(28)
                summary_rect = QRectF(
                    left, summary_top, inner_w, max(0.0, summary_bottom - summary_top)
                )
                painter.drawText(
                    summary_rect,
                    int(Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap),
                    section.summary,
                )
                painter.setFont(token.font(11, 600))
                painter.setPen(QColor(token.text_faint))
                painter.drawText(
                    QRectF(left, rect.bottom() - pad - token.sp(18), inner_w, token.sp(18)),
                    int(Qt.AlignLeft | Qt.AlignVCenter),
                    self._click_hint,
                )
            else:
                title_font = _fit_card_title_font(
                    token, section.title, inner_w, ((12, 600), (11, 600), (10, 600))
                )
                painter.setFont(title_font)
                painter.setPen(QColor(token.text))
                title_rect = QRectF(left, rect.bottom() - pad - token.sp(66), inner_w, token.sp(66))
                painter.drawText(
                    title_rect,
                    int(Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap),
                    section.title,
                )
            painter.restore()

            if self.hasFocus() and self._focus_visible and index == self._focus_index:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor(token.accent), 1.8))
                painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), radius - 2, radius - 2)


class HelpPage(QWidget):
    def __init__(self, tokens: tk.Tokens, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        token = tokens
        outer = QVBoxLayout(self)
        outer.setContentsMargins(token.sp(26), token.sp(16), token.sp(26), token.sp(14))
        outer.setSpacing(token.sp(16))
        self.header = ConsoleHeader(
            "说明",
            "使用说明与参数含义，随功能更新保持同步",
            icon_name="help",
            status_text="本地说明 · 离线",
            status_tone="paused",
        )
        outer.addWidget(self.header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_glass_scrollbar(scroll, Qt.Vertical)
        outer.addWidget(scroll, 1)
        self.scroll_area = scroll

        content = ConsoleBackdrop()
        body = QVBoxLayout(content)
        body.setContentsMargins(token.sp(2), token.sp(10), token.sp(10), token.sp(14))
        body.setSpacing(token.sp(16))
        scroll.setWidget(content)
        self._build_cards_page(token)
        self._build_detail_page(token)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.cards_page)
        self.stack.addWidget(self.detail_page)
        body.addWidget(self.stack, 1)
        self.stack.setCurrentWidget(self.cards_page)
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self._esc_shortcut.activated.connect(self._escape_detail)

        self._sections: List[HelpSection] = []
        self._detail_index = -1
        self._detail_anim: Optional[QVariantAnimation] = None
        self._detail_effect: Optional[QGraphicsOpacityEffect] = None
        self._load_locale(initial_tokens=token)

    # ---------- 构建 ----------
    def _build_cards_page(self, token: tk.Tokens) -> QWidget:
        holder = QWidget()
        holder.setObjectName("PageHost")
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(token.sp(16))
        outer.addStretch(1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        card = GlassCard(spacing=0, padding=26, tone="plain", hover=False)
        card.setMaximumWidth(token.sp(1120))
        self.card = card
        self.cards_card = card
        pad = token.sp(26)
        card.body.setContentsMargins(pad, pad, pad, pad)
        card.body.setSpacing(token.sp(10))

        top = QHBoxLayout()
        top.setSpacing(token.sp(12))
        self.lbl_cards_title = QLabel("选择一个主题")
        self.lbl_cards_title.setObjectName("CardTitle")
        top.addWidget(self.lbl_cards_title)
        top.addStretch(1)
        self.lbl_cards_hint = QLabel("悬停卡片会挤开相邻主题，点击展开完整说明")
        self.lbl_cards_hint.setObjectName("Hint")
        self.lbl_cards_hint.setWordWrap(True)
        top.addWidget(self.lbl_cards_hint, 0, Qt.AlignRight | Qt.AlignVCenter)
        card.body.addLayout(top)
        card.body.addSpacing(token.sp(4))

        self.strip = HelpCardStrip()
        self.strip.setFixedHeight(token.sp(440))
        self.strip.chosen.connect(self._show_detail)
        card.body.addWidget(self.strip, 1)
        row.addWidget(card, 1)
        outer.addLayout(row)
        guide_row = QHBoxLayout()
        guide_row.setContentsMargins(0, 0, 0, 0)
        self.guide_panel = HelpGuidePanel(token)
        self.guide_panel.setMaximumWidth(token.sp(1120))
        guide_row.addWidget(self.guide_panel, 1)
        outer.addLayout(guide_row)
        outer.addStretch(1)
        self.cards_page = holder
        return holder

    def _build_detail_page(self, token: tk.Tokens) -> QWidget:
        holder = QWidget()
        holder.setObjectName("PageHost")
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        card = GlassCard(spacing=0, padding=28, tone="plain", hover=False)
        card.setMaximumWidth(token.sp(1120))
        self.detail_card = card
        pad = token.sp(28)
        card.body.setContentsMargins(pad, pad, pad, pad)
        card.body.setSpacing(token.sp(12))

        top = QHBoxLayout()
        top.setSpacing(token.sp(10))
        self.btn_back = QPushButton("返回全部主题")
        self.btn_back.setObjectName("ConsoleSecondary")
        self.btn_back.setCursor(Qt.PointingHandCursor)
        self.btn_back.setToolTip(i18n.tr("回到主题卡片总览"))
        self.btn_back.clicked.connect(self._back_to_cards)
        top.addWidget(self.btn_back)
        top.addStretch(1)
        self.lbl_detail_progress = QLabel("")
        self.lbl_detail_progress.setTextFormat(Qt.PlainText)
        self.lbl_detail_progress.setObjectName("Hint")
        top.addWidget(self.lbl_detail_progress)
        card.body.addLayout(top)

        self.lbl_detail_title = QLabel("")
        self.lbl_detail_title.setTextFormat(Qt.PlainText)
        self.lbl_detail_title.setObjectName("PageTitle")
        self.lbl_detail_title.setWordWrap(True)
        card.body.addWidget(self.lbl_detail_title)
        self.lbl_detail_summary = QLabel("")
        self.lbl_detail_summary.setTextFormat(Qt.PlainText)
        self.lbl_detail_summary.setObjectName("PageSub")
        self.lbl_detail_summary.setWordWrap(True)
        card.body.addWidget(self.lbl_detail_summary)
        card.body.addSpacing(token.sp(4))

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.setFrameShape(QFrame.NoFrame)
        self.browser.setObjectName("HelpBrowser")
        self.browser.document().setDocumentMargin(0)
        self.browser.setMinimumHeight(token.sp(460))
        self.browser.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        install_glass_scrollbar(self.browser, Qt.Vertical)
        card.body.addWidget(self.browser, 1)
        row.addWidget(card, 1)
        self.detail_page = holder
        return holder

    # ---------- 语言与主题 ----------
    def _load_locale(
        self,
        preserve_detail: bool = False,
        initial_tokens: Optional[tk.Tokens] = None,
    ) -> None:
        tokens = initial_tokens or tk.current()
        locale = i18n.current_locale()
        self._sections = build_help_sections(locale, tokens)
        self.strip.set_content(self._sections, i18n.tr("点击查看完整说明"))
        self.guide_panel.set_flows(locale, tokens)
        if self._detail_index >= 0 and self._detail_index < len(self._sections):
            self._render_detail(self._detail_index, preserve_scroll=preserve_detail)

    def retranslate_dynamic(self) -> None:
        """语言一键应用后就地刷新卡片标题、简介与当前详情内容。"""
        self.btn_back.setToolTip(i18n.tr("回到主题卡片总览"))
        self._load_locale(preserve_detail=True)

    def _render_detail(self, index: int, preserve_scroll: bool = False) -> None:
        if not (0 <= index < len(self._sections)):
            return
        section = self._sections[index]
        self.lbl_detail_title.setText(section.title)
        self.lbl_detail_summary.setText(section.summary)
        self.lbl_detail_progress.setText(f"{section.number} / {len(self._sections):02d}")
        scroll_value = self.browser.verticalScrollBar().value() if preserve_scroll else 0
        self.browser.setHtml(section.html)
        if preserve_scroll:
            QTimer.singleShot(
                0, self, lambda: self.browser.verticalScrollBar().setValue(scroll_value)
            )
        else:
            self.browser.verticalScrollBar().setValue(0)

    def _show_detail(self, index: int) -> None:
        if not (0 <= index < len(self._sections)):
            return
        self._detail_index = index
        self._render_detail(index, preserve_scroll=False)
        self.stack.setCurrentWidget(self.detail_page)
        # 键盘进入详情后焦点落到「返回全部主题」，Esc 也可直接返回。
        self.btn_back.setFocus(Qt.FocusReason.TabFocusReason)
        dur = motion.duration(190)
        if dur > 0:
            effect = QGraphicsOpacityEffect(self.detail_card)
            effect.setOpacity(0.0)
            self.detail_card.setGraphicsEffect(effect)
            self._detail_effect = effect
            anim = QVariantAnimation(self)
            anim.setDuration(dur)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.valueChanged.connect(lambda value, eff=effect: eff.setOpacity(float(value)))
            anim.finished.connect(self._clear_detail_effect)
            self._detail_anim = anim
            anim.start()
        else:
            self._clear_detail_effect()

    def _clear_detail_effect(self) -> None:
        if self._detail_anim is not None:
            self._detail_anim.stop()
            self._detail_anim = None
        self._detail_effect = None
        if hasattr(self, "detail_card"):
            self.detail_card.setGraphicsEffect(None)  # type: ignore[arg-type]

    def _back_to_cards(self) -> None:
        self._clear_detail_effect()
        self._detail_index = -1
        self.stack.setCurrentWidget(self.cards_page)
        self.strip.reset_to_grid(animate=True)
        self.strip.setFocus(Qt.FocusReason.TabFocusReason)

    def _escape_detail(self) -> None:
        """详情页按 Esc 返回主题总览；已在总览时不做任何事。"""
        if self.stack.currentWidget() is self.detail_page:
            self._back_to_cards()

    # 兼容旧入口：供测试与外部脚本读取整页 HTML
    @staticmethod
    def _html(tokens: tk.Tokens) -> str:
        locale = i18n.current_locale()
        if locale == "en":
            return build_help_html_en(tokens)
        notice = guide_notice(locale, tokens)
        base = build_help_html(tokens)
        return f"{notice}{base}" if notice else base

    def apply_theme(self) -> None:
        tokens = tk.current()
        layout_of(self).setContentsMargins(
            tokens.sp(26), tokens.sp(16), tokens.sp(26), tokens.sp(14)
        )
        layout_of(self).setSpacing(tokens.sp(16))
        self.header.apply_theme()
        if hasattr(self, "card"):
            self.card.setMaximumWidth(tokens.sp(1120))
            self.cards_card.setMaximumWidth(tokens.sp(1120))
            self.detail_card.setMaximumWidth(tokens.sp(1120))
        if hasattr(self, "strip"):
            self.strip.apply_theme()
            self.strip.setFixedHeight(tokens.sp(440))
        if hasattr(self, "guide_panel"):
            self.guide_panel.setMaximumWidth(tokens.sp(1120))
        self._load_locale(preserve_detail=True)
