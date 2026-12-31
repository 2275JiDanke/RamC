# Installation, Upgrade and Uninstall

RamC supports Windows 10 22H2+ and Windows 11 (x64). Pick the package that matches how you want to use it.

## 1. Choose a package

| Package | Best for | Update behavior |
| --- | --- | --- |
| `RamC-<version>-Setup.zip` → Setup.exe | Everyday use, Start Menu integration, in-app updates | Installed build can download, verify and install updates after confirmation |
| `RamC-<version>-portable.zip` | USB drives, per-folder installs, testing | Links to the GitHub release page; update manually |
| `RamC-<version>.exe` | Quick single-file usage | Links to the GitHub release page; update manually |

## 2. Install

### Installer (recommended)

1. Extract `RamC-<version>-Setup.zip`.
2. Run `RamC-<version>-Setup.exe`.
3. Choose the install directory and whether to create shortcuts, then finish.
4. Start RamC from the Start Menu or the installed `RamC.exe`.

Silent / scripted installation:

```powershell
# Per-user install
.\RamC-<version>-Setup.exe --silent --dir "D:\Tools\RamC" --log "D:\Tools\RamC-install.log"

# Machine-wide install (run from an elevated terminal)
.\RamC-<version>-Setup.exe --silent --machine --dir "C:\Program Files\RamC" --prepare-policy-dir --log "C:\ProgramData\RamC-install.log"
```

- `--silent` runs without UI.
- `--dir <path>` selects the installation directory.
- `--no-shortcuts` skips Start Menu / Desktop shortcuts.
- `--machine` installs for all users (requires administrator rights).
- `--prepare-policy-dir` pre-creates the protected machine policy directory.
- `--log <path>` writes an installation log.

For silent upgrades, stop running RamC instances first, then run the new Setup.exe with the same `--dir` and `--silent` options.

### Portable

1. Extract `RamC-<version>-portable.zip` to a writable folder.
2. Run `RamC\RamC.exe`.
3. To keep settings and history next to the app, launch with:

```powershell
.\RamC\RamC.exe --data-dir "D:\Tools\RamC\data"
```

You can also set the environment variable `RAMC_DATA_DIR` to the same effect.

### Single-file

Run `RamC-<version>.exe` directly. Settings and history use the standard per-user data folders unless `--data-dir` or `RAMC_DATA_DIR` is set.

### winget and Scoop

The repository contains ready-to-submit manifests under `packaging/winget` and `packaging/scoop`. Once accepted by the upstream repositories or a Scoop bucket, install with:

```powershell
winget install RamC.RamC
scoop install ramc
```

Until then, use the official GitHub release packages. Validate any local manifests with:

```powershell
python tools\verify_distribution.py --version <version> --release-dir release\v<version>
```

## 3. Upgrade

- **Installed build**: open Settings → Runtime → Maintenance → Software Updates and click **Check online update**. The installer is checked against `SHA256SUMS.txt`; if the release includes `update-manifest.json`, the signed update manifest is verified as well. Installation only starts after you confirm and the app exits.
- **Portable / single-file build**: download the new archive from the GitHub release page and replace the old files. Keep your `--data-dir` folder unchanged to retain settings.
- **Silent upgrade**: stop RamC, run the new Setup.exe with `--silent` and the original `--dir` / `--machine` options.
- **Data compatibility**: settings and history are migrated automatically when needed. Back up `%APPDATA%\RamC` and `%LOCALAPPDATA%\RamC` (or your `--data-dir`) before large version jumps.

If a release page provides `update-manifest.json` but the signing key is not trusted on your PC, RamC refuses to install and asks you to verify and import the public key first (`--trust-update-key`). It never treats an unsigned or untrusted file as verified.

## 4. Uninstall

### Installed build

1. Open Windows Settings → Apps → Installed apps, select **RamC**, and choose **Uninstall**; or run the uninstaller in the installation directory.
2. Remove your local data manually if desired:

```powershell
Remove-Item -Recurse -Force "$env:APPDATA\RamC"
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\RamC"
```

An administrator who deployed machine-level policy may also remove `%ProgramData%\RamC` after confirming no other users need it.

### Portable / single-file build

1. Exit RamC from the tray icon.
2. Delete the extracted folder or the single `.exe`.
3. Delete your chosen `--data-dir` folder if you no longer need settings and history.

## 5. Verify a download

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-<version>.exe
Get-Content .\SHA256SUMS.txt
Get-AuthenticodeSignature .\RamC-<version>.exe | Format-List Status, StatusMessage
```

Expected results:

- The SHA-256 matches `SHA256SUMS.txt`.
- `Get-AuthenticodeSignature` returns `Valid` for a signed build or `NotSigned` for unsigned public beta builds. `NotSigned` is shown explicitly in **Settings → Runtime → Maintenance → About & Trust**; it is never displayed as signed.
- If a release includes `update-manifest.json`, you can validate it with:

```powershell
python tools\make_update_manifest.py --verify release\v<version>\update-manifest.json --release-dir release\v<version> --version <version> --trust <path-to-update-trust.json>
```

## 6. Troubleshooting installs

- **SmartScreen / Unknown publisher**: expected for unsigned builds; confirm the hash and publisher before running.
- **Installer blocked by antivirus**: verify the hash; submit a false-positive report to your security vendor if needed.
- **"Another instance is running"**: exit RamC from the tray, then retry the installer or uninstaller.
- **Permission error under Program Files**: install per-user or run the installer as administrator with `--machine`.
- See [Troubleshooting](TROUBLESHOOTING.md) for more.