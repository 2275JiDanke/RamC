# RamC

> **Runtime memory cleanup and performance guard for AI agents, IDEs, engineering tools and design suites on Windows**
>
> Version: `beta0.1.0` · License: Apache-2.0 · Platform: Windows 10 / 11 (x64) · Project: <https://github.com/2275JiDanke/RamC>

[简体中文](README.md) · [Installation / Upgrade / Uninstall](docs/en/INSTALL.md) · [Security & Privacy](docs/en/SECURITY_PRIVACY.md) · [Troubleshooting](docs/en/TROUBLESHOOTING.md)

RamC is a local-first Windows utility that groups processes of memory-heavy applications — AI agents (Claude Code, Cursor, Cline, Codex, OpenCode, ChatGPT, WorkBuddy and others) as well as MATLAB, PyCharm, CLion, IntelliJ IDEA, VS Code, Visual Studio, Keil and Adobe applications — and reclaims idle working-set memory without terminating processes.

## Highlights

- **Managed applications**: built-in profiles for AI agents and common memory-heavy apps, custom rules, category filters and process-tree grouping.
- **Safe cleanup**: L1 working-set trimming (works without administrator rights) and optional L2 system-level cleanup; per-app thresholds with idle-CPU checks, foreground skipping and post-clean read-back verification.
- **Performance guard / global pressure mode**: mark any managed app (a game, local agent, MATLAB or IDE) as an unlimited protected target; while it runs, other apps are bounded and trimmed with hysteresis, cooldowns and rate limits. Processes are never terminated and nothing is injected.
- **App profiles v1**: 49 built-in profiles across 12 categories (agents, IDEs, engineering/design tools, browsers, office/communication, gaming, containers, cloud storage and live tools). Shared hosts, anti-cheat, database/compiler helpers and protected child processes are excluded from automatic trimming by default. Guard targets support search, category filters, sorting and one-click foreground protection; unmatched high-memory processes can be converted into managed rules in one click.
- **Monitoring, history and reports**: tray mode, threshold alerts, scene avoidance (fullscreen, meeting, presentation, lock screen), scheduled cleanup, local history, trend data and CSV / Markdown / HTML exports.
- **Workload awareness, schedules and low-spec mode**: guard reclaim pauses under high system load, audio playback, battery power or missing telemetry; work-hours and game-hours pause windows support overnight ranges and weekdays-only mode; low-spec / power-saving mode lowers scan frequency and UI overhead and shows own usage against budgets. Two consecutive own CPU or scan-time budget overruns trigger a 180-second soft degrade and recover automatically.
- **Deep self-use stability**: workload activity tracking keeps counting on high-frequency scan cache hits; outcome explanations list only apps actually skipped and running in that cleanup; diagnostic previews match the exported archive exactly.
- **Outcome explanations and diagnostic preview**: result cards explain skipped processes and reasons with a 24-hour limited skip option; reports and history include a local value explanation; diagnostic exports can be previewed and limited item by item, with path/user-name items clearly marked as redacted.
- **Rule packs and enterprise policy**: rule import/export, optional RSA-signed rule packs and machine-level policy with signature verification.
- **Disk cleanup and startup management**: whitelisted cache scan (moves items to the Recycle Bin by default), startup impact assessment and reversible disabling.
- **Four UI languages**: Simplified Chinese, Traditional Chinese, English and Japanese, switchable at runtime.
- **CLI and portable mode**: `--scan`, `--trim`, `--export-*`, `--data-dir` and more.
- **Local MCP server (Agent integration)**: `RamC --mcp` or `python -m app.mcp_server` exposes 5 read-only tools (status, managed apps, process explanation, cleanup preview, guard status) and 2 controlled write tools (safe L1 background trim, set guard focus target) over stdio. Disabled by default, read-only when enabled; write tools require a second permission in Settings → Runtime → Maintenance → About & Trust → Agent integration (MCP). No ports, no network, and every call is written to local `mcp_audit.jsonl`.
- **Built-in trust center**: Settings → Runtime → Maintenance → About & Trust shows version, build type, real Authenticode signature status (including an explicit `NotSigned` result), update source, trusted update keys, effective policy, data directories and diagnostic bundle contents.
- **Online update and community**: installed builds can check GitHub Releases, verify SHA-256 and optionally a signed update manifest, then install after explicit confirmation. Portable and single-file builds direct you to the release page. Feedback, QQ group, Telegram group and donation links are in Settings.

