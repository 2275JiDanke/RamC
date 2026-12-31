"""数据目录（`--data-dir` / 环境变量）的解析与生效范围。

关键契约：一旦覆盖，配置 / 规则 / 历史 / 峰值 / 日志全部落在同一个目录，
不能出现「设置搬走了、日志还在旧地方」的半吊子状态。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core import cli, datadir
from app.core.config import Config


def test_default_layout_uses_appdata_and_localappdata(monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", r"C:\Users\demo\AppData\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\demo\AppData\Local")
    monkeypatch.delenv(datadir.ENV_VAR, raising=False)
    datadir.clear_override()

    assert datadir.config_path() == Path(r"C:\Users\demo\AppData\Roaming") / "RamC" / "config.json"
    assert datadir.history_path() == Path(r"C:\Users\demo\AppData\Local") / "RamC" / "history.jsonl"
    assert datadir.log_dir() == Path(r"C:\Users\demo\AppData\Local") / "RamC" / "logs"
    assert datadir.is_portable() is False


def test_override_redirects_every_kind_of_file(tmp_path) -> None:
    datadir.set_override(tmp_path)
    try:
        assert datadir.is_portable() is True
        assert datadir.config_path() == tmp_path / "config.json"
        assert datadir.rules_path() == tmp_path / "rules.json"
        assert datadir.history_path() == tmp_path / "history.jsonl"
        assert datadir.peaks_path() == tmp_path / "peaks.json"
        assert datadir.log_dir() == tmp_path / "logs"

        config = Config()  # 默认路径，必须跟随覆盖
        assert config.path == tmp_path / "config.json"
        assert config.rules_path == tmp_path / "rules.json"
        assert config.history_store.path == tmp_path / "history.jsonl"
        assert Path(config.peaks_path) == tmp_path / "peaks.json"

        from app import log

        assert log.log_dir() == tmp_path / "logs"
    finally:
        datadir.clear_override()


def test_env_var_is_honoured_when_no_flag(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(datadir.ENV_VAR, str(tmp_path))
    datadir.clear_override()
    assert datadir.override() == tmp_path
    assert datadir.config_path() == tmp_path / "config.json"

    # 命令行优先于环境变量
    other = tmp_path / "other"
    datadir.set_override(other)
    assert datadir.override() == other
    datadir.clear_override()


def test_parse_data_dir_forms() -> None:
    assert (
        cli.parse_args(["app", "--data-dir", r"D:\Portable"])["values"]["data_dir"]
        == r"D:\Portable"
    )
    assert (
        cli.parse_args(["app", r"--data-dir=D:\Portable"])["values"]["data_dir"] == r"D:\Portable"
    )
    # 单独 --data-dir 视为「启动界面 + 覆盖目录」
    parsed = cli.parse_args(["app", "--data-dir", r"D:\Portable"])
    assert parsed["command"] == ""
    with pytest.raises(ValueError):
        cli.parse_args(["app", "--data-dir"])


def test_run_paths_lists_every_location(tmp_path, capsys) -> None:
    datadir.set_override(tmp_path)
    try:
        assert cli.run_paths() == 0
        out = capsys.readouterr().out
        for label in ("设置", "规则", "清理历史", "会话峰值", "日志"):
            assert label in out
        assert str(tmp_path / "config.json") in out

        assert cli.run_paths(json_out=True) == 0
        # JSON 走 buffer，capsys 的 out 里可能为空；这里只验证不抛异常且退出码为 0
    finally:
        datadir.clear_override()


def test_handle_applies_data_dir_before_gui_start(tmp_path, capsys) -> None:
    """GUI 模式（无命令）也必须先应用 --data-dir，否则窗口会用错目录。"""
    result = cli.handle(["app", "--data-dir", str(tmp_path)])
    assert result is None
    assert datadir.override() == tmp_path
    assert datadir.config_path() == tmp_path / "config.json"
    datadir.clear_override()


def test_portable_instance_uses_separate_single_instance_name(tmp_path) -> None:
    """便携版与安装版数据隔离，单实例管道也必须隔离，否则会互相顶掉窗口。"""
    import main as entry

    default_name = entry._server_name()
    datadir.set_override(tmp_path)
    try:
        portable = entry._server_name()
    finally:
        datadir.clear_override()
    assert portable != default_name
    assert portable.startswith(default_name)
    assert _server_name_stable_when_called_twice(entry, tmp_path)


def _server_name_stable_when_called_twice(entry, tmp_path) -> bool:
    datadir.set_override(tmp_path)
    try:
        first, second = entry._server_name(), entry._server_name()
    finally:
        datadir.clear_override()
    return first == second
