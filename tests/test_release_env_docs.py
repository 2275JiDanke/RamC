"""发布环境卫生：Release 工作流 Python 发现与源码运行依赖获取回归。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_release_workflow_passes_setup_python_interpreter() -> None:
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "sys.executable" in workflow
    assert "'-PythonExe'" in workflow
    assert "$pythonExe" in workflow
    assert "tools\\release_all.ps1" in workflow


def test_release_script_resolves_path_venv_and_path_fallback() -> None:
    script = (ROOT / "tools" / "release_all.ps1").read_text(encoding="utf-8")
    assert "function Resolve-PythonSpec" in script
    assert "Get-Command $Spec" in script
    assert "$env:VIRTUAL_ENV" in script
    assert "Resolve-PythonSpec 'python'" in script
    assert "指定的 Python 不存在或不在 PATH" in script


def test_source_dependencies_and_bootstrap_script_exist() -> None:
    runtime = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    assert "-r requirements.txt" in dev
    for name in ("pytest>=", "pytest-qt>=", "ruff>=", "mypy>=", "types-psutil>=", "pyinstaller>="):
        assert name in dev
    for name in ("PySide6-Essentials", "psutil", "Pillow", "pywin32"):
        assert name in runtime
    assert "--require-hashes" in lock

    bootstrap = (ROOT / "tools" / "setup_dev_env.ps1").read_text(encoding="utf-8")
    assert "-m venv" in bootstrap
    assert "--require-hashes" in bootstrap and "requirements.lock" in bootstrap
    assert "requirements-dev.txt" in bootstrap and "requirements.txt" in bootstrap
    assert "CheckOnly" in bootstrap and "PythonExe" in bootstrap


def test_source_run_docs_and_launcher_cover_dependency_setup() -> None:
    for name in ("README.md", "README.en.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for required in (
            "setup_dev_env.ps1",
            "requirements.txt",
            "requirements-dev.txt",
            "requirements.lock",
            "3.13 x64",
        ):
            assert required in text, f"{name} 缺少 {required}"

    launcher = (ROOT / "start.bat").read_text(encoding="utf-8")
    assert ".venv\\Scripts\\pythonw.exe" in launcher
    assert "setup_dev_env.ps1" in launcher
