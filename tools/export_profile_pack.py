"""export_profile_pack.py - 导出内置应用档案包 v1 供校验与分发。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.app_profile_pack import build_pack, write_pack  # noqa: E402
from app.core.config.app_profile_data import HEAVY_APP_RULES  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 RamC 内置应用档案包 v1")
    parser.add_argument(
        "--out",
        default=str(ROOT / "build" / "RamC-app-profiles-v1.json"),
        help="输出路径",
    )
    parser.add_argument("--version", default="1.0.0")
    args = parser.parse_args(argv)
    try:
        pack = build_pack(
            HEAVY_APP_RULES,
            name="RamC 内置应用档案",
            version=args.version,
            source="builtin",
        )
    except ValueError as exc:
        print(f"生成失败：{exc}")
        return 1
    target, error = write_pack(pack, Path(args.out))
    if target is None:
        print(f"写入失败：{error}")
        return 1
    print(f"已生成 {len(pack['profiles'])} 个档案：{target}")
    print(f"sha256={pack['integrity']['digest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
