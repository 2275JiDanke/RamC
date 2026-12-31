"""update_sign.py - RamC 签名更新清单的本地生成 / 签名 / 验签工具。

用法：
  python tools/update_sign.py generate-key private.json --public public.json [--force]
  python tools/update_sign.py build --version 0.61.0 --asset dist/RamC-0.61.0.exe \
      --private private.json --out manifest.json [--kind exe] [--channel stable] [--notes ...]
  python tools/update_sign.py sign manifest-unsigned.json --private private.json --out manifest.json
  python tools/update_sign.py verify manifest.json [--asset dist/RamC-0.61.0.exe] [--json]

私钥只留在发布者本机，绝不随程序或清单分发；RamC 本体只做纯 Python 验签。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import safe_fs  # noqa: E402
from app.core import update as upd  # noqa: E402
from app.core.safe_json import load_json_file  # noqa: E402
from tools import key_guard  # noqa: E402


def _backup_existing(path: Path) -> Optional[Path]:
    """覆盖前把已有文件备份为不重名的 .bak（收紧为仅当前用户可读写）。"""
    return key_guard.backup_private_file(path)


def generate_key(private_path: Path, public_path: Optional[Path], *, force: bool = False) -> int:
    if private_path.exists() and not force:
        print(
            f"私钥已存在：{private_path}；为避免覆盖发布签名密钥，已拒绝生成。"
            "确需覆盖请加 --force（覆盖前会先备份原文件）"
        )
        return 1
    if public_path is not None and public_path.exists() and not force:
        print(
            f"公钥已存在：{public_path}；为避免覆盖已有公钥，已拒绝生成。"
            "确需覆盖请加 --force（覆盖前会先备份原文件）"
        )
        return 1
    try:
        from cryptography.hazmat.primitives.asymmetric import rsa
    except Exception as exc:  # noqa: BLE001
        print(f"生成密钥需要安装 cryptography：{exc}")
        return 1
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    numbers = private_key.private_numbers()
    public = numbers.public_numbers
    payload = {
        "n": format(public.n, "x"),
        "e": format(public.e, "x"),
        "d": format(numbers.d, "x"),
    }
    try:
        private_backup = _backup_existing(private_path)
        public_backup = _backup_existing(public_path) if public_path is not None else None
    except OSError as exc:
        print(f"备份已有密钥失败，未改动原文件：{exc}")
        return 1
    try:
        key_guard.write_private_text(private_path, json.dumps(payload, indent=2))
    except OSError as exc:
        print(f"写入私钥失败（未以宽松权限落盘）：{exc}")
        return 1
    if private_backup is not None:
        print(f"已备份原私钥 → {private_backup}")
    print(f"已生成 RSA-3072 私钥 → {private_path}（请妥善保管，不要发给别人）")
    if public_path is not None:
        public_payload = {
            "_comment": "RamC 更新验签公钥（公开分发；用 --trust-update-key 加入本机信任表）",
            "label": "RamC Release",
            "n": format(public.n, "x"),
            "e": format(public.e, "x"),
        }
        try:
            public_target = safe_fs.absolute_local_path(Path(public_path).expanduser())
            if not safe_fs.is_plain_dir_no_reparse(public_target.parent):
                safe_fs.ensure_plain_dir(public_target.parent)
            safe_fs.write_new_atomic_no_follow(
                public_target, json.dumps(public_payload, indent=2), mode=0o644
            )
        except (OSError, ValueError) as exc:
            print(f"写入公钥失败：{exc}")
            return 1
        if public_backup is not None:
            print(f"已备份原公钥 → {public_backup}")
        key_id = upd._normalize_public_key({"n": public_payload["n"], "e": public_payload["e"]})[
            "key_id"
        ]
        print(f"已导出公钥 → {public_path}（key_id={key_id}）")
    return 0


def _load_json(path: Path) -> Dict[str, Any]:
    raw, error = load_json_file(
        path,
        max_bytes=4 * 1024 * 1024,
        max_depth=16,
        prefix=f"{path} 读取失败：",
    )
    if error:
        raise ValueError(error)
    if not isinstance(raw, dict):
        raise ValueError(f"{path} 顶层必须是 JSON 对象")
    return raw


def build_signed(args: argparse.Namespace) -> int:
    try:
        assets_raw: List[Path] = list(args.asset or [])
        if not assets_raw:
            raise upd.UpdateError("至少需要一个 --asset")
        kinds = list(args.kind or [])
        if kinds and len(kinds) != len(assets_raw):
            raise upd.UpdateError("--kind 数量必须与 --asset 一致")
        assets = upd.assets_from_paths(assets_raw, kinds or None)
        manifest = upd.build_manifest(
            args.version,
            assets,
            channel=args.channel,
            notes=args.notes or "",
        )
        private_key = _load_json(args.private)
        signed = upd.sign_manifest(manifest, private_key)
        saved = upd.write_manifest(signed, args.out)
    except (OSError, ValueError, upd.UpdateError) as exc:
        print(f"生成清单失败：{exc}")
        return 1
    print(f"已生成签名更新清单 → {saved}")
    print(
        f"版本：{signed['version']}  资产：{len(signed['assets'])} 个  key_id={signed['signature']['key_id']}"
    )
    return 0


def sign_manifest(args: argparse.Namespace) -> int:
    try:
        manifest = _load_json(args.manifest)
        private_key = _load_json(args.private)
        signed = upd.sign_manifest(manifest, private_key)
        saved = upd.write_manifest(signed, args.out)
    except (OSError, ValueError, upd.UpdateError) as exc:
        print(f"签名失败：{exc}")
        return 1
    print(f"已签名 → {saved}（key_id={signed['signature']['key_id']}）")
    return 0


def verify_manifest(args: argparse.Namespace) -> int:
    preview = upd.load_manifest(args.manifest)
    check: Optional[upd.AssetCheck] = None
    if args.asset:
        check = upd.verify_asset(preview, args.asset) if preview.ok else None
    ok = preview.ok and preview.can_apply and preview.is_newer and (check is None or check.ok)
    if args.json:
        payload: Dict[str, Any] = {
            "ok": preview.ok,
            "can_apply": preview.can_apply,
            "is_newer": preview.is_newer,
            "error": preview.error,
            "version": preview.version,
            "signature_status": preview.signature_status,
            "signature_detail": preview.signature_detail,
            "signer_key_id": preview.signer_key_id,
            "assets": preview.assets,
            "warnings": preview.warnings,
            "applicable": ok,
        }
        if check is not None:
            payload["asset_check"] = {
                "ok": check.ok,
                "error": check.error,
                "name": check.name,
                "sha256": check.sha256,
                "size": check.size,
            }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if preview.version:
            print(f"版本：{preview.version}（当前 {upd.APP_VERSION}）")
        print(f"签名：{preview.signature_detail}")
        if preview.error:
            print(f"错误：{preview.error}")
        if check is not None:
            print("资产校验通过" if check.ok else f"资产校验失败：{check.error}")
        for warning in preview.warnings:
            print(f"注意：{warning}")
        print("结论：可用于手动确认更新" if ok else "结论：不可用于更新")
    return 0 if ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="RamC 签名更新清单工具")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate-key", help="生成 RSA-3072 密钥对（需要 cryptography）")
    gen.add_argument("private", type=Path)
    gen.add_argument("--public", type=Path, default=None)
    gen.add_argument(
        "--force", action="store_true", help="覆盖已有私钥/公钥（覆盖前先备份为 .bak）"
    )
    build = sub.add_parser("build", help="扫描资产并生成签名更新清单")
    build.add_argument("--version", required=True)
    build.add_argument("--asset", action="append", type=Path, required=True)
    build.add_argument("--kind", action="append", choices=list(upd.ASSET_KINDS), default=None)
    build.add_argument("--channel", default="stable")
    build.add_argument("--notes", default="")
    build.add_argument("--private", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    sign = sub.add_parser("sign", help="给未签名更新清单追加签名")
    sign.add_argument("manifest", type=Path)
    sign.add_argument("--private", type=Path, required=True)
    sign.add_argument("--out", type=Path, required=True)
    verify = sub.add_parser("verify", help="校验更新清单、签名与可选资产")
    verify.add_argument("manifest", type=Path)
    verify.add_argument("--asset", type=Path, default=None)
    verify.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "generate-key":
        return generate_key(args.private, args.public, force=args.force)
    if args.command == "build":
        return build_signed(args)
    if args.command == "sign":
        return sign_manifest(args)
    return verify_manifest(args)


if __name__ == "__main__":
    raise SystemExit(main())
