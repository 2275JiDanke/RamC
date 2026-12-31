"""AP36（v0.55.0）：场景预设、通知中心、规则识别增强、向导与模板扩充。"""

from __future__ import annotations

import os
from pathlib import Path

from app.core import scene_presets
from app.core.config import Config
from app.core.file_version import clear_cache, read_company_name
from app.core.matcher import first_match, is_mcp_cmdline, match_reason
from app.core.notifications import (
    KIND_ALERT,
    LEVEL_WARN,
    NotificationStore,
    describe_time,
)
from app.core.rule_check import check_process
from app.core.rule_conflict import find_conflicts
from app.core.rule_template_io import export_rules, load_rules, prepare_import
from app.core.rule_templates import TEMPLATES, get_template


# ---------- 通知中心核心 ----------
def test_notification_add_order_unread_and_persist(tmp_path):
    path = tmp_path / "notifications.json"
    store = NotificationStore(path)
    assert store.unread_count() == 0
    first = store.add(KIND_ALERT, "第一条", "正文一", LEVEL_WARN, rule_id="r1", ts=100.0)
    second = store.add("clean", "第二条", ts=200.0)
    assert first is not None and second is not None
    assert [item.title for item in store.items] == ["第二条", "第一条"]
    assert store.unread_count() == 2
    assert path.exists()

    reloaded = NotificationStore(path)
    assert [item.title for item in reloaded.items] == ["第二条", "第一条"]
    assert reloaded.unread_count() == 2
    assert reloaded.items[0].kind == "clean"
    assert reloaded.items[1].rule_id == "r1"

    assert reloaded.mark_read(second.id) is True
    assert reloaded.unread_count() == 1
    assert reloaded.mark_all_read() == 1
    assert reloaded.unread_count() == 0
    assert reloaded.mark_all_read() == 0

    reloaded.clear()
    assert reloaded.items == []
    assert NotificationStore(path).items == []


def test_notification_ignores_empty_title_and_corrupt_file(tmp_path):
    path = tmp_path / "notifications.json"
    store = NotificationStore(path)
    assert store.add("alert", "   ") is None
    path.write_text("{bad json", encoding="utf-8")
    assert store.load() == []
    assert store.unread_count() == 0
    path.write_text('{"items": "not-a-list"}', encoding="utf-8")
    assert store.load() == []
    path.write_text('[{"id": "x", "title": "旧格式条目", "ts": 10}]', encoding="utf-8")
    items = store.load()
    assert len(items) == 1 and items[0].title == "旧格式条目"


def test_notification_truncates_to_max_items(tmp_path):
    store = NotificationStore(tmp_path / "n.json", max_items=10)
    for i in range(14):
        store.add("system", f"通知 {i}", ts=float(i + 1))
    assert len(store.items) == 10
    assert store.items[0].title == "通知 13"
    assert store.max_items >= 10


def test_describe_time_buckets():
    now = 1_000_000.0
    assert describe_time(0) == "未知时间"
    assert describe_time(now - 10, now) == "刚刚"
    assert describe_time(now - 120, now) == "2 分钟前"
    assert describe_time(now - 7200, now) == "2 小时前"
    assert describe_time(now - 3 * 86400, now) == "3 天前"


# ---------- 场景模式预设 ----------
def test_scene_presets_are_complete_and_apply(tmp_path):
    config = Config(str(tmp_path / "config.json"))
    assert scene_presets.PRESET_ORDER[-1] == scene_presets.CUSTOM_KEY
    assert {item.key for item in scene_presets.PRESETS} == {"balanced", "focus", "gaming", "saver"}
    for preset in scene_presets.PRESETS:
        assert preset.name and preset.summary and preset.values

    ok, message = scene_presets.apply_preset(config, "focus")
    assert ok and "会议 / 专注" in message
    assert config.get("scene.preset") == "focus"
    assert config.get("monitor.silent_mode") is True
    assert config.get("monitor.scan_interval_sec") == 10
    assert config.get("monitor.alert_cooldown_sec") == 300
    assert config.get("cleanup.pause_on_meeting") is True
    assert scene_presets.preset_for_config(config) == "focus"

    ok, message = scene_presets.apply_preset(config, "custom")
    assert ok and "自定义" in message
    assert config.get("scene.preset") == "custom"
    assert config.get("monitor.silent_mode") is True, "切回自定义不改当前值"


