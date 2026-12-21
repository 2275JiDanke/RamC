"""AP98：SBOM 二进制组件、漏洞报告边界与确定性校验。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools import release_sbom


def _fake_dist(root: Path) -> Path:
    dist = root / "RamC"
    internal = dist / "_internal"
    (internal / "PySide6" / "plugins" / "platforms").mkdir(parents=True)
    (internal / "PySide6" / "translations").mkdir(parents=True)
    (internal / "shiboken6").mkdir(parents=True)
    (dist / "RamC.exe").write_bytes(b"MZ-fake-app-exe")
    (internal / "python313.dll").write_bytes(b"fake-python313-dll")
    (internal / "python3.dll").write_bytes(b"fake-python3-dll")
    (internal / "base_library.zip").write_bytes(b"fake-base-library")
    (internal / "PySide6" / "Qt6Core.dll").write_bytes(b"fake-qt6core")
    (internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll").write_bytes(b"fake-qwindows")
    (internal / "PySide6" / "translations" / "qt_zh_CN.qm").write_bytes(b"translation")
    (internal / "shiboken6" / "shiboken6.abi3.dll").write_bytes(b"fake-shiboken")
    (internal / "VCRUNTIME140.dll").write_bytes(b"fake-vc-runtime")
    # 同内容副本：应去重并记录重复路径
    (internal / "PySide6" / "VCRUNTIME140.dll").write_bytes(b"fake-vc-runtime")
    (internal / "libffi-8.dll").write_bytes(b"fake-libffi")
    # 以下应被清单边界排除
    (internal / "api-ms-win-core-console-l1-1-0.dll").write_bytes(b"api-set-stub")
    (internal / "some_ext.pyd").write_bytes(b"python-ext")
    return dist


def _binary_components(sbom: dict) -> list[dict]:
    return [
        item
        for item in sbom["components"]
        if item["purl"].startswith("pkg:generic/ramc-binary/")
    ]


def _prop(component: dict, name: str) -> str:
    for prop in component["properties"]:
        if prop["name"] == name:
            return str(prop["value"])
    return ""


def test_binary_components_cover_bootloader_python_qt_vc_and_system(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    sbom = release_sbom.build_sbom("0.68.0", dist_path=dist)
    binaries = _binary_components(sbom)
    categories = {_prop(item, "ramc:category") for item in binaries}
    assert categories == {
        "bootloader",
        "python-runtime",
        "qt-runtime",
        "vc-runtime",
        "system-runtime",
    }
    by_name = {item["name"].lower(): item for item in binaries}
    boot = next(item for item in binaries if item["name"] == "RamC.exe")
    assert boot["type"] == "application"
    assert boot["version"] == "0.68.0"
    assert _prop(boot, "ramc:version-source") == "application-version"
    assert _prop(boot, "ramc:bootloader-version") == "6.22.3"
    assert _prop(boot, "ramc:binary-path") == "RamC.exe"

    python = by_name["python313.dll"]
    assert python["type"] == "library"
    assert python["version"] == "3.13"
    assert _prop(python, "ramc:version-source") == "filename"
    assert by_name["python3.dll"]["version"] == "3.13"
    assert _prop(by_name["python3.dll"], "ramc:version-source") == "same-as-python-runtime"
    assert by_name["base_library.zip"]["version"] == "3.13"

    qt = by_name["qt6core.dll"]
    assert qt["version"] == "6.12.1"
    assert _prop(qt, "ramc:version-source") == "lockfile:pyside6_essentials"
    assert by_name["qwindows.dll"]["version"] == "6.12.1"
    assert by_name["shiboken6.abi3.dll"]["version"] == "6.12.1"

    vc = by_name["vcruntime140.dll"]
    assert vc["version"] == "unknown"
    assert _prop(vc, "ramc:version-source") == "unknown"
    assert "未伪造版本号" in _prop(vc, "ramc:version-note")
    assert by_name["libffi-8.dll"]["version"] == "unknown"

    names = {item["name"].lower() for item in binaries}
    assert "api-ms-win-core-console-l1-1-0.dll" not in names
    assert "some_ext.pyd" not in names
    assert "qt_zh_cn.qm" not in names


def test_binary_dedupe_hash_format_and_unique_bom_refs(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    sbom = release_sbom.build_sbom("0.68.0", dist_path=dist)
    binaries = _binary_components(sbom)
    vc_entries = [item for item in binaries if item["name"] == "VCRUNTIME140.dll"]
    assert len(vc_entries) == 1
    duplicates = _prop(vc_entries[0], "ramc:binary-duplicate-paths")
    paths = {
        _prop(vc_entries[0], "ramc:binary-path"),
        *[item.strip() for item in duplicates.split(",") if item.strip()],
    }
    assert paths == {
        "_internal/PySide6/VCRUNTIME140.dll",
        "_internal/VCRUNTIME140.dll",
    }

    refs = [item["bom-ref"] for item in sbom["components"]]
    assert len(refs) == len(set(refs))
    for item in sbom["components"]:
        digest = item["hashes"][0]["content"]
        assert len(digest) == 64 and digest == digest.lower()
        int(digest, 16)
    expected = hashlib.sha256(b"fake-vc-runtime").hexdigest()
    assert vc_entries[0]["hashes"][0]["content"] == expected
    assert vc_entries[0]["type"] == "library"


def test_deterministic_output_and_no_network(tmp_path: Path, monkeypatch) -> None:
    import socket

    dist = _fake_dist(tmp_path)
    first = release_sbom.build_sbom("0.68.0", dist_path=dist)
    second = release_sbom.build_sbom("0.68.0", dist_path=dist)
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True
    )
    out = tmp_path / "out"
    calls = {"count": 0}

    def _blocked(*_args, **_kwargs):
        calls["count"] += 1
        raise AssertionError("SBOM 生成不应访问网络")

    monkeypatch.setattr(socket, "socket", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
    assert (
        release_sbom.main(["--out-dir", str(out), "--dist", str(dist), "--version", "0.68.0"])
        == 0
    )
    assert calls["count"] == 0
    assert (out / "SBOM.json").is_file()
    assert (out / "SBOM.md").is_file()
    assert (out / "VULNERABILITY_REPORT.md").is_file()


def test_single_file_dist_only_records_exe_and_boundary(tmp_path: Path) -> None:
    exe = tmp_path / "RamC.exe"
    exe.write_bytes(b"MZ-single-file")
    sbom = release_sbom.build_sbom("0.68.0", dist_path=exe)
    binaries = _binary_components(sbom)
    assert len(binaries) == 1
    assert binaries[0]["type"] == "application"
    assert _prop(binaries[0], "ramc:category") == "bootloader"
    props = {item["name"]: item["value"] for item in sbom["metadata"]["properties"]}
    assert props["ramc:binary-scope"].startswith("single-file:")
    assert "未展开内嵌组件" in props["ramc:binary-skipped"]
    markdown = release_sbom.render_markdown(sbom)
    assert "## 二进制组件（1）" in markdown
    assert "未展开内嵌组件" in markdown


def test_vulnerability_report_not_run_is_explicit(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    sbom = release_sbom.build_sbom("0.68.0", dist_path=dist)
    props = {item["name"]: item["value"] for item in sbom["metadata"]["properties"]}
    assert props["ramc:vulnerability-scan"] == "not_run"
    assert props["ramc:vulnerability-findings"] == "not_run"
    assert "未执行漏洞库查询" in props["ramc:vulnerability-boundary"]
    assert "vulnerabilities" not in sbom
    markdown = release_sbom.render_markdown(sbom)
    assert "未执行本次漏洞库查询" in markdown
    assert "不声明“0 漏洞”" in markdown
    vuln_md = release_sbom.render_vulnerability_markdown(sbom)
    assert "未执行本次漏洞库查询" in vuln_md
    assert "不声明“0 漏洞”" in vuln_md


def test_vulnerability_report_local_input_and_dedupe(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    report = tmp_path / "pip-audit.json"
    payload = {
        "dependencies": [
            {
                "name": "psutil",
                "version": "7.2.2",
                "vulns": [
                    {"id": "CVE-2099-0001", "fix_versions": ["7.2.3"]},
                    {"id": "CVE-2099-0001", "fix_versions": ["7.2.3"]},
                ],
            },
            {"name": "ruff", "version": "0.17.7", "vulns": []},
        ]
    }
    report.write_text(json.dumps(payload), encoding="utf-8")
    sbom = release_sbom.build_sbom("0.68.0", dist_path=dist, vuln_report=report)
    props = {item["name"]: item["value"] for item in sbom["metadata"]["properties"]}
    assert props["ramc:vulnerability-scan"] == "local_report"
    assert props["ramc:vulnerability-findings"] == "1"
    assert props["ramc:vulnerability-source"] == "pip-audit.json"
    vulns = sbom["vulnerabilities"]
    assert len(vulns) == 1
    assert vulns[0]["id"] == "CVE-2099-0001"
    assert vulns[0]["affects"][0]["ref"] == "pkg:pypi/psutil@7.2.2"
    assert "7.2.3" in vulns[0]["recommendation"]
    vuln_md = release_sbom.render_vulnerability_markdown(sbom, "pip-audit.json")
    assert "| psutil | 7.2.2 | CVE-2099-0001 |" in vuln_md
    assert "未联网复核" in vuln_md


def test_vulnerability_report_invalid_input_returns_error(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"foo": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="pip-audit"):
        release_sbom.build_sbom("0.68.0", dist_path=dist, vuln_report=bad)
    assert (
        release_sbom.main(
            ["--out-dir", str(tmp_path / "out"), "--dist", str(dist), "--vuln-report", str(bad)]
        )
        == 1
    )


def test_check_detects_stale_sbom_markdown_vuln_and_dist_changes(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    out = tmp_path / "out"
    base_args = ["--out-dir", str(out), "--dist", str(dist), "--version", "0.68.0"]
    assert release_sbom.main(base_args) == 0
    assert release_sbom.main([*base_args, "--check"]) == 0

    sbom_path = out / "SBOM.json"
    md_path = out / "SBOM.md"
    vuln_path = out / "VULNERABILITY_REPORT.md"
    original_sbom = sbom_path.read_text(encoding="utf-8")
    original_md = md_path.read_text(encoding="utf-8")
    original_vuln = vuln_path.read_text(encoding="utf-8")

    sbom_path.write_text(original_sbom + " ", encoding="utf-8")
    assert release_sbom.main([*base_args, "--check"]) == 1
    sbom_path.write_text(original_sbom, encoding="utf-8")
    assert release_sbom.main([*base_args, "--check"]) == 0

    md_path.write_text(original_md + "stale\n", encoding="utf-8")
    assert release_sbom.main([*base_args, "--check"]) == 1
    md_path.write_text(original_md, encoding="utf-8")

    vuln_path.write_text(original_vuln + "stale\n", encoding="utf-8")
    assert release_sbom.main([*base_args, "--check"]) == 1
    vuln_path.write_text(original_vuln, encoding="utf-8")

    # 构建目录二进制变化后，原 SBOM 应判为过期
    (dist / "_internal" / "python313.dll").write_bytes(b"changed-python-dll")
    assert release_sbom.main([*base_args, "--check"]) == 1


def test_check_requires_matching_vuln_report_mode(tmp_path: Path) -> None:
    dist = _fake_dist(tmp_path)
    report = tmp_path / "pip-audit.json"
    report.write_text(
        json.dumps(
            {
                "dependencies": [
                    {
                        "name": "psutil",
                        "version": "7.2.2",
                        "vulns": [{"id": "CVE-2099-0002", "fix_versions": []}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    args = ["--out-dir", str(out), "--dist", str(dist), "--version", "0.68.0"]
    assert release_sbom.main([*args, "--vuln-report", str(report)]) == 0
    assert release_sbom.main([*args, "--check", "--vuln-report", str(report)]) == 0
    # 含本地报告的 SBOM 不能用未传报告的 --check 混杂校验
    assert release_sbom.main([*args, "--check"]) == 1
    # 未传报告生成的 SBOM 也不能用 --vuln-report 校验
    out2 = tmp_path / "out2"
    args2 = ["--out-dir", str(out2), "--dist", str(dist), "--version", "0.68.0"]
    assert release_sbom.main(args2) == 0
    assert release_sbom.main([*args2, "--check", "--vuln-report", str(report)]) == 1
    assert release_sbom.main([*args2, "--check"]) == 0
    # 缺失文件直接失败
    assert release_sbom.main(["--out-dir", str(tmp_path / "missing"), "--check"]) == 1


def test_repo_docs_sbom_check_passes_and_mentions_boundary() -> None:
    assert release_sbom.main(["--check"]) == 0
    sbom = json.loads((release_sbom.ROOT / "docs" / "SBOM.json").read_text(encoding="utf-8"))
    assert sbom["metadata"]["component"]["name"] == "RamC"
    markdown = (release_sbom.ROOT / "docs" / "SBOM.md").read_text(encoding="utf-8")
    assert "## 二进制组件" in markdown
    assert "## 漏洞扫描边界" in markdown
    vulnerability = (release_sbom.ROOT / "docs" / "VULNERABILITY_REPORT.md").read_text(
        encoding="utf-8"
    )
    assert "未执行本次漏洞库查询" in vulnerability
    assert "不声明“0 漏洞”" in vulnerability