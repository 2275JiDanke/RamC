"""rule_pack_sign.py - 规则包签名 / 验签本地工具（开发与发布者使用）。

用法：
  python tools/rule_pack_sign.py generate-key key.json [--force]  # 需要 cryptography
  python tools/rule_pack_sign.py sign rules-pack.json key.json  # 原地追加签名
  python tools/rule_pack_sign.py verify rules-pack.json
  python tools/rule_pack_sign.py trust-key key.json [--label 发布者] [--organization]

私钥文件包含 n / e / d 十六进制参数，只留在发布者本机，绝不要放进规则包。
RamC 本体只做验签（纯 Python），不依赖 cryptography。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.rule_pack import (  # noqa: E402
    RulePackError,
    load_pack,
    sign_pack_with_private_key,
    trust_key,
    trust_organization_key,
    write_pack,
)
from app.core.safe_json import load_json_file  # noqa: E402
from tools import key_guard  # noqa: E402


def _backup_existing(path: Path) -> Path | None:
    """覆盖前把已有私钥备份为不重名的 .bak（收紧为仅当前用户可读写）。"""
    return key_guard.backup_private_file(path)


def generate_key(path: Path, *, force: bool = False) -> int:
    if path.exists() and not force:
        print(
            f"私钥已存在：{path}；为避免覆盖签名密钥，已拒绝生成。"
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
        backup = _backup_existing(path)
    except OSError as exc:
        print(f"备份已有私钥失败，未改动原文件：{exc}")
        return 1
    try:
        key_guard.write_private_text(path, json.dumps(payload, indent=2))
    except OSError as exc:
        print(f"写入私钥失败（未以宽松权限落盘）：{exc}")
        return 1
    if backup is not None:
        print(f"已备份原私钥 → {backup}")
    print(f"已生成 RSA-3072 私钥 → {path}（请妥善保管，不要发给别人）")
    return 0


def sign_pack(pack_path: Path, key_path: Path) -> int:
    try:
        pack, pack_error = load_json_file(
            pack_path,
            max_bytes=4 * 1024 * 1024,
            max_depth=16,
            prefix="规则包读取失败：",
        )
        key, key_error = load_json_file(
            key_path,
            max_bytes=1 * 1024 * 1024,
            max_depth=8,
            prefix="私钥读取失败：",
        )
        if pack_error or not isinstance(pack, dict):
            raise ValueError(pack_error or "规则包顶层必须是 JSON 对象")
        if key_error or not isinstance(key, dict):
            raise ValueError(key_error or "私钥顶层必须是 JSON 对象")
        signed = sign_pack_with_private_key(pack, key)
    except (OSError, ValueError, KeyError, TypeError, RulePackError) as exc:
        print(f"签名失败：{exc}")
        return 1
    saved, error = write_pack(signed, pack_path)
    if saved is None:
        print(f"写入失败：{error}")
        return 1
    print(f"已签名 → {saved}（key_id={signed['signature']['key_id']}）")
    return 0


def trust_key_file(
    key_path: Path,
    *,
    label: str = "",
    organization: bool = False,
    trust_file: Path | None = None,
) -> int:
    """把公钥 JSON（含私钥文件或公钥文件）写入用户级或组织级规则包信任表。"""
    try:
        key, error = load_json_file(
            key_path,
            max_bytes=1 * 1024 * 1024,
            max_depth=8,
            prefix="公钥读取失败：",
        )
        if error or not isinstance(key, dict):
            raise ValueError(error or "公钥文件顶层必须是 JSON 对象")
        raw = key.get("public_key") if isinstance(key.get("public_key"), dict) else key
        if not isinstance(raw, dict):
            raise ValueError("public_key 结构不对")
        if organization:
            target, key_id, err = trust_organization_key(raw, label=label, path=trust_file)
        else:
            key_id, err = trust_key(raw, label=label, path=trust_file)
            target = trust_file
        if err:
            print(err)
            return 1
    except (OSError, ValueError, KeyError, TypeError, RulePackError) as exc:
        print(f"写入规则包信任表失败：{exc}")
        return 1
    print(
        f"已信任规则包公钥 {key_id}（组织级={organization}）" + (f" → {target}" if target else "")
    )
    return 0


def verify_pack(pack_path: Path, org_trust: Path | None = None) -> int:
    preview = load_pack(pack_path, org_trust_path=org_trust)
    if not preview.ok:
        print(f"不可用：{preview.error}")
        return 1
    print(f"可用：{preview.name} v{preview.version}（格式 v{preview.format_version}）")
    print(f"校验：SHA-256 通过（{preview.checksum}）")
    print(f"签名：{preview.signature_detail}")
    if preview.organization_enforced:
        print(f"信任来源：组织级强制验签（{preview.trust_source or '未受信'}）")
    if preview.requirements:
        print(f"兼容要求：{preview.requirements}")
    if preview.deprecation:
        print(f"弃用策略：{preview.deprecation}")
    print(f"规则：共 {len(preview.rules)} 条")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RamC 规则包签名工具")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate-key", help="生成 RSA-3072 私钥 JSON（需要 cryptography）")
    gen.add_argument("key", type=Path)
    gen.add_argument("--force", action="store_true", help="覆盖已有私钥（覆盖前先备份为 .bak）")
    sign = sub.add_parser("sign", help="原地给规则包追加 RSA-SHA256 签名")
    sign.add_argument("pack", type=Path)
    sign.add_argument("key", type=Path)
    verify = sub.add_parser("verify", help="校验规则包与签名状态")
    verify.add_argument("pack", type=Path)
    verify.add_argument(
        "--org-trust", type=Path, default=None, help="指定组织级信任表路径（默认 ProgramData）"
    )
    trust = sub.add_parser("trust-key", help="把公钥加入本机用户级或组织级规则包信任表")
    trust.add_argument("key", type=Path)
    trust.add_argument("--label", default="", help="发布者 / 管理员备注")
    trust.add_argument(
        "--organization",
        action="store_true",
        help="写入组织级信任表（ProgramData，需要管理员权限）",
    )
    trust.add_argument(
        "--trust-file", type=Path, default=None, help="自定义信任表路径（测试 / 离线部署）"
    )
    args = parser.parse_args(argv)
    if args.command == "generate-key":
        return generate_key(args.key, force=args.force)
    if args.command == "sign":
        return sign_pack(args.pack, args.key)
    if args.command == "trust-key":
        return trust_key_file(
            args.key,
            label=args.label,
            organization=args.organization,
            trust_file=args.trust_file,
        )
    return verify_pack(args.pack, args.org_trust)


if __name__ == "__main__":
    raise SystemExit(main())
