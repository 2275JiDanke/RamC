"""AP72：v0.66.0 审计低危项第二批（L-7～L-12）回归测试。

覆盖：单实例令牌与双向认证握手、动态文本 PlainText / tooltip 转义、
报告 Markdown 动态字段转义、CSV 前导空白公式注入、回收站句柄身份复核、
签名工具私钥最小权限与 PFX 密码不进入 argv。
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# L-7 / L-8 单实例：随机令牌、管道名与双向认证
# ---------------------------------------------------------------------------
def test_instance_token_persisted_and_pipe_name_uses_it() -> None:
    from app.core import single_instance as si

    token = si.instance_token()
    assert len(token) == 64
    assert si._valid_token(token)
    token_path = si._token_path()
    assert token_path.is_file()
    assert token_path.read_text(encoding="ascii") == token

    name1 = si.server_name()
    name2 = si.server_name()
    assert name1 == name2
    tag = si.hashlib.sha256(token.encode("ascii")).hexdigest()[:16]
    assert tag in name1
    # 旧版仅按用户名推导的名字不再直接出现（避免可预测管道名）
    assert (
        name1
        != f"RamC_Single_Instance_{si.hashlib.sha1((os.environ.get('USERNAME') or os.environ.get('USER') or 'default').encode()).hexdigest()[:8]}"
    )


def test_handshake_proofs_reject_wrong_token_or_nonce() -> None:
    from app.core import single_instance as si

    token = "a" * 64
    other = "b" * 64
    nonce = b"0123456789abcdef"
    auth = si.build_auth_line(token, nonce)
    assert si.verify_auth_line(auth, nonce, token)
    assert not si.verify_auth_line(auth, nonce, other)
    assert not si.verify_auth_line(auth, b"fedcba9876543210", token)
    assert not si.verify_auth_line(auth.replace(b"AUTH ", b"EVIL "), nonce, token)

    ack = si.build_ack_line(token, nonce)
    assert si.verify_ack_line(ack, nonce, token)
    assert not si.verify_ack_line(ack, nonce, other)
    assert not si.verify_ack_line(b"ACK deadbeef\n", nonce, token)

    challenge = si.build_challenge(nonce)
    assert si.parse_challenge(challenge) == nonce
    assert si.parse_challenge(b"CHALLENGE short\n") is None
    assert si.parse_challenge(b"HELLO " + nonce + b"\n") is None


def test_authenticate_connection_rejects_bad_client_without_echoing_input() -> None:
    from app.core import single_instance as si

    class FakeSocket:
        def __init__(self, incoming: bytes) -> None:
            self.incoming = incoming
            self.written = b""

        def write(self, data: bytes) -> int:
            self.written += bytes(data)
            return len(data)

        def flush(self) -> bool:
            return True

        def waitForBytesWritten(self, _timeout: int) -> bool:
            return True

        def bytesToWrite(self) -> int:
            return 0

        def bytesAvailable(self) -> int:
            return len(self.incoming)

        def waitForReadyRead(self, _timeout: int) -> bool:
            return bool(self.incoming)

        def read(self, n: int) -> SimpleNamespace:
            chunk, self.incoming = self.incoming[:n], self.incoming[n:]
            return SimpleNamespace(data=lambda: chunk)

    token = "c" * 64
    fake = FakeSocket(b"AUTH " + b"0" * 64 + b"\n")
    assert si.authenticate_connection(fake, token, 50) is False
    assert fake.written.startswith(b"CHALLENGE ")
    # 没有向未认证客户端发送 ACK
    assert b"ACK " not in fake.written

    # 超长 / 非 ASCII 行不会导致崩溃或误通过
    assert si.authenticate_connection(FakeSocket(b"A" * 500 + b"\n"), token, 50) is False
    assert si.authenticate_connection(FakeSocket(b"\xff\xfe\n"), token, 50) is False


_SERVER_CODE = r"""
import sys, time
from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QLocalServer
from app.core import single_instance as si
name, mode = sys.argv[1], sys.argv[2]
app = QCoreApplication([])
server = QLocalServer()
QLocalServer.removeServer(name)
assert server.listen(name)
print("READY", flush=True)
token = si.instance_token() if mode == "real" else ("0" * 64)

