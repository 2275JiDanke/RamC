"""
RamC - Agent 运行时内存优化工具
入口文件：python main.py

v0.3.0：
  - 代码按 core / services / ui 三层拆分，入口只负责单实例与主题注入；
  - 单实例名不再带版本号，升级后不会和旧版各跑一份。
"""

from __future__ import annotations

import hashlib
import os
import sys
import time

_STARTUP_T0 = time.perf_counter()


def _server_name() -> str:
    """单实例名：带当前用户指纹，便携模式下再叠数据目录指纹。

    为什么名字要按用户 / 数据目录隔离，见 `app/core/single_instance.py` 的模块
    说明。实现搬到 core 是因为 `--scheduled-clean` 也要在创建 Qt 应用之前回答
    「主实例在不在」，那段判断不能只留在入口文件里。
    """
    try:
        from app.core.single_instance import server_name

        return server_name()
    except Exception:  # noqa: BLE001 - 导入链异常时退回最简命名，别让程序起不来
        user = os.environ.get("USERNAME") or os.environ.get("USER") or "default"
        digest = hashlib.sha1(user.encode("utf-8")).hexdigest()[:8]
        return f"RamC_Single_Instance_{digest}"


SERVER_NAME = _server_name()   # 无 `--data-dir` 时的默认名，供外部引用/排查


def _has_flag(argv: list[str], flag: str) -> bool:
    return any(item.lower() == flag for item in argv)


RULEPACK_MESSAGE_PREFIX = "rulepack:"
MAX_INSTANCE_MESSAGE_BYTES = 8192


def _bounded_utf8(text: str, limit: int) -> bytes:
    """按字符边界截断 UTF-8，绝不从多字节字符中间切断（避免对端 decode 崩溃）。"""
    raw = text.encode("utf-8", "replace")
    if len(raw) <= limit:
        return raw
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if len(text[:mid].encode("utf-8", "replace")) <= limit:
            low = mid
        else:
            high = mid - 1
    return text[:low].encode("utf-8", "replace")


def _rule_pack_url(argv: list[str]) -> str:
    """从命令行里取 ramc:// 规则包链接；协议唤起必须只有一个合法参数。"""
    try:
        from app.core.url_protocol import find_import_url, parse_import_url

        raw = [str(item or "").strip() for item in argv[1:]]
        url = find_import_url(raw)
        if not url:
            return ""
        # 系统协议唤起只应携带唯一一条 ramc:// 参数；任何额外参数
        # （例如旧版未加引号的注册命令被拆分注入的 --apply-update）一律拒绝。
        if len(raw) != 1:
            return ""
        _path, error = parse_import_url(url)
        if error:
            return ""
        return url
    except Exception:  # noqa: BLE001 - 解析失败按普通启动处理
        return ""


def _wants_start_hidden(argv: list[str], start_minimized: bool, tray_visible: bool) -> bool:
    """只有「开机自启」且用户勾选了隐藏、托盘可用时才隐藏窗口。

    手动双击快捷方式/脚本一律显示主窗口：早期实现把手动启动也按
    `start_minimized` 隐藏，用户看到的是「点一下没反应，点两下才出来」——
    第二下其实只是唤出了第一下创建的托盘实例。

    `--recover`（唤醒守护 / 系统异常重启拉起）一律静默回托盘：用户根本没点它，
    弹窗口会吓人。托盘不可用时也显示窗口，否则程序会彻底「看不见」。
    """
    if not tray_visible:
        return False
    if _rule_pack_url(argv):
        return False
    if _has_flag(argv, "--recover"):
        return True
    return _has_flag(argv, "--autostart") and bool(start_minimized)


def _instance_message(argv: list[str], start_minimized: bool, tray_visible: bool) -> bytes:
    """已有实例在跑时，本（第二）个实例要发给它的消息。

    - `resume`：唤醒守护拉起的复核，只让已有实例复核托盘并补扫，不弹窗；
    - `autostart`：开机自启的重复实例，已有一个在跑就别打扰；
    - `activate`：用户手动再双击，把窗口唤到最前。

    分开的意义：以前不管怎么启动都发 `activate`，开机卡顿时「自启实例先到、
    手动双击后到」会把隐藏窗口直接弹出来；守护的 `--recover` 也会被误当成
    「用户要开窗口」。
    """
    url = _rule_pack_url(argv)
    if url:
        # ramc:// 只负责打开预览；确认前绝不写规则。
        # 按字符边界截断，UTF-8 多字节字符不会被腰斩。
        return _bounded_utf8(
            RULEPACK_MESSAGE_PREFIX + url, MAX_INSTANCE_MESSAGE_BYTES
        )
    if _has_flag(argv, "--recover"):
        return b"resume"
    if _wants_start_hidden(argv, start_minimized, tray_visible):
        return b"autostart"
    return b"activate"


