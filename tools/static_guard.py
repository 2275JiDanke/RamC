"""AP94：安全变体静态检查 CLI。

用法：
    python tools/static_guard.py
    python tools/static_guard.py --json

扫描 app / tools / installer / main.py，规则见 app/core/static_guard.py：
PATH 裸工具与 shell=True、AutoText 动态 QLabel、未走 safe_json 的 JSON 读取、
敏感模块直接跟随路径写入。发现问题退出码 1。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.static_guard import scan_tree  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    issues = scan_tree(ROOT)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": not issues,
                    "count": len(issues),
                    "issues": [
                        {
                            "rule": item.rule,
                            "path": item.path,
                            "line": item.line,
                            "detail": item.detail,
                        }
                        for item in issues
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for item in issues:
            print(item.format())
        print(f"static guard: {len(issues)} issue(s)")
    return 0 if not issues else 1


if __name__ == "__main__":
    raise SystemExit(main())
