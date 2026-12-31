"""verify_release_trust.py - 发布门禁的可信度检查（AP143）。

检查：
  - 发布包齐全且哈希与 release/SHA256SUMS.txt 一致；
  - exe 的真实 Authenticode 状态：允许 Valid 或 NotSigned（明确记录），其他状态失败；
  - 英文文档最小集与 Issue 模板齐全，且不含开发路径 / 私钥材料；
  - winget / Scoop 清单校验通过（调用 verify_distribution）；
  - 若发布目录存在 update-manifest.json：必须签名有效、公钥受信、版本与资产哈希一致；
    若不存在：明确记录为外部密钥阻塞，允许发布，但客户端只做 SHA-256 校验；
  - 可选的信任中心截图走查产物存在且为有效图片。

用法：
  python tools/verify_release_trust.py --release-dir release/vbeta0.0.7 \
      --version beta0.0.7 --snapshot build/trust_center_snapshot.png
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import trust_center  # noqa: E402
from tools import make_update_manifest, verify_distribution  # noqa: E402
from tools.make_distribution import parse_sums  # noqa: E402

REQUIRED_ENGLISH_DOCS = (
    "README.en.md",
    "docs/en/INSTALL.md",
    "docs/en/SECURITY_PRIVACY.md",
    "docs/en/TROUBLESHOOTING.md",
    ".github/ISSUE_TEMPLATE/bug_report.md",
    ".github/ISSUE_TEMPLATE/feature_request.md",
)
_SENSITIVE_DOC_RE = re.compile(
    r"(?:[A-Za-z]:\\(?:Users|临时|My_Project|RES_cleaner))|RES_cleaner|ROADMAP_NEXT_PHASES|BEGIN (?:RSA |OPENSSH )?PRIVATE KEY",
    re.IGNORECASE,
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _infer_version(release_dir: Path) -> str:
    name = release_dir.resolve().name
    if name.startswith("v"):
        name = name[1:]
    return name


def _file_version_from_yaml(release_dir: Path, version: str) -> str:
    return f"RamC-{version}.exe"


def verify(
    release_dir: Path,
    version: str,
    *,
    manifest_path: Optional[Path] = None,
    trust_path: Optional[Path] = None,
    snapshot_path: Optional[Path] = None,
    packaging_dir: Optional[Path] = None,
    docs_root: Optional[Path] = None,
) -> Dict[str, Any]:
    release = Path(release_dir).expanduser()
    docs = Path(docs_root).expanduser() if docs_root else ROOT
    errors: List[str] = []
    notes: List[str] = []
    result: Dict[str, Any] = {
        "ok": False,
        "version": version,
        "release_dir": str(release),
        "signature_status": "",
        "signature_detail": "",
        "manifest_status": "not_provided",
        "manifest_detail": "",
        "snapshot": "",
        "errors": errors,
        "notes": notes,
    }
    sums_path = release / "SHA256SUMS.txt"
    if not sums_path.is_file():
        errors.append(f"发布目录缺少 SHA256SUMS.txt：{sums_path}")
        return result
    sums = parse_sums(sums_path)
    expected_assets = [
        f"RamC-{version}.exe",
        f"RamC-{version}-portable.zip",
        f"RamC-{version}-Setup.zip",
        f"RamC-{version}-source.zip",
    ]
    for name in expected_assets:
        path = release / name
        expected = sums.get(name, "")
        if not path.is_file():
            errors.append(f"发布目录缺少产物：{name}")
            continue
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            errors.append(f"SHA256SUMS.txt 缺少 {name} 的有效哈希")
            continue
        if _sha256_file(path) != expected:
            errors.append(f"{name} 实际哈希与 SHA256SUMS.txt 不一致")

    exe_path = release / _file_version_from_yaml(release, version)
    if exe_path.is_file():
        status, detail = trust_center.detect_authenticode_signature(exe_path)
        result["signature_status"] = status
        result["signature_detail"] = detail
        if status not in ("valid", "not_signed"):
            errors.append(f"发布 exe 的 Authenticode 状态异常：{status} {detail}".strip())
        elif status == "not_signed":
            notes.append(
                "发布 exe 未签名（NotSigned，外部 Authenticode 证书阻塞）；客户端与信任中心会如实显示"
            )
        else:
            notes.append("发布 exe Authenticode 签名有效")

    for rel in REQUIRED_ENGLISH_DOCS:
        path = docs / rel
        if not path.is_file():
            errors.append(f"缺少英文文档 / Issue 模板：{rel}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"读取 {rel} 失败：{exc}")
            continue
        if len(text.strip()) < 80:
            errors.append(f"{rel} 内容过短")
        if _SENSITIVE_DOC_RE.search(text):
            errors.append(f"{rel} 含有不应出现的开发路径或私钥信息")

    dist_errors = verify_distribution.verify(version, release, packaging_dir)
    errors.extend(dist_errors)

    candidate_manifest = (
        Path(manifest_path).expanduser() if manifest_path else (release / "update-manifest.json")
    )
    if candidate_manifest.is_file():
        ok, detail = make_update_manifest.verify_release_manifest(
            release, version, candidate_manifest, trust_path=trust_path
        )
        result["manifest_status"] = "verified" if ok else "invalid"
        result["manifest_detail"] = detail
        if not ok:
            errors.append(f"签名更新清单校验失败：{detail}")
    elif manifest_path is not None:
        errors.append(f"指定的签名更新清单不存在：{candidate_manifest}")
        result["manifest_status"] = "invalid"
    else:
        result["manifest_status"] = "not_provided"
        result["manifest_detail"] = (
            "未提供签名更新清单（等待发布方离线私钥）；客户端仅做 SHA-256 校验"
        )
        notes.append(result["manifest_detail"])

    if snapshot_path is not None:
        snap = Path(snapshot_path).expanduser()
        if not snap.is_file() or snap.stat().st_size < 4096:
            errors.append(f"信任中心截图走查文件缺失或过小：{snap}")
        else:
            try:
                header = snap.read_bytes()[:8]
            except OSError as exc:
                errors.append(f"无法读取信任中心截图：{exc}")
            else:
                if header[:8] != b"\x89PNG\r\n\x1a\n":
                    errors.append("信任中心截图不是有效 PNG")
                else:
                    result["snapshot"] = str(snap)
                    notes.append("信任中心截图走查已生成")

    result["ok"] = not errors
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="发布包可信度门禁检查")
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--version", default="")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--trust", type=Path, default=None)
    parser.add_argument("--snapshot", type=Path, default=None)
    parser.add_argument("--packaging-dir", type=Path, default=None)
    parser.add_argument("--docs-root", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    version = args.version or _infer_version(args.release_dir)
    result = verify(
        args.release_dir,
        version,
        manifest_path=args.manifest,
        trust_path=args.trust,
        snapshot_path=args.snapshot,
        packaging_dir=args.packaging_dir,
        docs_root=args.docs_root,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(
            f"发布可信度检查通过：{version}；签名状态={result['signature_status']}；"
            f"签名更新清单={result['manifest_status']}"
        )
        for note in result["notes"]:
            print(f"  · {note}")
    else:
        print(f"发布可信度检查失败（{len(result['errors'])} 项）：")
        for item in result["errors"]:
            print(f"  - {item}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