def _set_windows_app_id() -> None:
    """给进程一个稳定的 AppUserModelID，避免任务栏把源码启动归到 IDLE 分组。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RamC.Desktop")
    except Exception:  # noqa: BLE001 - 旧系统或受限环境设置失败不影响启动
        pass


def _handle_cli(argv: list[str]) -> bool:
    """--version / --scan / --trim 这类调用在创建 Qt 应用之前就答完。

    具体实现在 app/core/cli.py（零 Qt 依赖），这里只做转发：
    返回 True 表示已经处理完，不必再启动界面。
    """
    try:
        from app.core.cli import handle
    except Exception as exc:  # noqa: BLE001 - 导入链坏了也要给出可读原因
        print(f"命令模块加载失败：{exc}")
        return True
    code = handle(argv)
    if code is None:
        return False
    sys.exit(code)


def _is_primary_instance(name: str, message: bytes = b"activate") -> bool:
    """尝试连接已存在的实例并完成认证握手；认证成功后说明本进程是第二个实例。

    消息语义见 `_instance_message`。连接失败 / 对端拿不出合法 ACK（伪造管道、
    旧版残留管道）时返回 True，让本进程按主实例继续启动，而不是被假管道挡住。
    """
    try:
        from app.core.single_instance import send_to_primary

        return not send_to_primary(name, message)
    except Exception:  # noqa: BLE001 - 单实例模块异常不阻断启动
        return True


def main() -> None:
    from app.core.console import ensure_utf8_stdio

    ensure_utf8_stdio()
    if _handle_cli(sys.argv):
        return

    from app.log import get_logger, install_excepthook, setup_logging

    # 必须最先初始化：windowed 打包模式下 sys.stdout 为 None，print 会被静默丢弃
    setup_logging()
    install_excepthook()
    logger = get_logger("main")
    _set_windows_app_id()

    from app import session

    # 唤醒守护拉起的 --recover：若上次是用户主动退出（托盘退出 / 关窗退出 /
    # 重启切换），就静默退出，绝不复活用户刚关掉的程序
    is_recover = _has_flag(sys.argv, "--recover")
    if is_recover and session.user_quit_marked():
        logger.info("唤醒守护请求恢复，但上次是用户主动退出：保持退出，不复活。")
        return

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon

    from app.core import autostart, stability, watchdog
    from app.core.config import APP_NAME, APP_VERSION, Config
    from app.ui import tokens as tk
    from app.ui.main_window import MainWindow
    from app.ui.theme import build_stylesheet

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    # 不设置 ApplicationDisplayName：Windows 上 Qt 会自动把它拼到窗口标题后面，
    # 导致标题栏显示成「RamC · v0.2.0 - RamC」。
    app.setQuitOnLastWindowClosed(False)
    # Fusion 样式对 QSS 的支持最完整，避免系统原生样式覆盖圆角与配色
    app.setStyle("Fusion")

    # 先按配置注入主题，窗口创建时即是最终观感
    config = Config()
    # 界面语言：在构造任何窗口前解析一次，静态文案与无障碍兜底都按当前语言输出
    from app.core import i18n as _i18n
    from app.ui.accessibility import install_ui_support as _install_ui_support

    _lang = _i18n.set_language(config.get("ui.language", "system"))
    _install_ui_support(app)
    frozen = bool(getattr(sys, "frozen", False))
    logger.info(
        "启动 %s v%s（%s，参数：%s，语言：%s）",
        APP_NAME,
        APP_VERSION,
        "打包版" if frozen else "源码",
        " ".join(sys.argv[1:]) or "无",
        _lang,
    )
    # 开机自启自愈：升级后 exe 路径变了（旧 release 目录被删）会把 Run 项改回当前 exe；
    # 之前被任务管理器禁用过的话，顺手清掉 StartupApproved 里的禁用标记
    startup_enabled = bool(config.get("general.run_at_startup", False))
    startup_notice = ""
    try:
        healed = autostart.sync_autostart(startup_enabled)
        if healed:
            logger.info("开机自启自愈：%s", healed)
            if "禁用" in healed:
                startup_notice = "已自动恢复被系统禁用的开机自启（可在「设置 → 常规」查看状态）"
    except Exception as exc:  # noqa: BLE001 - 自愈失败不能阻断启动
        logger.warning("开机自启自愈失败：%s", exc)
    # 唤醒守护（任务计划）与「开机自动启动」开关绑定：睡眠/待机恢复后若进程
    # 已被系统结束，由它拉起 `<exe> --recover` 静默回到托盘
    try:
        wd = watchdog.sync(startup_enabled)
        if wd:
            logger.info("唤醒守护：%s", wd)
        elif startup_enabled and not watchdog.current_exe():
            logger.info("唤醒守护：源码运行不登记任务（仅打包版生效）")
    except Exception as exc:  # noqa: BLE001
        logger.warning("唤醒守护同步失败：%s", exc)
    # 定时清理兜底（v0.49.0）：把「每天几点清」同步成系统计划任务，程序不在也能跑。
    # 只有用户显式打开 cleanup.schedule_task_backup 才登记；关掉即删除，不留隐形任务。
    try:
        from app.core import schedule_task

        st = schedule_task.sync(
            bool(config.get("cleanup.schedule_task_backup", False)),
            list(config.get("cleanup.schedule_times", ["09:00"]) or []),
            bool(config.get("cleanup.schedule_weekdays_only", False)),
            schedule_enabled=bool(config.get("cleanup.schedule_enabled", False)),
        )
        if st:
            logger.info("定时清理计划任务：%s", st)
    except Exception as exc:  # noqa: BLE001 - 同步失败不能阻断启动
        logger.warning("定时清理计划任务同步失败：%s", exc)
    # 进程异常终止后由系统 shell 自动拉起（--recover，同样静默回托盘）
    try:
        if autostart.register_restart():
            logger.info("已向系统登记异常退出自动重启（--recover）")
    except Exception as exc:  # noqa: BLE001
        logger.warning("登记异常重启失败：%s", exc)

    tokens = tk.Tokens(config)
    tk.set_current(tokens)
    app.setFont(tokens.font(13, 400))
    app.setStyleSheet(build_stylesheet(tokens))

    # ---- 单实例：已有实例则把意图发给它后退出 ----
    server_name = _server_name()
    start_minimized = bool(config.get("general.start_minimized", False))
    tray_available = QSystemTrayIcon.isSystemTrayAvailable()
    message = _instance_message(sys.argv, start_minimized, tray_available)
    if not _is_primary_instance(server_name, message):
        if message == b"activate":
            logger.info("RamC 已在运行，已唤出已有窗口。")
        else:
            logger.info(
                "RamC 已在运行，已转发 %s（不弹窗）",
                message.decode("utf-8", "replace"),
            )
        sys.exit(0)
    # 只有确认是主实例后才清掉上次的「用户主动退出」标记：第二实例（开机自启 /
    # 守护拉起 / 重复双击）绝不能抹掉它，否则后续 --recover 会误复活程序。
    session.clear_user_quit()
    server = QLocalServer()
    QLocalServer.removeServer(server_name)
    if not server.listen(server_name):
        # 端口被占但连接又失败：多半是上次异常退出留下的僵尸管道，
        # 不阻断启动，只是这一轮没有单实例保护。
        logger.warning("单实例监听失败（%s）：%s", server_name, server.errorString())

    # 会话标记只在主实例写；第二个实例只负责转发意图后退出，不能覆盖上一份崩溃线索
    stale = session.take_stale()
    session.begin(APP_VERSION)
    app.aboutToQuit.connect(session.end)

    boot_delay = 0
    if _has_flag(sys.argv, "--autostart"):
        try:
            boot_delay = max(0, int(config.get("monitor.start_delay_seconds", 0) or 0))
        except Exception:  # noqa: BLE001 - 配置坏了就不延迟，别挡着启动
            boot_delay = 0

    construct_t0 = time.perf_counter()
    window = MainWindow(
        config,
        crash_info=stale,
        startup_notice=startup_notice,
        boot_delay_s=boot_delay,
    )
    construct_ms = (time.perf_counter() - construct_t0) * 1000.0
    window.attach_server(server, server_name)

    from app.core.single_instance import authenticate_connection, instance_token

    instance_auth_token = instance_token()

    def _on_new_connection() -> None:
        """单实例管道有连接进来：认证通过后读出第二实例发来的意图再分发。"""
        socket = server.nextPendingConnection()
        if socket is None:
            return
        payload = b""
        authenticated = False
        try:
            authenticated = authenticate_connection(socket, instance_auth_token, 300)
            if not authenticated:
                # 不记录对端原文，避免伪造客户端往日志里塞内容
                logger.warning("单实例连接认证失败，已忽略")
            elif socket.bytesAvailable() > 0 or socket.waitForReadyRead(300):
                payload = bytes(
                    socket.read(MAX_INSTANCE_MESSAGE_BYTES + 1).data()
                ).strip()
                if len(payload) > MAX_INSTANCE_MESSAGE_BYTES:
                    payload = payload[:MAX_INSTANCE_MESSAGE_BYTES]
        except Exception as exc:  # noqa: BLE001 - 读失败按空消息处理（未知消息不再弹窗）
            logger.warning("读取第二实例消息失败：%s", exc)
        socket.disconnectFromServer()
        socket.deleteLater()
        if authenticated:
            window.on_instance_message(payload)

    server.newConnection.connect(_on_new_connection)

    def _announce_recover() -> None:
        # 被守护拉回来的：告诉用户一声「我回来了」，说明为什么会出现
        window.tray_controller.notify(
            APP_NAME,
            "睡眠或异常退出后程序曾被系统关闭，现已自动恢复到托盘",
        )

    def _recover_after_wait() -> None:
        """--recover 启动时托盘还不可用：等过 2.5 秒再试一次；仍不行就显示窗口。"""
        if window.tray_controller.ensure_visible():
            window.hide()
            window.prepare_hidden_residency()
            logger.info("唤醒守护恢复：重试托盘成功，已静默回到托盘")
            _announce_recover()
        else:
            # 例如资源管理器卡死：宁可显示窗口，也别做一个谁也看不见的隐形进程
            logger.warning("唤醒守护恢复：托盘仍不可用，改为显示主窗口")
            window.show()

    tray_visible = window.tray_controller.is_visible()
    open_url = _rule_pack_url(sys.argv)
    launch_mode = "visible"
    if open_url:
        launch_mode = "rulepack"
        window.show()
        QTimer.singleShot(
            0, window, lambda target=open_url: window.open_rule_pack_url(target)
        )
    elif is_recover:
        launch_mode = "recover"
        if tray_visible:
            window.hide()
            window.prepare_hidden_residency()
            QTimer.singleShot(1500, window, _announce_recover)
        else:
            logger.info(
                "唤醒守护拉起的实例暂时没有托盘图标（系统托盘可用=%s，托盘对象=%s），"
                "2.5 秒后复核",
                QSystemTrayIcon.isSystemTrayAvailable(),
                window.tray_controller.tray is not None,
            )
            QTimer.singleShot(2500, window, _recover_after_wait)
    elif _wants_start_hidden(sys.argv, start_minimized, tray_visible):
        launch_mode = "tray"
        window.hide()
        window.prepare_hidden_residency()
        QTimer.singleShot(700, window, window.notify_startup)
    else:
        window.show()

    def _record_startup_metrics() -> None:
        """AP93：事件循环开始后记录一次首屏构造 / 总耗时（本地文件 + 日志）。"""
        total_ms = (time.perf_counter() - _STARTUP_T0) * 1000.0
        saved = stability.record_startup(
            total_ms, construct_ms, mode=launch_mode, version=APP_VERSION
        )
        logger.info(
            "首屏就绪：构造 %.0f ms，总耗时 %.0f ms（模式：%s，耗时记录%s）",
            construct_ms,
            total_ms,
            launch_mode,
            "已保存" if saved else "保存失败",
        )

    QTimer.singleShot(0, window, _record_startup_metrics)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
