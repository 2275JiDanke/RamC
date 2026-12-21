"""发布归档脚本的最小单元测试：排除规则、源码包内容与校验清单。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from tools.make_release import (
    collect_source_files,
    verify_manifest,
    write_manifest,
    write_source_zip,
)


def test_collect_source_files_excludes_build_outputs_and_caches(tmp_path: Path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "release" / "v1.0").mkdir(parents=True)
    (tmp_path / "release" / "v1.0" / "old.exe").write_bytes(b"old")
    (tmp_path / "build_setup").mkdir()
    (tmp_path / "build_setup" / "stale.bin").write_bytes(b"stale")
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "app.exe").write_bytes(b"exe")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "app.pyc").write_bytes(b"pyc")
    (tmp_path / "pytest-debug.txt").write_text("noise", encoding="utf-8")
    (tmp_path / "version_info.txt").write_text("generated", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "ap80_baseline_eval.json").write_text("{}", encoding="utf-8")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "benchmark_ap80_baseline.py").write_text("dev", encoding="utf-8")

    names = {path.name for path in collect_source_files(tmp_path)}

    assert names == {"main.py"}


def test_write_source_zip_uses_versioned_root(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "README.md").write_text("hello\n", encoding="utf-8")
    target = tmp_path / "source.zip"

    write_source_zip(target, "1.2.3", root=project)

    with zipfile.ZipFile(target) as bundle:
        names = set(bundle.namelist())
    assert names == {"RamC-1.2.3/README.md"}


def test_manifest_detects_size_and_hash_changes(tmp_path: Path):
    (tmp_path / "RamC-1.0.exe").write_bytes(b"binary")
    manifest = write_manifest(tmp_path)

    assert manifest.is_file()
    assert verify_manifest(tmp_path) == (True, [])

    (tmp_path / "RamC-1.0.exe").write_bytes(b"binary changed")
    ok, problems = verify_manifest(tmp_path)
    assert not ok
    assert any("不一致" in problem for problem in problems)