def test_scene_preset_unknown_and_rollback(tmp_path, monkeypatch):
    config = Config(str(tmp_path / "config.json"))
    assert scene_presets.apply_preset(config, "none")[0] is False
    config.set("monitor.scan_interval_sec", 7)
    monkeypatch.setattr(config, "save", lambda: False)
    ok, message = scene_presets.apply_preset(config, "gaming")
    assert ok is False and "失败" in message
    assert config.get("monitor.scan_interval_sec") == 7


# ---------- 规则识别增强 ----------
def test_matcher_parent_and_publisher_channels():
    rule = {
        "id": "r",
        "name": "R",
        "parent_names": ["cursor.exe"],
        "publishers": ["Microsoft"],
    }
    assert (
        match_reason(rule, "python.exe", "", parent_name_lower="cursor.exe") == "父进程 cursor.exe"
    )
    assert "父进程" in (match_reason(rule, "python.exe", "", parent_name_lower="cursor") or "")
    assert match_reason(rule, "python.exe", "", parent_name_lower="code.exe") is None
    assert "发布者" in (match_reason(rule, "app.exe", "", publisher="Microsoft Corporation") or "")
    assert match_reason(rule, "app.exe", "", publisher="Acme Ltd") is None


def test_matcher_mcp_and_patterns_and_exclude_priority():
    mcp_rule = {"id": "m", "name": "MCP", "mcp": True}
    assert (
        match_reason(mcp_rule, "node.exe", "node c:/npm/@modelcontextprotocol/server-filesystem")
        == "MCP 服务器命令行"
    )
    assert match_reason(mcp_rule, "python.exe", "python -m mcp_server") == "MCP 服务器命令行"
    assert match_reason(mcp_rule, "node.exe", "node c:/work/my-script.js") is None
    assert match_reason(mcp_rule, "node.exe", "") is None
    assert is_mcp_cmdline("npx fastmcp run")

    pattern_rule = {
        "id": "p",
        "name": "P",
        "cmdline_patterns": ["*mcp-server*", "*webui-forge*launch.py*"],
        "exclude_keywords": ["--help"],
    }
    assert (
        match_reason(pattern_rule, "node.exe", "node c:/bin/mcp-server/index.js")
        == "通配符 *mcp-server*"
    )
    assert match_reason(pattern_rule, "node.exe", "node c:/bin/mcp-server/index.js --help") is None
    # 通配符按整条命令行匹配：缺前导 * 时前部多出内容就不命中
    strict = {"id": "s", "name": "S", "cmdline_patterns": ["mcp-server*"]}
    assert match_reason(strict, "node.exe", "node mcp-server") is None
    assert match_reason(strict, "node.exe", "mcp-server --stdio") is not None

    # 只有通配符没有 cmdline_keywords 时不再提前返回 None
    assert (
        match_reason(
            {"id": "x", "name": "X", "cmdline_patterns": ["*forge*"]},
            "python.exe",
            "python launch.py --forge",
        )
        is not None
    )


def test_rule_check_passes_parent_and_publisher():
    rules = [
        {"id": "p", "name": "扩展宿主", "parent_names": ["code.exe"]},
        {"id": "pub", "name": "微软工具", "publishers": ["microsoft"]},
    ]
    result = check_process(rules, "node.exe", "", parent_name="code.exe")
    assert result.hit and result.rule_id == "p" and "父进程" in result.reason
    result = check_process(rules, "tool.exe", "", publisher="Microsoft Corporation")
    assert result.hit and result.rule_id == "pub" and "发布者" in result.reason
    assert not check_process(rules, "tool.exe", "", publisher="Other").hit


