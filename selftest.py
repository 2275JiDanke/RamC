"""
selftest.py - 环境与核心模块自检

运行：python selftest.py
不执行实际内存清理，只验证依赖、配置、扫描、API 绑定与图标生成是否正常。
"""

from __future__ import annotations

import sys


def main() -> int:
    from app.core.console import ensure_utf8_stdio

    ensure_utf8_stdio()
    print("=" * 56)
    print("RamC 自检")
    print("=" * 56)
    print("Python:", sys.version.split()[0])

    try:
        import PySide6
        from PySide6.QtWidgets import QApplication

        print("[OK] PySide6", getattr(PySide6, "__version__", "已安装"))
        # QPixmap 必须在 QGuiApplication 存在时才能创建，先建应用实例供图标测试使用
        _app = QApplication.instance() or QApplication(sys.argv)
    except Exception as exc:
        print("[FAIL] PySide6 导入失败:", exc)
        return 1

    for module in ("psutil", "PIL"):
        try:
            __import__(module)
            print(f"[OK] {module}")
        except Exception as exc:
            print(f"[FAIL] {module}: {exc}")
            return 1

    try:
        from app.core.config import APP_VERSION, Config

        config = Config()
        print(f"[OK] 配置加载 v{APP_VERSION}，规则 {len(config.rules)} 条，路径 {config.path}")
    except Exception as exc:
        print("[FAIL] 配置模块:", exc)
        return 1

    try:
        from app.core.scanner import AgentScanner

        statuses = AgentScanner(config).scan()
        running = [s for s in statuses if s.running]
        print(f"[OK] Agent 扫描：规则 {len(statuses)}，运行中 {len(running)}")
        for status in running[:5]:
            print(
                f"       - {status.name}: {status.process_count} 进程 / {status.total_memory_mb:.0f} MB"
            )
    except Exception as exc:
        print("[FAIL] Agent 扫描:", exc)
        return 1

    try:
        from app.core.memory import (
            MemorySnapshot,
            empty_process_working_set,
            is_admin,
            prepare_privileges,
        )

        mem = MemorySnapshot.capture()
        print(f"[OK] 内存快照：总计 {mem.total_mb:.0f} MB / 占用 {mem.percent:.1f}% ")
        print(f"[OK] 权限检测：管理员={is_admin()}，L2权限={prepare_privileges()}")
        ok, message = empty_process_working_set(sys.maxsize)  # 不存在的 PID，验证调用链不崩溃
        print(f"[OK] 进程清理 API 可调用（无效PID按预期失败: {message[:40]}）")
    except Exception as exc:
        print("[FAIL] 内存模块:", exc)
        return 1

    try:
        from app.resources.icons import app_icon, tray_icon

        app_icon()
        tray_icon(state="alert")
        print("[OK] 图标生成")
    except Exception as exc:
        print("[FAIL] 图标生成:", exc)
        return 1

    try:
        import os
        import tempfile

        sandbox = os.path.join(tempfile.gettempdir(), "ramc_selftest")
        os.makedirs(sandbox, exist_ok=True)

        from app.core.config.schema import normalize

        dirty = {
            "ui": {"theme_mode": "nightmode", "font_scale": 999, "accent": "red"},
            "monitor": {"scan_interval_sec": "abc"},
        }
        assert normalize(dirty) is True, "normalize 应报告已修正"
        assert dirty["ui"]["theme_mode"] == "light", dirty["ui"]["theme_mode"]
        assert dirty["ui"]["font_scale"] == 160, dirty["ui"]["font_scale"]
        assert dirty["ui"]["accent"] == "#18181B", dirty["ui"]["accent"]
        assert dirty["monitor"]["scan_interval_sec"] == 5, dirty["monitor"]["scan_interval_sec"]

        probe = Config(path=os.path.join(sandbox, "schema.json"))
        probe.set("ui.theme_mode", "nightmode")
        probe.set("monitor.scan_interval_sec", 1)
        assert probe.get("ui.theme_mode") == "light", probe.get("ui.theme_mode")
        assert probe.get("monitor.scan_interval_sec") == 2, probe.get("monitor.scan_interval_sec")
        print("[OK] 配置 schema：非法枚举/越界/脏类型均被夹取到合法值")
    except Exception as exc:
        print("[FAIL] 配置 schema:", exc)
        return 1

    try:
        from app.core.matcher import (
            IGNORED_PROCESS_NAMES,
            classify_process,
            keyword_hit,
            match_reason,
        )
        from app.services.cleanup_service import CleanupService
        from app.services.scan_service import ScanService

        assert "svchost.exe" in IGNORED_PROCESS_NAMES
        assert classify_process("conhost.exe")[0] is False
        assert classify_process("claude.exe")[0] is True
        reason = match_reason({"process_names": ["Claude.exe"]}, "claude.exe", "")
        assert reason and "Claude.exe" in reason, reason
        # 边界匹配：避免 trae 命中 traefik、避免被更长标识符包住
        assert not keyword_hit("c:/tools/traefik.exe", "trae")
        assert keyword_hit("c:/app/trae-cn.exe", "trae")
        assert keyword_hit(r"c:\users\me\.cursor\extensions\x.js", "cursor")
        assert (
            match_reason(
                {"cmdline_keywords": ["workbuddy"], "exclude_keywords": ["python.exe"]},
                "python.exe",
                "python.exe D:/x/.workbuddy/app.py",
            )
            is None
        )
        assert ScanService is not None and CleanupService is not None
        print("[OK] 分层：core.matcher 纯函数与 services 层可独立导入")
    except Exception as exc:
        print("[FAIL] 分层 / 匹配:", exc)
        return 1

    try:
        from app.core.scanner import AgentStatus

        def _running(cpu: float, idle: float) -> AgentStatus:
            return AgentStatus(
                rule_id="x",
                name="X",
                running=True,
                total_memory_mb=900,
                cpu_percent=cpu,
                idle_sec=idle,
            )

        assert _running(0.5, 120).is_redundant(800, 5.0, 60)
        assert not _running(0.5, 10).is_redundant(800, 5.0, 60)  # 空闲不够久
        assert not _running(120.0, 600).is_redundant(800, 5.0, 60)  # CPU 合计不空闲
        assert not _running(0.5, 600).is_redundant(2000, 5.0, 60)  # 内存未达阈值
        print("[OK] 冗余判定：CPU 合计 + 持续空闲 + 内存阈值三个条件")
    except Exception as exc:
        print("[FAIL] 冗余判定:", exc)
        return 1

    try:
        from app.ui import tokens as tk
        from app.ui.theme import build_stylesheet

        tokens = tk.Tokens(config)
        tk.set_current(tokens)
        sheet = build_stylesheet(tokens)
        assert "__SURFACE__" not in sheet and "__F13__" not in sheet, "QSS 占位符未替换干净"
        print(f"[OK] 设计令牌与样式表：{len(sheet) // 1024} KB，占位符已全部替换")
        print(
            f"     深色={tokens.is_dark} 主色={tokens.accent} {tokens.font_ui} / {tokens.font_mono}"
        )

        light_cfg = Config(path=os.path.join(sandbox, "light.json"))
        light_cfg.data["ui"]["theme_mode"] = "light"
        light = tk.Tokens(light_cfg)
        print(
            f"     浅色令牌：bg={light.bg} surface={light.surface} 主色文字={tk.readable_on(light.accent)}"
        )
    except Exception as exc:
        print("[FAIL] 令牌 / 样式表:", exc)
        return 1

    try:
        from app.resources import vector

        missing = [
            name
            for name in ("bolt", "gauge", "history", "sliders", "help", "memory")
            if vector.icon_pixmap(name, "#FFFFFF", 16).isNull()
        ]
        assert not missing, f"缺失图标: {missing}"
        print("[OK] 矢量图标渲染")
    except Exception as exc:
        print("[FAIL] 矢量图标:", exc)
        return 1

    try:
        from app.ui.alert_manager import AlertManager
        from app.ui.tray_controller import TrayController

        tray = TrayController(config)
        tray._build_menu(tk.current())  # 离屏下系统托盘不可用，单独验证菜单构建
        assert tray.act_auto is not None and tray.act_auto.isCheckable()
        tray.retheme()  # 未 setup 时应安全返回
        AlertManager(config).retheme()
        print("[OK] 托盘控制器 / 告警控制器可独立构建")
    except Exception as exc:
        print("[FAIL] 托盘 / 告警控制器:", exc)
        return 1

    try:
        from app.ui.help import build_help_html

        html = build_help_html(tk.current(), APP_VERSION)
        assert "使用指南" in html and "__F13__" not in html and len(html) > 4000, "帮助页内容异常"
        print(f"[OK] 帮助页文案生成：{len(html) // 1024} KB")
    except Exception as exc:
        print("[FAIL] 帮助页:", exc)
        return 1

    try:
        from app.ui.main_window import MainWindow

        window = MainWindow(Config(path=os.path.join(sandbox, "config.json")))
        print("[OK] 主窗口创建成功（含控制台、记录、设置、帮助与托盘初始化）")
        # 走正常退出路径：停扫描 / 清理线程并释放托盘，避免线程结束后向已销毁对象发信号
        window._quit()
        window.close()
    except Exception as exc:
        print("[FAIL] 主窗口模块:", exc)
        return 1

    print("=" * 56)
    print("自检完成：核心模块可用。运行 python main.py 启动程序。")
    print("=" * 56)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
