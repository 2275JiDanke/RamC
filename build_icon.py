"""生成多尺寸 ICO 图标，供 PyInstaller 打包使用。"""

from app.resources.icons import create_icon_image
from app.ui.tokens import ACCENT_PRESETS

img = create_icon_image(256, ACCENT_PRESETS[0]["hex"])
img.save(
    "ramc.ico",
    format="ICO",
    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
print("ramc.ico 已生成")
