# Security and Privacy

RamC is designed as a local-first utility. It does not include telemetry, crash reporting, cloud accounts or background uploads.

## Privacy statement

- **No telemetry**: RamC does not upload usage statistics, diagnostics, crash reports or process data.
- **Local data**: settings, rules, cleanup history, trend samples, notifications and logs stay on your computer.
- **No conversation access**: RamC does not read or transmit chat content from AI agents or other applications. It only queries process metadata such as PID, executable name, command line, working set and CPU time for memory management.
- **Explicit network access**: network requests happen only when you check or download an online update, or click an external link (GitHub, QQ group, Telegram group, donation page).
- **Redacted diagnostics**: diagnostic bundles are generated only on demand, redact usernames, home paths, hostnames and common secret patterns, and should still be reviewed before sharing.

### Where data is stored

| Data | Default location |
| --- | --- |
| Settings, rules, backups | `%APPDATA%\RamC` |
| History, trends, logs, update audit | `%LOCALAPPDATA%\RamC` |
| Machine-level policy (administrator deployment only) | `%ProgramData%\RamC` |
| Portable mode | directory passed to `--data-dir` or set in `RAMC_DATA_DIR` |

You can inspect the effective directories in **Settings → Runtime → Maintenance → About & Trust**.

## Update trust model

Online updates check GitHub Releases over HTTPS with a host allowlist. Every downloadable asset is verified against `SHA256SUMS.txt`.

If the release also publishes `update-manifest.json`:

1. RamC loads the manifest and verifies its RSA signature.
2. The signing public key must be present in the local update trust table; otherwise the update is refused with an explanation.
3. The manifest version must match the release version.
4. The downloaded asset's size and SHA-256 must match the manifest.

If no signed manifest is published, the UI explicitly says that only SHA-256 verification was performed. An unsigned manifest is never treated as verified. Administrator instances refuse online updates and must use the local signed update channel or a manual download.

### Verify a release yourself

```powershell
Get-FileHash -Algorithm SHA256 .\RamC-<version>.exe
Get-Content .\SHA256SUMS.txt
Get-AuthenticodeSignature .\RamC-<version>.exe | Format-List Status, StatusMessage, SignerCertificate
```

> Public beta releases are currently **NotSigned** (no Authenticode certificate). The trust center reports the real status from Windows and never labels an unsigned binary as signed. Authenticode signing, timestamping and SmartScreen reputation depend on the publisher obtaining and securely storing a code-signing certificate.

## Built-in safety boundaries

- RamC never terminates processes and does not inject code or drivers.
- Cleanup uses working-set trimming and soft budgets; it is not a hard memory limit.
- Cleanup targets are bound to process creation time to avoid acting on a reused PID.
- File operations use no-follow checks, bounded reads and atomic writes; exports and diagnostics are written only to user-selected locations.
- Enterprise policy and rule packs can be RSA-signed. Invalid, unsigned (when enforcement is required) or untrusted signatures fail closed.
- The local model view only contacts fixed `127.0.0.1` endpoints and ignores system proxies and redirects.

## Reporting a security issue

Please do not publish exploit details in a public issue before a fix is available. Use GitHub's private vulnerability reporting / Security Advisory feature on the project page, or contact the maintainer through the community links listed in the README. Include:

- RamC version and build type (shown in About & Trust)
- Steps to reproduce and expected vs actual behavior
- Relevant logs or a redacted diagnostic bundle (never include private keys, tokens or personal data)

See the Chinese [threat model](../THREAT-MODEL.md), [security baseline](../SECURITY_BASELINE.md) and [privacy statement](../PRIVACY.md) for deeper detail.