def on_conn():
    socket = server.nextPendingConnection()
    if mode == "fake":
        nonce = b"0123456789abcdef"
        socket.write(b"CHALLENGE " + nonce + b"\n")
        socket.flush()
        socket.waitForBytesWritten(500)
        socket.waitForReadyRead(500)
        socket.read(256)
        socket.write(b"ACK " + b"0" * 64 + b"\n")
        socket.flush()
        socket.waitForBytesWritten(500)
        socket.disconnectFromServer()
        print("FAKE", flush=True)
        app.quit()
        return
    ok = si.authenticate_connection(socket, token, 800)
    payload = b""
    if ok and (socket.bytesAvailable() > 0 or socket.waitForReadyRead(800)):
        payload = bytes(socket.read(256).data())
    print("RESULT", ok, payload, flush=True)
    socket.disconnectFromServer()
    socket.deleteLater()
    app.quit()

server.newConnection.connect(on_conn)
app.exec()
"""


def _start_instance_server(name: str, mode: str) -> subprocess.Popen[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    proc = subprocess.Popen(
        [sys.executable, "-c", _SERVER_CODE, name, mode],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    line = proc.stdout.readline().strip()
    assert line == "READY", proc.stderr.read() if proc.stderr else line
    return proc


def test_single_instance_handshake_end_to_end_and_forged_server_rejected() -> None:
    from app.core import single_instance as si

    name = f"RES_AP72_Real_{os.getpid()}"
    proc = _start_instance_server(name, "real")
    try:
        assert si.send_to_primary(name, b"hello", 800) is True
        out, err = proc.communicate(timeout=8)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert "RESULT True b'hello'" in out, (out, err)

    fake_name = f"RES_AP72_Fake_{os.getpid()}"
    fake = _start_instance_server(fake_name, "fake")
    try:
        started = time.monotonic()
        assert si.send_to_primary(fake_name, b"activate", 500) is False
        assert time.monotonic() - started < 5
        out, err = fake.communicate(timeout=8)
    finally:
        if fake.poll() is None:
            fake.kill()
    assert "FAKE" in out, (out, err)


def test_main_dispatches_only_after_authentication() -> None:
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "authenticate_connection(socket, instance_auth_token" in source
    assert "if authenticated:" in source
    assert "socket.read(MAX_INSTANCE_MESSAGE_BYTES + 1)" in source
    assert "socket.readAll()" not in source
    # 认证失败不记录对端原文
    auth_warn = source[
        source.index("单实例连接认证失败") - 120 : source.index("单实例连接认证失败")
    ]
    assert "payload" not in auth_warn


# ---------------------------------------------------------------------------
# L-9 动态文本 PlainText 与 tooltip 转义
# ---------------------------------------------------------------------------
def test_escape_qt_text_neutralizes_rich_text() -> None:
    from app.ui.safe_text import escape_qt_text

    evil = '<img src="x"><b>&"</b>'
    escaped = escape_qt_text(evil)
    assert "<" not in escaped and ">" not in escaped
    assert "&lt;img" in escaped and "&amp;" in escaped and "&quot;" in escaped


def test_dynamic_plaintext_controls_and_tooltip_escaping(qtbot, config) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    from app.core.disk_clean import DiskCleanScanner
    from app.ui.disk_page import DiskPage
    from app.ui.ignore_dialog import IgnoreListDialog
    from app.ui.report_dialog import ReportDialog
    from app.ui.rule_template_dialog import RuleTemplateDialog
    from app.ui.rule_tester import RuleTesterDialog
    from app.ui.rule_wizard import RuleWizardDialog
    from app.ui.safe_text import escape_qt_text

    tester = RuleTesterDialog([])
    qtbot.addWidget(tester)
    assert tester.lbl_result.textFormat() == Qt.PlainText

    wizard = RuleWizardDialog([])
    qtbot.addWidget(wizard)
    for attr in ("lbl_error", "lbl_preview", "lbl_conflicts"):
        assert getattr(wizard, attr).textFormat() == Qt.PlainText

    ignore = IgnoreListDialog(["<b>evil.exe</b>"])
    qtbot.addWidget(ignore)
    item = ignore.lst_entries.item(0)
    assert item is not None
    tooltip = item.toolTip()
    assert "<b>" not in tooltip and "&lt;b&gt;evil.exe&lt;/b&gt;" in tooltip
    assert tooltip == escape_qt_text("name:<b>evil.exe</b>")

    root = Path(os.environ.get("TEMP", ".")) / f"ap72_disk_{os.getpid()}"
    scanner = DiskCleanScanner(root_overrides={"user_temp": [root]})
    page = DiskPage(scanner)
    qtbot.addWidget(page)
    labels = [
        page.lbl_warnings,
        page.lbl_result,
        page.lbl_large_summary,
        page.lbl_dup_summary,
        page.lbl_scan_chip,
        page.summary_hint,
        page.lbl_scan_note,
        page.lbl_list_summary,
    ]
    assert all(isinstance(label, QLabel) for label in labels)
    assert all(label.textFormat() == Qt.PlainText for label in labels)

    report_dialog = ReportDialog(config)
    qtbot.addWidget(report_dialog)
    assert report_dialog.lbl_status.textFormat() == Qt.PlainText

    template_dialog = RuleTemplateDialog()
    qtbot.addWidget(template_dialog)
    assert template_dialog.lbl_count.textFormat() == Qt.PlainText
    assert template_dialog.lbl_pick.textFormat() == Qt.PlainText


# ---------------------------------------------------------------------------
# L-10 报告 Markdown 动态字段转义
# ---------------------------------------------------------------------------
def test_markdown_escapes_dynamic_title_scope_and_schedule() -> None:
    from app.core.report import REPORT_WEEK, _md_cell, _md_escape, build_report, render_markdown

    now = datetime(2026, 12, 18, 15, 30).timestamp()
    base = build_report([], kind=REPORT_WEEK, now=now)
    report = replace(base, title="A [x](http://evil) <b>t</b> *bold*")
    markdown = render_markdown(report)
    assert "\\[x\\](http://evil)" in markdown
    assert "&lt;b&gt;t&lt;/b&gt;" in markdown
    assert "\\*bold\\*" in markdown
    assert "<b>" not in markdown and "<script>" not in markdown
    assert _md_cell("一键 | 定时 <script>") == "一键 \\| 定时 &lt;script&gt;"
    assert _md_escape("*计划* `code` _under_") == "\\*计划\\* \\`code\\` \\_under\\_"


# ---------------------------------------------------------------------------
# L-11 CSV 前导空白 / 公式注入
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        "=1+1",
        " =1+1",
        "   @SUM(A1)",
        "\t+cmd|calc",
        "\r\n-cmd",
        "\x0b=evil()",
        "\x00=evil()",
        "  -2+3",
    ],
)
def test_csv_safe_neutralizes_leading_whitespace_formulas(raw: str) -> None:
    from app.core.csv_safe import csv_safe

    assert csv_safe(raw) == "'" + raw


@pytest.mark.parametrize("raw", ["正常中文", "C:\\Users\\a", "", "   ", "123", None, 42])
def test_csv_safe_keeps_benign_values(raw) -> None:
    from app.core.csv_safe import csv_safe

    assert csv_safe(raw) == raw


# ---------------------------------------------------------------------------
# L-11 回收站路径式 TOCTOU：句柄 / 身份复核
# ---------------------------------------------------------------------------
def test_recycle_candidate_rejects_replaced_hardlink_and_directory(tmp_path: Path) -> None:
    from app.core import disk_clean as dc

    root = tmp_path / "user_temp"
    root.mkdir()
    old = 1_700_000_000.0
    target = root / "old.tmp"
    target.write_bytes(b"old")
    os.utime(target, (old, old))
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"keep")
    scanner = dc.DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=old + 30 * 86400)
    assert len(scan.items) == 1
    assert scanner._verify_recycle_candidate(target) == (True, "")

    # 扫描后把普通文件换成指向受保护文件的硬链接：句柄复核必须拒绝
    target.unlink()
    os.link(secret, target)
    called = []

    def fake_recycle(path: Path):
        called.append(path)
        path.unlink()
        return True, ""

    scanner.recycle_func = fake_recycle  # type: ignore[method-assign]
    summary = scanner.clean_items(scan.items)
    assert summary.ok_count == 0 and summary.fail_count == 1
    assert "硬链接" in summary.results[0].message
    assert secret.exists() and secret.read_bytes() == b"keep"
    assert called == []

    # 直接对目录调用候选复核也必须拒绝
    target.unlink()
    target.mkdir()
    ok, reason = scanner._verify_recycle_candidate(target)
    assert ok is False and "普通文件" in reason or "目录" in reason or "变化" in reason


def test_recycle_candidate_rejects_race_between_validation_and_call(tmp_path: Path) -> None:
    from app.core import disk_clean as dc

    root = tmp_path / "user_temp"
    root.mkdir()
    old = 1_700_000_000.0
    target = root / "old.tmp"
    target.write_bytes(b"old")
    os.utime(target, (old, old))
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"keep")
    scanner = dc.DiskCleanScanner(root_overrides={"user_temp": [root]})
    scan = scanner.scan(age_days=1, categories=["user_temp"], now=old + 30 * 86400)
    original = scanner._validate_clean_target
    swapped = {"done": False}

    def racing(item):
        result = original(item)
        if result[0] is not None and not swapped["done"]:
            swapped["done"] = True
            target.unlink()
            os.link(secret, target)
        return result

    scanner._validate_clean_target = racing  # type: ignore[method-assign]
    called = []
    scanner.recycle_func = lambda p: called.append(p) or (True, "")  # type: ignore[assignment]
    summary = scanner.clean_items(scan.items)
    assert summary.ok_count == 0 and summary.fail_count == 1
    assert "硬链接" in summary.results[0].message
    assert called == []
    assert secret.exists() and secret.read_bytes() == b"keep"


# ---------------------------------------------------------------------------
# L-12 发布签名工具：私钥权限与命令行密码
# ---------------------------------------------------------------------------
def _icacls_dump(path: Path) -> str:
    result = subprocess.run(["icacls", str(path)], capture_output=True, timeout=20)
    raw = result.stdout or b""
    return raw.decode("mbcs", "replace")


def test_private_key_permissions_and_backup(tmp_path: Path) -> None:
    from tools import key_guard

    private = tmp_path / "private.json"
    key_guard.write_private_text(private, '{"d":"secret"}')
    assert private.read_text(encoding="utf-8") == '{"d":"secret"}'
    if os.name == "nt":
        dump = _icacls_dump(private)
        assert "(I)" not in dump
        sid = key_guard.current_user_sid()
        assert sid and dump.count(":(") == 1
        # 先去掉文件路径：CI 用户目录是 C:\Users\...，不能把路径里的 Users 当成 ACL 主体
        acl_only = dump.replace(str(private), "").casefold()
        assert "everyone" not in acl_only and "users" not in acl_only
    else:
        assert stat.S_IMODE(private.stat().st_mode) == 0o600

    backup = key_guard.backup_private_file(private)
    assert backup is not None and backup.name == "private.json.bak"
    assert backup.read_text(encoding="utf-8") == '{"d":"secret"}'
    if os.name == "nt":
        dump = _icacls_dump(backup)
        assert "(I)" not in dump and dump.count(":(") == 1
    else:
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600


def test_sign_tools_use_key_guard_and_no_password_in_argv(tmp_path, monkeypatch) -> None:
    pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    from tools import rule_pack_sign, update_sign

    numbers = SimpleNamespace(
        public_numbers=SimpleNamespace(n=(1 << 2047) | 1, e=65537),
        d=(1 << 2046) | 9,
    )
    rsa_mod = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    monkeypatch.setattr(
        rsa_mod,
        "generate_private_key",
        lambda **_kwargs: SimpleNamespace(private_numbers=lambda: numbers),
    )

    private = tmp_path / "private.json"
    public = tmp_path / "public.json"
    assert update_sign.main(["generate-key", str(private), "--public", str(public)]) == 0
    assert private.is_file() and public.is_file()
    if os.name == "nt":
        assert "(I)" not in _icacls_dump(private)

    rule_key = tmp_path / "rule-key.json"
    assert rule_pack_sign.main(["generate-key", str(rule_key)]) == 0
    assert rule_key.is_file()
    if os.name == "nt":
        assert "(I)" not in _icacls_dump(rule_key)

    source = (ROOT / "tools" / "sign_release.ps1").read_text(encoding="utf-8")
    assert "PfxPassword" not in source
    assert '"/p"' not in source and "/p $PfxPassword" not in source
    assert "Import-PfxCertificate" in source
    assert '"/sha1", $effectiveThumbprint' in source
    assert "Remove-Item" in source
    assert "Read-Host" in source and "AsSecureString" in source
