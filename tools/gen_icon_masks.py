"""Generate app/resources/icon_masks.py from the SVG path table (one-off tool)."""

from __future__ import annotations

import base64
import os
import textwrap
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "app" / "resources" / "icon_masks.py"
SIZE = 96


def render(svg: str) -> bytes:
    data = QByteArray(svg.encode("utf-8"))
    renderer = QSvgRenderer(data)
    image = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")  # type: ignore[call-overload]  # PySide6 运行时只接受 str 格式名
    return bytes(buf.data().data())


def main() -> None:
    import sys

    sys.path.insert(0, str(ROOT))
    from app.resources.vector import _SVG_TEMPLATE, PATHS

    QGuiApplication([])
    masks = {}
    for name, path in PATHS.items():
        svg = _SVG_TEMPLATE.format(size=SIZE, color="#FFFFFF", width=1.8, path=path)
        masks[name] = render(svg)
    brand = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" '
        f'width="{SIZE}" height="{SIZE}">'
        '<path d="M22.4 8.5 12 21.4h7.2L18 31.5l10.4-13h-7.4z" fill="#FFFFFF"/></svg>'
    )
    masks["__brand_bolt__"] = render(brand)

    lines = [
        '"""Pre-rendered white icon masks (base64 PNG, 96x96).',
        "",
        "Generated from the SVG path table by tools/gen_icon_masks.py.",
        "Runtime only decodes and tints them, so QtSvg is not needed for icons.",
        '"""',
        "",
        "_MASKS_B64 = {",
    ]
    for name, raw in masks.items():
        encoded = base64.b64encode(raw).decode("ascii")
        lines.append(f"    {name!r}: (")
        for chunk in textwrap.wrap(encoded, 88):
            lines.append(f'        "{chunk}"')
        lines.append("    ),")
    lines.append("}")
    lines.append("")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT} entries={len(masks)} bytes={OUT.stat().st_size}")


if __name__ == "__main__":
    main()