## Requirements

- **Run**: Windows 10 22H2 or later / Windows 11 (x64)
- **From source**: Python 3.11+ (3.13 recommended)
- **Dependencies**: PySide6-Essentials, psutil, Pillow, pywin32

## Download and verify

Each release contains:

| File | Purpose |
| --- | --- |
| `RamC-beta0.1.0.exe` | Single-file build; double-click to run |
| `RamC-beta0.1.0-portable.zip` | Portable folder build; extract and run `RamC/RamC.exe` |
| `RamC-beta0.1.0-Setup.zip` | Installer package containing `RamC-beta0.1.0-Setup.exe` |
| `RamC-beta0.1.0-source.zip` | Matching source code |
| `SHA256SUMS.txt` | SHA-256 hashes and byte sizes for the files above |

Verify downloads before running:

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-beta0.1.0.exe
Get-Content .\SHA256SUMS.txt
```

To verify the Windows signature status:

```powershell
Get-AuthenticodeSignature .\RamC-beta0.1.0.exe | Format-List Status, StatusMessage, SignerCertificate
```

> **Signature status: `NotSigned`** unless the release notes state otherwise. Public beta builds do not currently carry an Authenticode certificate, so Windows may show "Unknown publisher" or a SmartScreen warning. Download only from the official release page, compare `SHA256SUMS.txt`, and never bypass a security warning for a file from an untrusted source.

If a release includes `update-manifest.json`, the installed build verifies the RSA signature of that manifest and the hash of the downloaded asset before installing. Without a signed manifest, only the SHA-256 check is performed and the UI says so explicitly.

## Install

Choose one of:

- **Installer (recommended)**: extract `RamC-beta0.1.0-Setup.zip`, run `RamC-beta0.1.0-Setup.exe`, then follow the prompts.
- **Portable**: extract `RamC-beta0.1.0-portable.zip` to a folder you control (for example `D:\Tools\RamC`) and run `RamC\RamC.exe`.
- **Single-file**: run `RamC-beta0.1.0.exe` directly.
- **Package managers**: `winget install RamC.RamC` or `scoop install ramc` (availability depends on upstream review / bucket configuration).

See [Installation / Upgrade / Uninstall](docs/en/INSTALL.md) for silent install flags, upgrade paths and uninstall steps.

## Run from source

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock
python main.py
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

### Developer checks

```powershell
python -m ruff check .
python -m mypy app
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q
python tools\i18n_audit.py
python tools\static_guard.py
```

## Data and privacy

- Local-first: no telemetry, no account, no automatic upload of usage data or crash reports, and no reading of conversation content in agents or other apps.
- Network access occurs only when you explicitly check or download an update, or open GitHub / community links.
- Settings, rules, history, logs and backups are stored under `%APPDATA%\RamC` and `%LOCALAPPDATA%\RamC`; override with `--data-dir` or `RAMC_DATA_DIR`.
- Diagnostic bundles are created only when you export them, are redacted before export, and should still be reviewed before sharing.
- Details: [Security & Privacy](docs/en/SECURITY_PRIVACY.md), [Chinese privacy statement](../docs/PRIVACY.md) and [Threat model](../docs/THREAT-MODEL.md).

## Community and feedback

- GitHub issues: <https://github.com/2275JiDanke/RamC/issues>
- Telegram group: <https://t.me/RamC_11223>
- QQ group: `121280571`
- Supporting the project: see the donation link on the GitHub project page.

When reporting a problem, use the issue templates and attach a redacted diagnostic bundle from Settings → Diagnostics only after reviewing it.

## License

Apache License 2.0. See [LICENSE](../LICENSE).