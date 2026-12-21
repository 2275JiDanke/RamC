"""生成 PyInstaller 的 version_info.txt（exe 属性里的版本 / 公司 / 描述）。

版本号只在 app/core/constants.py 写一次，打包前由本脚本读出来写成资源文件，
避免「关于对话框一个版本、exe 属性另一个版本」。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.constants import APP_NAME, APP_VERSION  # noqa: E402

TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={version_tuple},
    prodvers={version_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404b0',
        [StringStruct('CompanyName', 'RamC'),
         StringStruct('FileDescription', '{name}'),
         StringStruct('FileVersion', '{version}'),
         StringStruct('InternalName', 'RamC'),
         StringStruct('OriginalFilename', 'RamC.exe'),
         StringStruct('ProductName', '{name}'),
         StringStruct('ProductVersion', '{version}')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def build() -> Path:
    import re

    parts = [int(piece) for piece in re.findall(r"[0-9]+", APP_VERSION)][:4]
    padded = (parts + [0, 0, 0, 0])[:4]
    target = ROOT / "version_info.txt"
    target.write_text(
        TEMPLATE.format(
            name=APP_NAME,
            version=APP_VERSION,
            version_tuple=tuple(padded),
        ),
        encoding="utf-8",
    )
    return target


if __name__ == "__main__":
    path = build()
    print(f"已生成 {path}（v{APP_VERSION}）")
