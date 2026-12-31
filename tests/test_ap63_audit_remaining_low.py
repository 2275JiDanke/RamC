"""AP63：审计报告中剩余已确认低危安全项回归测试。

- F-f86607bc0d：单实例 IPC 消息限长、未知消息不落原文、不默认唤出窗口；
- F-ee0606a2ba：PE 版本资源字符串读取受缓冲区与 value_len 双重约束；
- F-0cd966853a：规则包孤立代理项 / 深层嵌套不会抛出未处理异常；
- F-bc82ea6bf9：规则包读取有文件大小上限；
- F-a23cd4a3d3：扫描对比 CSV 的 inf / nan / 溢出值归零；
- F-57c517c2f8：备份校验与恢复共用同一次 zip 打开，消除 TOCTOU 窗口。
"""

from __future__ import annotations

import ctypes
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import app.ui.main_window as main_window_module
from app.core import backup, file_version, scan_diff, url_protocol
from app.core import rule_pack as rp

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. 单实例 IPC 消息（F-f86607bc0d）
# ---------------------------------------------------------------------------
def test_instance_message_ignores_unknown_and_logs_no_raw_payload(
    main_window, monkeypatch, tmp_path: Path
) -> None:
    window = main_window
    calls: list[object] = []
    logs: list[str] = []
    monkeypatch.setattr(window, "show_and_activate", lambda: calls.append("show"))
    monkeypatch.setattr(
        window,
        "open_rule_pack_url",
        lambda url: calls.append(("url", url)),
    )
    fake_logger = SimpleNamespace(
        info=lambda *a, **k: logs.append(" ".join(str(x) for x in a)),
        warning=lambda *a, **k: logs.append(" ".join(str(x) for x in a)),
    )
    monkeypatch.setattr(main_window_module, "logger", fake_logger)

    # 未知消息、空消息都不再唤起窗口，日志只记长度，不出现原文/换行注入。
    window.on_instance_message(b"evil\nFAKE LOG " + b"A" * 50_000)
    window.on_instance_message(b"")
    assert calls == []
    assert all("FAKE" not in line and "evil" not in line for line in logs)

    # 已知命令仍正常工作。
    window.on_instance_message(b"activate")
    assert calls == ["show"]

    # 非法规则包链接直接被拒绝，不切换页面、不打开预览。
    window.on_instance_message(b"rulepack:http://evil/not-local")
    window.on_instance_message(b"rulepack:" + b"A" * 20_000)
    assert calls == ["show"]

    # 合法规则包链接照常转发给预览入口。
    url = url_protocol.build_import_url(tmp_path / "pack.json")
    window.on_instance_message(("rulepack:" + url).encode("utf-8"))
    assert calls[-1] == ("url", url)


def test_main_single_instance_read_is_bounded() -> None:
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "socket.readAll()" not in source
    assert "socket.read(MAX_INSTANCE_MESSAGE_BYTES + 1)" in source


# ---------------------------------------------------------------------------
# 2. file_version 缓冲区边界（F-ee0606a2ba）
# ---------------------------------------------------------------------------
def _fake_query_version(address: int, reported_chars: int) -> SimpleNamespace:
    def query(_buffer, _sub_block, out_ptr, out_len):
        out_ptr._obj.value = address
        out_len._obj.value = reported_chars
        return 1

    return SimpleNamespace(VerQueryValueW=query)


def test_query_string_respects_value_len_and_buffer_bounds() -> None:
    buffer = ctypes.create_string_buffer(64)
    text = "Acme Corp"
    ctypes.memmove(
        ctypes.addressof(buffer) + 4,
        text.encode("utf-16-le") + b"\x00\x00",
        len(text) * 2 + 2,
    )
    address = ctypes.addressof(buffer) + 4
    version = _fake_query_version(address, 1_000_000)
    result = file_version._query_string(
        version, ctypes.cast(buffer, ctypes.c_void_p), len(buffer), "CompanyName"
    )
    assert result == "Acme Corp"


def test_query_string_without_nul_stays_inside_buffer() -> None:
    buffer = ctypes.create_string_buffer(40)
    # 整个缓冲区填满非零 UTF-16 字符，没有 NUL 终止符；value_len 恶意放大。
    ctypes.memmove(ctypes.addressof(buffer), ("A" * 20).encode("utf-16-le"), 40)
    version = _fake_query_version(ctypes.addressof(buffer), 99_999)
    result = file_version._query_string(
        version, ctypes.cast(buffer, ctypes.c_void_p), len(buffer), "CompanyName"
    )
    assert result == "A" * 20


def test_query_string_rejects_pointer_outside_buffer() -> None:
    buffer = ctypes.create_string_buffer(32)
    outside = ctypes.addressof(buffer) + 64
    version = _fake_query_version(outside, 10)
    assert (
        file_version._query_string(
            version, ctypes.cast(buffer, ctypes.c_void_p), len(buffer), "CompanyName"
        )
        == ""
    )

    zero = SimpleNamespace(
        VerQueryValueW=lambda *_a: 0,
    )
    assert (
        file_version._query_string(
            zero, ctypes.cast(buffer, ctypes.c_void_p), len(buffer), "CompanyName"
        )
        == ""
    )


