"""make_update_manifest.py - 从 release 目录生成签名的 update-manifest.json。

发布流程（AP140）：
  1. 先正常打包并把 `RamC-<version>.exe`、`-portable.zip`、`-Setup.zip`、`-source.zip`
     和 `SHA256SUMS.txt` 放入 `release/v<version>/`；
  2. 在本机用离线保存的发布私钥生成签名清单：
       python tools/make_update_manifest.py --release-dir release/vbeta0.0.7 \
           --private <离线私钥路径> --out release/vbeta0.0.7/update-manifest.json
  3. 生成后脚本会自检签名、版本与全部资产哈希；把 `update-manifest.json` 一并上传到
     GitHub Release，客户端在线更新时会自动发现并校验它；
  4. 私钥只留在发布者本机 / 离线介质，绝不能放进 release 目录或 Git 仓库。

也可用 `--verify MANIFEST` 只验证已有清单与发布资产（发布门禁使用）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core import github_update, safe_fs  # noqa: E402
from app.core import update as upd  # noqa: E402
from app.core.safe_json import load_json_file  # noqa: E402


def infer_version(release_dir: Path) -> str:
    name = Path(release_dir).resolve().name.strip()
    if name.startswith("v") and len(name) > 1:
        name = name[1:]
    return name


def collect_assets(release_dir: Path, version: str) -> List[Path]:
    """按发布命名约定收集资产；主 exe 必须存在，其余存在则纳入签名清单。"""
    root = Path(release_dir).expanduser()
    if not root.is_dir():
        raise ValueError(f"发布目录不存在：{root}")
    main_exe = root / f"RamC-{version}.exe"
    if not main_exe.is_file():
        raise ValueError(f"发布目录缺少主程序：{main_exe.name}")
    candidates = [
        main_exe,
        root / f"RamC-{version}-portable.zip",
        root / f"RamC-{version}-Setup.zip",
        root / f"RamC-{version}-source.zip",
    ]
    return [path for path in candidates if path.is_file()]


def _asset_kind(name: str, version: str) -> str:
    if name == f"RamC-{version}.exe":
        return "exe"
    if name == f"RamC-{version}-portable.zip":
        return "portable"
    if name == f"RamC-{version}-Setup.zip":
        return "setup"
    if name == f"RamC-{version}-source.zip":
        return "source"
    return "other"


def _load_private_key(path: Path) -> Dict[str, object]:
    raw, error = load_json_file(Path(path), max_bytes=4 * 1024 * 1024, max_depth=8)
    if error:
        raise ValueError(f"读取私钥失败：{error}")
    if not isinstance(raw, dict):
        raise ValueError("私钥 JSON 顶层必须是对象")
    return raw


def build_and_sign(
    release_dir: Path,
    version: str,
    private_key_path: Path,
    out_path: Path,
    *,
    channel: str = "stable",
    notes: str = "",
) -> Dict[str, object]:
    root = Path(release_dir).expanduser().resolve()
    out = safe_fs.absolute_local_path(Path(out_path).expanduser())
    key_path = safe_fs.absolute_local_path(Path(private_key_path).expanduser())
    try:
        key_path.relative_to(root)
    except ValueError:
        pass
    else:
        raise ValueError("私钥文件不能位于 release 发布目录内")
    if key_path == out:
        raise ValueError("输出路径不能覆盖私钥文件")
    assets_paths = collect_assets(root, version)
    kinds = [_asset_kind(path.name, version) for path in assets_paths]
    assets = upd.assets_from_paths(assets_paths, kinds)
    manifest = upd.build_manifest(version, assets, channel=channel, notes=notes)
    private_key = _load_private_key(key_path)
    signed = upd.sign_manifest(manifest, private_key)
    saved = upd.write_manifest(signed, out)
    preview = upd.load_manifest(saved)
    if not preview.ok or preview.signature_status not in ("valid_trusted", "valid_untrusted"):
        raise ValueError(
            "生成后的签名清单自检失败："
            f"{preview.error or preview.signature_detail or preview.signature_status}"
        )
    for path in assets_paths:
        check = upd.verify_asset(preview, path)
        if not check.ok:
            raise ValueError(f"资产自检失败：{path.name}：{check.error}")
    return signed


def verify_release_manifest(
    release_dir: Path,
    version: str,
    manifest_path: Path,
    trust_path: Optional[Path] = None,
) -> Tuple[bool, str]:
    root = Path(release_dir).expanduser()
    preview = upd.load_manifest(Path(manifest_path).expanduser(), trust_path=trust_path)
    if not preview.ok:
        return False, preview.error or "签名更新清单无效"
    if preview.signature_status != "valid_trusted":
        if preview.signature_status == "valid_untrusted":
            key_id = preview.signer_key_id or "未知"
            return (
                False,
                f"签名有效但公钥未被本机信任（key_id={key_id}）；请用 --trust 提供信任表，"
                "或先在发布机执行 --trust-update-key",
            )
        return (
            False,
            f"签名更新清单校验失败：{preview.signature_detail or preview.signature_status}",
        )
    if preview.version != version:
        return False, f"签名更新清单版本不一致：清单为 {preview.version}，期望 {version}"
    assets = list(preview.assets)
    if not assets:
        return False, "签名更新清单没有资产"
    for asset in assets:
        name = str(asset.get("name") or "")
        path = root / name
        if not path.is_file():
            return False, f"发布目录缺少签名清单中的资产：{name}"
        check = upd.verify_asset(preview, path, name)
        if not check.ok:
            return False, f"资产校验失败：{name}：{check.error}"
    return True, f"签名有效（key_id={preview.signer_key_id}），{len(assets)} 个资产哈希一致"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="生成或验证 RamC 签名更新清单")
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--version", default="")
    parser.add_argument("--private", type=Path, default=None, help="发布私钥 JSON（仅生成时使用）")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--channel", default="beta")
    parser.add_argument("--notes", default="")
    parser.add_argument("--verify", type=Path, default=None, help="只验证已有签名清单")
    parser.add_argument("--trust", type=Path, default=None, help="验证时使用的更新信任表")
    parser.add_argument(
        "--allow-untrusted-key", action="store_true", help="仅自检签名，不要求公钥已信任"
    )
    args = parser.parse_args(argv)
    version = str(args.version or infer_version(args.release_dir)).strip()
    try:
        if args.verify is not None:
            if args.allow_untrusted_key:
                preview = upd.load_manifest(args.verify)
                if not preview.ok or preview.signature_status not in (
                    "valid_trusted",
                    "valid_untrusted",
                ):
                    raise ValueError(
                        preview.error or preview.signature_detail or preview.signature_status
                    )
                if preview.version != version:
                    raise ValueError(f"版本不一致：{preview.version} != {version}")
                for asset in preview.assets:
                    check = upd.verify_asset(preview, args.release_dir / str(asset["name"]))
                    if not check.ok:
                        raise ValueError(str(check.error))
                print(
                    f"签名清单自检通过（key_id={preview.signer_key_id}，{len(preview.assets)} 个资产）"
                )
                return 0
            ok, detail = verify_release_manifest(
                args.release_dir, version, args.verify, trust_path=args.trust
            )
            print(("验证通过：" if ok else "验证失败：") + detail)
            return 0 if ok else 1
        if args.private is None:
            raise ValueError("生成签名清单需要 --private <离线私钥路径>")
        out = args.out or (Path(args.release_dir) / github_update.RELEASE_MANIFEST_ASSET)
        build_and_sign(
            args.release_dir,
            version,
            args.private,
            out,
            channel=args.channel,
            notes=args.notes,
        )
    except (OSError, ValueError, upd.UpdateError) as exc:
        print(f"处理失败：{exc}")
        return 1
    print(f"已生成签名更新清单 → {out}（版本 {version}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
