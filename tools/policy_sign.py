"""policy_sign.py - RamC 企业策略管理员签名 / 信任 / 校验工具。

用法：
  python tools/policy_sign.py generate-key private.json --public public.json [--force]
  python tools/policy_sign.py sign policy.json --private private.json --out policy.signed.json \
      [--revision 2]
  python tools/policy_sign.py verify policy.signed.json [--trust policy_trust.json] [--json]
  python tools/policy_sign.py trust-key public.json [--store policy_trust.json] [--label ...]

私钥只留在管理员本机，绝不随策略或程序分发；RamC 本体只做纯 Python 验签。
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

from app.core import policy as pol  # noqa: E402
from app.core import safe_fs  # noqa: E402
from app.core.safe_json import load_json_file  # noqa: E402
from tools import key_guard  # noqa: E402


def _load_object(path: Path, label: str) -> Dict[str, Any]:
    raw, error = load_json_file(
        path, max_bytes=pol.MAX_POLICY_BYTES, max_depth=12, prefix=f"{label}读取失败："
    )
    if error:
        raise ValueError(error)
    if not isinstance(raw, dict):
        raise ValueError(f"{label}顶层必须是 JSON 对象：{path}")
    return raw


def _write_text_atomic(path: Path, text: str) -> Path:
    target = safe_fs.absolute_local_path(Path(path).expanduser())
    parent = target.parent
    if not safe_fs.is_plain_dir_no_reparse(parent):
        safe_fs.ensure_plain_dir(parent)
    target = safe_fs.write_new_atomic_no_follow(target, text, mode=0o644)
    return target


def generate_key(
    private_path: Path, public_path: Optional[Path], *, force: bool = False
) -> int:
    if private_path.exists() and not force:
        print(
            f"私钥已存在：{private_path}；为避免覆盖策略签名密钥，已拒绝生成。"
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
        private_backup = key_guard.backup_private_file(private_path)
        public_backup = (
            key_guard.backup_private_file(public_path) if public_path is not None else None
        )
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
            "_comment": (
                "RamC 企业策略验签公钥（公开分发；用 "
                "--trust-policy-key 或 policy_sign.py trust-key 加入信任表）"
            ),
            "label": "RamC Policy Admin",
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
        key_id = pol._normalize_policy_key(payload)["key_id"]
        print(f"已导出公钥 → {public_path}（key_id={key_id}）")
    return 0


def sign_policy(args: argparse.Namespace) -> int:
    try:
        raw = _load_object(args.policy, "策略文件")
        raw.pop("signature", None)
        if args.revision is not None:
            raw["revision"] = args.revision
        private_key = _load_object(args.private, "私钥文件")
        signed = pol.sign_policy_data(raw, private_key)
        normalized, error = pol.parse_policy_data(signed)
        if error:
            raise pol.PolicyError(error)
        saved = _write_text_atomic(
            args.out, json.dumps(signed, ensure_ascii=False, indent=2)
        )
    except (OSError, ValueError) as exc:
        print(f"签名策略失败：{exc}")
        return 1
    state, detail, key_id, _key = pol.verify_policy_signature_data(signed)
    if state != "valid":
        print(f"签名后自检失败：{detail}")
        return 1
    print(f"已签名策略 → {saved}（版本 {normalized['revision']}，key_id={key_id}，{detail}）")
    return 0


def verify_policy(args: argparse.Namespace) -> int:
    is_machine = pol.is_machine_policy_path(Path(args.policy))
    if args.trust is None and not is_machine:
        # 非机器策略不得默认吞掉同目录 policy_trust.json：否则攻击者可自带
        # 自签策略和信任表伪装成“管理员公钥已受信任”。必须 --trust 显式指定。
        snapshot, ok = pol.validate_policy_file(
            args.policy, use_registry=False, trusted_keys=[]
        )
    else:
        snapshot, ok = pol.validate_policy_file(
            args.policy,
            use_registry=False,
            trust_path=args.trust,
            trust_explicit=args.trust is not None,
        )
    payload: Dict[str, Any] = {
        "ok": ok,
        "path": str(args.policy),
        "exists": snapshot.exists,
        "file_ok": snapshot.file_ok,
        "revision": snapshot.revision,
        "organization": snapshot.organization,
        "signature_status": snapshot.signature_status,
        "signature_detail": snapshot.signature_detail,
        "signer_key_id": snapshot.signer_key_id,
        "signature_trusted": snapshot.signature_trusted,
        "trust_path": str(snapshot.trust_path),
        "trust_scope": snapshot.trust_scope,
        "trusted_key_ids": list(snapshot.trusted_key_ids),
        "trust_error": snapshot.trust_error,
        "ignored": list(snapshot.ignored),
        "warnings": list(snapshot.warnings),
        "error": snapshot.error,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"策略校验{'通过' if ok else '失败'}：{args.policy}"
            f"（版本 {snapshot.revision or '-'}，签名 {snapshot.signature_status}）"
        )
        if snapshot.signature_detail:
            print(f"签名：{snapshot.signature_detail}")
        if snapshot.trust_scope == "none":
            print(
                "信任表：未加载（非机器策略默认不读取同目录 policy_trust.json；"
                "如需校验签名信任，请使用 --trust 显式指定信任表）"
            )
        else:
            print(
                f"信任表：{snapshot.trust_path}（"
                f"{pol.trust_scope_label(snapshot.trust_scope)}）"
            )
        if not is_machine and snapshot.trust_scope in ("local", "none"):
            print("警告：当前校验的不是机器级策略路径，本地同目录信任表不代表企业管理员信任")
        if snapshot.error:
            print(f"错误：{snapshot.error}")
        for warning in snapshot.warnings:
            print(f"注意：{warning}")
    return 0 if ok else 1


def trust_key(args: argparse.Namespace) -> int:
    try:
        raw = _load_object(args.public, "公钥文件")
    except ValueError as exc:
        print(f"读取公钥失败：{exc}")
        return 1
    target, key_id, error = pol.trust_policy_key(
        raw, path=args.store, label=args.label or ""
    )
    if error:
        print(error)
        return 1
    print(f"已信任企业策略管理员公钥：{key_id}")
    print(f"信任表：{target}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="RamC 企业策略管理员签名工具")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate-key", help="生成 RSA-3072 密钥对（需要 cryptography）")
    gen.add_argument("private", type=Path)
    gen.add_argument("--public", type=Path, default=None)
    gen.add_argument("--force", action="store_true", help="覆盖已有密钥（覆盖前先备份）")
    sign = sub.add_parser("sign", help="为企业策略 JSON 追加管理员签名")
    sign.add_argument("policy", type=Path)
    sign.add_argument("--private", type=Path, required=True)
    sign.add_argument("--out", type=Path, required=True)
    sign.add_argument("--revision", type=int, default=None, help="同时设置策略版本号")
    verify = sub.add_parser("verify", help="校验策略结构与签名 / 信任链")
    verify.add_argument("policy", type=Path)
    verify.add_argument("--trust", type=Path, default=None)
    verify.add_argument("--json", action="store_true")
    trust = sub.add_parser("trust-key", help="把管理员公钥加入信任表")
    trust.add_argument("public", type=Path)
    trust.add_argument("--store", type=Path, default=None)
    trust.add_argument("--label", default="")
    args = parser.parse_args(argv)
    if args.command == "generate-key":
        return generate_key(args.private, args.public, force=args.force)
    if args.command == "sign":
        return sign_policy(args)
    if args.command == "trust-key":
        return trust_key(args)
    return verify_policy(args)


if __name__ == "__main__":
    raise SystemExit(main())