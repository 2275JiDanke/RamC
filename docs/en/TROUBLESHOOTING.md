# Troubleshooting

Start with **Settings → Runtime → Maintenance → Self-check** and **About & Trust**. You can export a redacted diagnostic bundle from **Settings → Runtime → Maintenance → Diagnostics** and review it before sharing.

## The app does not start or exits immediately

- Confirm Windows 10 22H2+ / Windows 11 x64.
- Check whether another RamC instance is already running in the tray or Task Manager. Exit it and try again.
- Run from a terminal to capture errors: `RamC.exe --version` or `python main.py --version`.
- Check logs under `%LOCALAPPDATA%\RamC\logs` (or your `--data-dir` folder).
- If an update was interrupted, reinstall the matching Setup.exe or replace the portable folder with a fresh extraction.

## Permission errors or features require administrator rights

- L1 working-set cleanup works as a normal user. L2 system-level cleanup, machine-wide installs and machine policy deployment require administrator rights.
- If a scan reports access denied for a protected process, run RamC as administrator only when you understand the risk; otherwise exclude that process or keep normal-user mode.
- Online updates are intentionally disabled in elevated instances. Exit the administrator instance and start RamC normally to update, or use the signed local update channel.

## Cleanup reports little or no memory reclaimed

- Windows may immediately refault pages that a process is actively using. Idle apps usually show the largest drop.
- Ensure the target app is covered by a managed-app rule and that the correct category is enabled.
- Use **Trim layer: L1** first. L2 results depend on Windows memory management and process privileges.
- Performance guard and global pressure mode are soft budgets with cooldowns and rate limits; they do not enforce a hard cap and never kill processes.
- Check **History** for before/after read-back values, and make sure the process was not skipped because it was foreground or busy.

## Guard or scene avoidance does not trigger

- Verify the guard is enabled and the protected target matches a managed app (name, path or command-line rule).
- Fullscreen / meeting / presentation / lock-screen avoidance can pause guard actions by design. Check the current scene state on the dashboard.
- Confirm scheduled cleanup is enabled if you expect periodic runs.

## Online update fails

- **Network error / timeout**: check your connection, proxy and firewall; the updater only allows HTTPS to GitHub hosts.
- **No release / up to date**: the GitHub release must contain a matching Setup package and `SHA256SUMS.txt`.
- **SHA-256 mismatch**: the download is corrupted or replaced; RamC deletes it. Try again and verify `SHA256SUMS.txt` manually.
- **Signed manifest untrusted**: the release contains `update-manifest.json`, but its public key is not in your local trust table. Verify the key fingerprint with the publisher, then import it:

```powershell
RamC.exe --trust-update-key <public-key.json>
```

- **Portable / single-file build**: in-app updating is intentionally disabled. Use **Open GitHub release page** and replace the files manually.
- **Installer does not start after download**: make sure no other RamC instance is running and review the update install log in the updates directory under `%LOCALAPPDATA%\RamC`.

## winget or Scoop installation issues

- `winget` and `Scoop` manifests live under `packaging/` in the repository. They require upstream acceptance or a Scoop bucket before the short install commands work everywhere.
- Validate manifests against the release assets:

```powershell
python tools\verify_distribution.py --version <version> --release-dir release\v<version>
```

- If a package manager still points to an older version, wait for the upstream manifest update or install the official release package directly.

## Interface language or fonts look wrong

- Switch language in **Settings → Appearance → Language & Reset**. Supported UI languages are Simplified Chinese, Traditional Chinese, English and Japanese.
- If a translated label is missing after switching, reopen Settings; report any residual text in the issue tracker with a screenshot.
- On high-DPI displays, adjust font size and density in **Settings → Appearance**.

## Antivirus or SmartScreen warnings

- Public beta packages are not Authenticode-signed, so SmartScreen may warn about an unknown publisher.
- Verify SHA-256 against `SHA256SUMS.txt` and check **About & Trust** for the reported signature status. Do not disable security software globally.

## Collecting a diagnostic bundle

1. Open **Settings → Runtime → Maintenance → Diagnostics**.
2. Export the bundle to a local folder.
3. Open the archive and review its contents: `summary.txt`, `doctor.json`, redacted `config.json`, scan / history summaries, `trend.json` and recent log tails.
4. Remove anything you do not want to share, then attach it to a GitHub issue using the bug report template.