def test_read_company_name_handles_real_and_invalid_paths():
    clear_cache()
    assert read_company_name("") == ""
    assert read_company_name("not-an-exe") == ""
    assert read_company_name(r"C:\Windows\System32\definitely_missing_xyz.exe") == ""
    if os.name == "nt":
        notepad = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "notepad.exe"
        if notepad.exists():
            name = read_company_name(str(notepad))
            assert name == "" or "microsoft" in name.lower()


def test_rules_store_normalizes_new_fields(tmp_path):
    store_file = tmp_path / "rules.json"
    store_file.write_text(
        '{"rules": [{"id": "x", "parent_names": "cursor.exe", "publishers": ["Acme"],'
        ' "cmdline_patterns": ["*foo*"], "mcp": 1}]}',
        encoding="utf-8",
    )
    from app.core.config import rules_store

    rules, error = rules_store.load(store_file)
    assert error == ""
    rule = rules[0]
    assert rule["parent_names"] == ["cursor.exe"]
    assert rule["publishers"] == ["Acme"]
    assert rule["cmdline_patterns"] == ["*foo*"]
    assert rule["mcp"] is True


def test_template_io_roundtrip_new_fields_and_mcp_only(tmp_path):
    rules = [
        {
            "id": "m",
            "name": "MCP",
            "vendor": "自定义",
            "mcp": True,
            "parent_names": ["code.exe"],
            "publishers": ["Acme"],
            "cmdline_patterns": ["*mcp*"],
            "cmdline_keywords": [],
            "exclude_keywords": [],
            "process_names": [],
            "exe_keywords": [],
            "include_children": True,
        }
    ]
    path = tmp_path / "t.json"
    out, error = export_rules(rules, path)
    assert out is not None and error == ""
    loaded, error = load_rules(path)
    assert error == "" and len(loaded) == 1
    assert loaded[0]["mcp"] is True
    assert loaded[0]["parent_names"] == ["code.exe"]
    assert loaded[0]["cmdline_patterns"] == ["*mcp*"]
    fresh, skipped = prepare_import([], loaded)
    assert len(fresh) == 1 and skipped == 0
    fresh2, skipped2 = prepare_import(rules, loaded)
    assert fresh2 == [] and skipped2 == 1


def test_conflict_detection_new_channels():
    candidate = {
        "id": "new",
        "name": "新",
        "parent_names": ["code.exe"],
        "publishers": ["Acme"],
        "cmdline_patterns": ["*mcp*"],
        "mcp": True,
    }
    existing = {
        "id": "old",
        "name": "旧",
        "parent_names": ["code.exe"],
        "publishers": ["Acme"],
        "cmdline_patterns": ["*mcp*"],
        "mcp": True,
    }
    kinds = {item.kind for item in find_conflicts(candidate, [existing])}
    assert {"父进程重叠", "发布者重叠", "命令行通配符重叠", "MCP 通道重叠"} <= kinds


# ---------- 模板扩充 ----------
def test_new_templates_exist_and_match_typical_cmdlines():
    for tpl_id in (
        "tpl-vllm",
        "tpl-llama-cpp",
        "tpl-sd-webui-forge",
        "tpl-continue",
        "tpl-litellm",
        "tpl-localai",
        "tpl-text-generation-webui",
        "tpl-tabbyapi",
    ):
        assert get_template(tpl_id) is not None
    assert len(TEMPLATES) >= 22

    cases = [
        ("tpl-vllm", "python.exe", "python -m vllm.entrypoints.openai.api_server --model qwen", ""),
        ("tpl-llama-cpp", "llama-server.exe", "llama-server.exe -m model.gguf", ""),
        (
            "tpl-sd-webui-forge",
            "python.exe",
            "python launch.py --forge --xformers",
            "d:/stable-diffusion-webui-forge/venv/python.exe",
        ),
        (
            "tpl-continue",
            "node.exe",
            "node c:/vscode/extensions/continue.continue/dist/extension.js",
            "",
        ),
        ("tpl-litellm", "python.exe", "python -m litellm --port 4000", ""),
        ("tpl-localai", "local-ai.exe", "", ""),
        (
            "tpl-text-generation-webui",
            "python.exe",
            "python server.py --model x",
            "d:/text-generation-webui/python.exe",
        ),
        ("tpl-tabbyapi", "python.exe", "python -m tabbyapi", ""),
    ]
    for tpl_id, proc, cmd, exe in cases:
        rule = get_template(tpl_id).to_rule()
        rule["id"] = tpl_id
        hit, reason = first_match([rule], proc, cmd, exe)
        assert hit is rule, (tpl_id, proc, cmd, exe, reason)

    vllm = get_template("tpl-vllm").to_rule()
    hit, _ = first_match([vllm], "python.exe", "python c:/work/train.py", "")
    assert hit is None, "普通 python 脚本不能被 vLLM 模板收走"


