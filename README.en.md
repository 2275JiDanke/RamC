# RamC

> Runtime memory cleanup and performance guard for AI agents, IDEs, engineering tools and design software on Windows.
>
> Version: `beta0.1.0` · License: Apache-2.0 · Platform: Windows 10 / 11 (x64)

[Download](#download) · [Upgrading](#upgrading) · [Run from source](#run-from-source) · [简体中文](README.md) · [Install / Upgrade / Uninstall](docs/en/INSTALL.md) · [Changelog](CHANGELOG.md)

## Overview

RamC manages desktop applications that use a lot of memory: AI agents (Claude Code, Cursor, Cline, Codex, OpenCode, ChatGPT, WorkBuddy and others), IDEs and editors, MATLAB, Keil, Adobe applications and other common memory-heavy tools.

It groups each application's main process and child processes, reclaims idle working-set memory, and can free memory for a running game, local agent or engineering tool. RamC does not terminate processes, inject DLLs, read conversation content, or upload telemetry.

## Features

- **Application rules**: 125 built-in rules for memory-heavy apps across AI assistants, IDEs, engineering tools, design software, browsers, office and communication apps, games, cloud storage and containers. Rules can match process names, command lines, install paths, publishers, parent processes and process trees; custom rules and a local large-memory app discovery dialog are included.
- **Memory cleanup**: L1 working-set trimming works without administrator rights; optional L2 system-level cleanup is available. Per-app memory limits trigger cleanup when exceeded, with idle-CPU checks, foreground skipping and read-back verification.
- **Performance guard / global pressure mode**: mark any managed app (game, local agent, MATLAB, IDE, etc.) as a protected target. While it runs, other apps are bounded and trimmed with hysteresis and cooldowns. Global pressure mode applies per-app and total budgets to all other processes. Processes are never terminated.
- **First-run wizard**: five steps for language, appearance, background startup, usage scenarios and first action. Every step can be skipped or filled automatically.
- **Interface and themes**: Simplified Chinese, Traditional Chinese, English and Japanese, switchable at runtime; Minimal and Classic Glow styles with eight color palettes including Ink and Neon Violet.
- **Monitoring and reports**: tray mode, threshold alerts, fullscreen / meeting / presentation / lock-screen avoidance, scheduled cleanup, local history, weekly and monthly reports, and CSV / Markdown / HTML export.
- **Other tools**: rule import/export with optional RSA-signed packs, whitelisted disk cache cleanup, startup impact assessment with reversible disabling, and local model status for Ollama / LM Studio / ComfyUI (fixed `127.0.0.1` endpoints only).
- **MCP server**: `RamC --mcp` or `python -m app.mcp_server` exposes 5 read-only tools and 2 controlled write tools over stdio. Disabled by default; write tools require separate permission in Settings → Runtime → Maintenance → About & Trust → Agent Integration (MCP). No listening ports, no network, and calls are logged to local `mcp_audit.jsonl`.
- **Command line**: `--scan`, `--trim`, `--guard-status`, `--export-*`, `--data-dir` and other options for scripting.

## Download

| File | Purpose |
| --- | --- |
| `RamC-beta0.1.0-Setup.zip` | Installer package containing `RamC-beta0.1.0-Setup.exe` |
| `RamC-beta0.1.0-portable.zip` | Portable build; extract and run `RamC/RamC.exe` |
| `RamC-beta0.1.0.exe` | Single-file build; double-click to run |
| `RamC-beta0.1.0-source.zip` | Matching source code |
| `SHA256SUMS.txt` | SHA-256 hashes and sizes for the files above |

Verify downloads before running:

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-beta0.1.0.exe
Get-Content .\SHA256SUMS.txt
Get-AuthenticodeSignature .\RamC-beta0.1.0.exe | Format-List Status, StatusMessage
```

> **Signature status: `NotSigned`**. Current builds do not carry an Authenticode certificate, so Windows may show "Unknown publisher" or a SmartScreen warning. Download only from the official release page and compare `SHA256SUMS.txt`.

If the release includes `update-manifest.json`, the installed build verifies its RSA signature and the downloaded asset hash before installing. Without a signed manifest, only SHA-256 is verified and the UI states that explicitly.

## Install and first run

- **Installer (recommended)**: extract `RamC-beta0.1.0-Setup.zip`, run `RamC-beta0.1.0-Setup.exe`, and follow the prompts.
- **Portable**: extract `RamC-beta0.1.0-portable.zip` to a writable folder and run `RamC\RamC.exe`. Use `--data-dir <folder>` or `RAMC_DATA_DIR` to keep data next to the program.
- **Single-file**: run `RamC-beta0.1.0.exe` directly.

The first launch opens a five-step wizard for language, appearance, background startup, usage scenarios and first action. Choices are saved together at the end and can be changed later in Settings. See [Install / Upgrade / Uninstall](docs/en/INSTALL.md) for silent install flags and uninstall steps.

## Upgrading

You can upgrade directly from `beta0.0.1` or any `beta0.0.x` build. Existing settings, rules, history and MCP configuration are preserved:

- **Installer**: exit all RamC instances, run `RamC-beta0.1.0-Setup.exe`, and install over the previous directory. The configuration schema migrates to v14 automatically.
- **Portable / single-file**: exit RamC, replace the program files, and keep the existing data folder. If you use `--data-dir`, point the new build at the same folder.
- Back up `%APPDATA%\RamC` and `%LOCALAPPDATA%\RamC` (or your custom data folder) before upgrading if you want a rollback copy.

See [Release Notes](docs/RELEASE_NOTES.md) for changes since `beta0.0.1` and [Changelog](CHANGELOG.md) for the full version history.

## Run from source

The installer, portable and single-file builds already bundle the Python runtime; end users do not need to install Python or any dependency. This section is only for running from source, development and packaging.

**Requirements**

- Windows 10 22H2 or later / Windows 11 (x64)
- 64-bit Python 3.11 or later; 3.13 x64 is recommended and matches the release build. Download: <https://www.python.org/downloads/windows/>
- Runtime dependencies (`requirements.txt`): `PySide6-Essentials`, `psutil`, `Pillow`, `pywin32`. Network access is only needed while installing dependencies.
- Development and build dependencies (`requirements-dev.txt`): `pytest`, `pytest-qt`, `ruff`, `mypy`, `types-psutil`, `pyinstaller`
- `requirements.lock` is a fully hashed lockfile for Windows x64 + CPython 3.13. Python 3.11 / 3.12 should use `requirements.txt` or `requirements-dev.txt`.

**Option 1: create the environment and install dependencies (recommended)**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\setup_dev_env.ps1 -Dev
.\start.bat
```

The script locates Python, creates `.venv` and installs dependencies. Omit `-Dev` to install runtime dependencies only. Use `-PythonExe "C:\Path\python.exe"` to select a specific interpreter, or `-CheckOnly` to preview the install plan.

**Option 2: manual setup**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock   # Python 3.13 x64
# On Python 3.11 / 3.12 use instead: python -m pip install -r requirements.txt
python main.py
```

Verify the environment:

```powershell
python main.py --version
python -c "import PySide6, psutil, PIL, win32api; print('ok')"
```

Common commands:

```powershell
python main.py --version
python main.py --scan --json
python main.py --trim --agent doubao --layer l1 --apply
python main.py --guard-status --json
python main.py --export-scan .\scan.csv
python main.py --data-dir D:\Portable\RamC
python main.py --lang en
python main.py --mcp
```

### Development checks

```powershell
python -m ruff check .
python -m mypy app
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q
python tools\i18n_audit.py
```

Release build (pass `-PythonExe` to choose an interpreter; otherwise the script checks the active virtual environment, common install locations, then PATH):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\release_all.ps1
```

## Data and privacy

- Local-first: no telemetry, no account, no reading of conversation content. Network access happens only when you check or download an update or open external links.
- Settings, history, logs, rules and backups live under `%APPDATA%\RamC` and `%LOCALAPPDATA%\RamC`; override with `--data-dir` or `RAMC_DATA_DIR`.
- Local model status uses fixed `127.0.0.1` endpoints only, without system proxy or redirects.
- Diagnostic bundles are created only on manual export and are redacted before saving; review them before sharing. See [Security & Privacy](docs/en/SECURITY_PRIVACY.md), [Privacy](docs/PRIVACY.md) and [Threat Model](docs/THREAT-MODEL.md).

## Feedback

- **Issues**: [GitHub Issues](https://github.com/2275JiDanke/RamC/issues). Include the RamC version, Windows version and reproduction steps. Report security issues privately as described in [SECURITY.md](SECURITY.md).
- **QQ group**: `121280571`
- **Telegram group**: <https://t.me/RamC_11223>

The same feedback entries are available in Settings. If RamC is useful to you, you can support the project from the [GitHub project page](https://github.com/2275JiDanke/RamC).

## Security

- Permission model, vulnerability reporting, release verification and known limitations: [SECURITY.md](SECURITY.md) and [Security & Privacy](docs/en/SECURITY_PRIVACY.md).
- Threat model and residual risks: [docs/THREAT-MODEL.md](docs/THREAT-MODEL.md).
- Dependency and security baseline: [docs/SECURITY_BASELINE.md](docs/SECURITY_BASELINE.md).

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Design ideas for process-tree grouping and monitoring layout were inspired by [Argus](https://github.com/Ray-lea/Argus); this project is an independent Python / PySide6 implementation and does not copy its code.