# ---------------------------------------------------------------------------
# 3. 规则包大小 / 代理项 / 深层嵌套（F-bc82ea6bf9、F-0cd966853a）
# ---------------------------------------------------------------------------
def test_rule_pack_rejects_file_over_size_limit(tmp_path: Path) -> None:
    big = tmp_path / "big.json"
    with big.open("wb") as stream:
        stream.write(b'{"schema":"ramc/rule-pack"}')
        stream.truncate(rp.MAX_PACK_BYTES + 1)
    preview = rp.load_pack(big)
    assert preview.ok is False
    assert "文件过大" in preview.error


def test_rule_pack_with_lone_surrogate_does_not_crash(tmp_path: Path) -> None:
    pack = rp.build_pack(
        [{"name": "Surrogate Rule", "process_names": ["surrogate.exe"]}],
        name="坏字符\ud800规则包",
        version="1.0.0",
    )
    path = tmp_path / "surrogate.json"
    path.write_text(json.dumps(pack, ensure_ascii=True), encoding="utf-8")
    preview = rp.load_pack(path)
    assert preview.ok is True, preview.error
    assert "\ud800" in preview.name
    assert preview.checksum_ok is True


def test_rule_pack_deep_nested_json_returns_preview_error(tmp_path: Path) -> None:
    path = tmp_path / "deep.json"
    path.write_text("[" * 20_000 + "]" * 20_000, encoding="utf-8")
    preview = rp.load_pack(path)
    assert preview.ok is False
    assert "嵌套过深" in preview.error


# ---------------------------------------------------------------------------
# 4. 扫描对比 inf / nan（F-a23cd4a3d3）
# ---------------------------------------------------------------------------
def test_scan_diff_rejects_non_finite_numbers() -> None:
    assert scan_diff._to_float("inf") == 0.0
    assert scan_diff._to_float("nan") == 0.0
    assert scan_diff._to_float("-inf") == 0.0
    assert scan_diff._to_float("1e999") == 0.0
    assert scan_diff._to_float("12.5") == 12.5

    assert scan_diff._to_int("inf") == 0
    assert scan_diff._to_int("nan") == 0
    assert scan_diff._to_int("1e999") == 0
    assert scan_diff._to_int(10**400) == 0
    assert scan_diff._to_int("12.6") == 12

    totals = scan_diff.agent_totals(
        [
            {
                "agent_id": "a",
                "agent_name": "A",
                "total_mb": "inf",
                "private_mb": "nan",
                "process_count": "1e999",
            }
        ]
    )
    total = totals["a"]
    assert total.total_mb == 0.0 and total.private_mb == 0.0 and total.processes == 0


# ---------------------------------------------------------------------------
# 5. 备份校验与恢复单次打开（F-57c517c2f8）
# ---------------------------------------------------------------------------
def _make_backup(tmp_path: Path) -> tuple[Path, Path, Path]:
    config = tmp_path / "config.json"
    rules = tmp_path / "rules.json"
    config.write_text('{"theme": "dark"}', encoding="utf-8")
    rules.write_text(json.dumps({"rules": [{"id": "a"}]}), encoding="utf-8")
    archive = tmp_path / "backup.zip"
    backup.create_backup(config, rules, archive, "0.65.3", 11)
    return archive, config, rules


def test_restore_backup_opens_archive_once_without_reinspection(
    tmp_path: Path, monkeypatch
) -> None:
    archive, config, rules = _make_backup(tmp_path)
    real_zip_file = zipfile.ZipFile
    opened: list[object] = []

    def counting_zip(*args, **kwargs):
        opened.append(args[0] if args else kwargs.get("file"))
        return real_zip_file(*args, **kwargs)

    def forbidden_inspect(_path):
        raise AssertionError("restore_backup 不应再次打开并校验备份")

    monkeypatch.setattr(backup.zipfile, "ZipFile", counting_zip)
    monkeypatch.setattr(backup, "inspect_backup", forbidden_inspect)

    info, backup_dir = backup.restore_backup(archive, config, rules, stamp="single-open")
    assert len(opened) == 1
    assert info.rules_count == 1
    assert backup_dir.is_dir()
    assert json.loads(config.read_text(encoding="utf-8")) == {"theme": "dark"}
    assert json.loads(rules.read_text(encoding="utf-8")) == {"rules": [{"id": "a"}]}


def test_inspect_backup_still_works_with_shared_reader(tmp_path: Path) -> None:
    archive, _config, _rules = _make_backup(tmp_path)
    info = backup.inspect_backup(archive)
    assert info.has_rules is True and info.rules_count == 1