# ---------- 界面：通知中心 / 场景卡 / 向导 ----------
def test_notification_center_dialog_marks_read(qtbot, tmp_path):
    from app.ui.notifications_dialog import NotificationCenterDialog

    store = NotificationStore(tmp_path / "n.json")
    store.add(KIND_ALERT, "超过限值", "当前占用 900 MB", LEVEL_WARN)
    store.add("clean", "一键优化完成")
    dialog = NotificationCenterDialog(store)
    qtbot.addWidget(dialog)
    assert "2" in dialog.lbl_summary.text()
    assert store.unread_count() == 0, "打开通知中心后自动标为已读"
    dialog._clear()
    assert store.items == []
    dialog.close()


def test_rule_wizard_flow_and_preview(qtbot):
    from app.ui.rule_wizard import RuleWizardDialog

    rules = [{"id": "old", "name": "旧规则", "process_names": ["old.exe"], "enabled": True}]
    dialog = RuleWizardDialog(rules)
    qtbot.addWidget(dialog)
    assert dialog.stack.currentIndex() == 0

    dialog.list_start.setCurrentRow(1)  # 第一个模板 Ollama
    dialog._go_next()
    assert dialog.stack.currentIndex() == 1
    assert "Ollama" in dialog.edt_name.text()
    assert dialog.edt_names.text()

    dialog._go_next()
    assert dialog.stack.currentIndex() == 2
    dialog.edt_test_name.setText("ollama app.exe")
    dialog._refresh_verify()
    assert "命中" in dialog.lbl_preview.text()
    assert "没有发现" in dialog.lbl_conflicts.text()
    values = dialog.values()
    assert "ollama app.exe" in values["process_names"]
    dialog._go_back()
    assert dialog.stack.currentIndex() == 1
    dialog.close()


def test_rule_wizard_requires_condition(qtbot):
    from app.ui.rule_wizard import RuleWizardDialog

    dialog = RuleWizardDialog([])
    qtbot.addWidget(dialog)
    dialog._go_next()  # 空白 → 条件页
    dialog.edt_name.setText("空规则")
    dialog._go_next()  # 没有任何条件，应停留并提示
    assert dialog.stack.currentIndex() == 1
    assert dialog.lbl_error.isVisible() or dialog.lbl_error.text()
    dialog.close()


def test_main_window_notifications_and_scene_preset(main_window, qtbot):
    window = main_window
    assert window.config.get("scene.notifications_enabled") is True

    window._notify(KIND_ALERT, "测试通知", "正文", LEVEL_WARN, "r1")
    assert window.notification_store.unread_count() == 1
    assert window.dashboard.lbl_notify_badge.text() == "1"
    assert not window.dashboard.lbl_notify_badge.isHidden()

    window.config.set("scene.notifications_enabled", False)
    window._notify("clean", "不应记录")
    assert window.notification_store.unread_count() == 1
    window.config.set("scene.notifications_enabled", True)

    page = window.settings_page
    page._on_scene_preset_changed(1)  # 会议 / 专注
    assert window.config.get("scene.preset") == "focus"
    assert window.config.get("monitor.silent_mode") is True
    assert "会议 / 专注" in page.lbl_scene_preset.text()
    page._on_scene_preset_changed(4)  # 自定义
    assert window.config.get("scene.preset") == "custom"
    assert "自定义" in page.lbl_scene_preset.text()
