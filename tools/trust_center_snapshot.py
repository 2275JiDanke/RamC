"""trust_center_snapshot.py - 离屏构建「关于与信任」卡片并截图走查（AP139/AP143）。

只使用临时配置目录，不修改真实用户设置；输出截图与校验摘要供发布门禁检查。
要求「版本信息与运行环境一致、未签名明确显示 NotSigned/源码运行、隐私与诊断说明可见」。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import i18n  # noqa: E402
from app.core.config import Config  # noqa: E402
from app.core.constants import APP_VERSION  # noqa: E402
from app.ui.settings import SettingsPage  # noqa: E402


def snapshot(out_png: Path) -> Dict[str, Any]:
    app = QApplication.instance() or QApplication([])
    i18n.set_language("zh-CN")
    errors: List[str] = []
    with tempfile.TemporaryDirectory(prefix="ramc_trust_snapshot_") as temp_dir:
        config = Config(str(Path(temp_dir) / "config.json"))
        page = SettingsPage(config)
        try:
            page.resize(1280, 920)
            page.seg_section.setCurrentIndex(1)
            page._switch_section(1)
            page.seg_runtime.setCurrentIndex(3)
            page._switch_runtime_tab(3)
            page.show()
            app.processEvents()
            texts = {
                "version": page.lbl_trust_version.text(),
                "signature": page.lbl_trust_signature.text(),
                "update": page.lbl_trust_update.text(),
                "policy": page.lbl_trust_policy.text(),
                "data": page.lbl_trust_data.text(),
                "privacy": page.lbl_trust_privacy.text(),
                "diagnostics": page.lbl_trust_diagnostics.text(),
            }
            if APP_VERSION not in texts["version"]:
                errors.append("信任中心未显示当前版本号")
            if "Authenticode" not in texts["signature"]:
                errors.append("信任中心未显示签名检测结果")
            if "GitHub" not in texts["update"]:
                errors.append("信任中心未显示更新来源")
            if "隐私声明" not in texts["privacy"]:
                errors.append("信任中心未显示隐私声明")
            if "诊断包内容说明" not in texts["diagnostics"]:
                errors.append("信任中心未显示诊断包内容说明")
            if page.btn_trust_refresh.accessibleName() != "重新检测签名与信任信息":
                errors.append("重新检测按钮缺少无障碍名称")
            out = Path(out_png).expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            card = getattr(page, "trust_card", None)
            target = card if card is not None else page
            target.grab().save(str(out))
            if not out.is_file() or out.stat().st_size < 4096:
                errors.append("信任中心截图生成失败或文件过小")
            return {
                "ok": not errors,
                "version": APP_VERSION,
                "screenshot": str(out),
                "errors": errors,
            }
        finally:
            page.close()
            page.deleteLater()
            app.processEvents()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="信任中心离屏截图走查")
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "trust_center_snapshot.png")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = snapshot(args.out)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(f"信任中心截图走查通过 → {result['screenshot']}")
    else:
        print("信任中心截图走查失败：")
        for item in result["errors"]:
            print(f"  - {item}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
