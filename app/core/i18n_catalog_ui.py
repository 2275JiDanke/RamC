"""i18n_catalog_ui.py - 业务页面翻译目录聚合（C6 第二批）。"""

from __future__ import annotations

from typing import Dict, Tuple

from .i18n_catalog_ui_a import ROWS as _ROWS_A
from .i18n_catalog_ui_aa import ROWS as _ROWS_AA
from .i18n_catalog_ui_ab import ROWS as _ROWS_AB
from .i18n_catalog_ui_ac import ROWS as _ROWS_AC
from .i18n_catalog_ui_ad import ROWS as _ROWS_AD
from .i18n_catalog_ui_ae import ROWS as _ROWS_AE
from .i18n_catalog_ui_af import ROWS as _ROWS_AF
from .i18n_catalog_ui_ag import ROWS as _ROWS_AG
from .i18n_catalog_ui_ah import ROWS as _ROWS_AH
from .i18n_catalog_ui_ai import ROWS as _ROWS_AI
from .i18n_catalog_ui_aj import ROWS as _ROWS_AJ
from .i18n_catalog_ui_ak import ROWS as _ROWS_AK
from .i18n_catalog_ui_al import ROWS as _ROWS_AL
from .i18n_catalog_ui_am import ROWS as _ROWS_AM
from .i18n_catalog_ui_an import ROWS as _ROWS_AN
from .i18n_catalog_ui_ao import ROWS as _ROWS_AO
from .i18n_catalog_ui_ap import ROWS as _ROWS_AP
from .i18n_catalog_ui_aq import ROWS as _ROWS_AQ
from .i18n_catalog_ui_ar import ROWS as _ROWS_AR
from .i18n_catalog_ui_as import ROWS as _ROWS_AS
from .i18n_catalog_ui_at import ROWS as _ROWS_AT
from .i18n_catalog_ui_au import ROWS as _ROWS_AU
from .i18n_catalog_ui_av import ROWS as _ROWS_AV
from .i18n_catalog_ui_aw import ROWS as _ROWS_AW
from .i18n_catalog_ui_b import ROWS as _ROWS_B
from .i18n_catalog_ui_c import ROWS as _ROWS_C
from .i18n_catalog_ui_d import ROWS as _ROWS_D
from .i18n_catalog_ui_e import ROWS as _ROWS_E
from .i18n_catalog_ui_f import ROWS as _ROWS_F
from .i18n_catalog_ui_g import ROWS as _ROWS_G
from .i18n_catalog_ui_h import ROWS as _ROWS_H
from .i18n_catalog_ui_i import ROWS as _ROWS_I
from .i18n_catalog_ui_j import ROWS as _ROWS_J
from .i18n_catalog_ui_k import ROWS as _ROWS_K
from .i18n_catalog_ui_l import ROWS as _ROWS_L
from .i18n_catalog_ui_m import ROWS as _ROWS_M
from .i18n_catalog_ui_n import ROWS as _ROWS_N
from .i18n_catalog_ui_o import ROWS as _ROWS_O
from .i18n_catalog_ui_p import ROWS as _ROWS_P
from .i18n_catalog_ui_q import ROWS as _ROWS_Q
from .i18n_catalog_ui_r import ROWS as _ROWS_R
from .i18n_catalog_ui_s import ROWS as _ROWS_S
from .i18n_catalog_ui_t import ROWS as _ROWS_T
from .i18n_catalog_ui_u import ROWS as _ROWS_U
from .i18n_catalog_ui_v import ROWS as _ROWS_V
from .i18n_catalog_ui_w import ROWS as _ROWS_W
from .i18n_catalog_ui_x import ROWS as _ROWS_X
from .i18n_catalog_ui_y import ROWS as _ROWS_Y
from .i18n_catalog_ui_z import ROWS as _ROWS_Z

Translations = Dict[str, str]
Rows = Tuple[str, str, str, str]

_ALL: Tuple[Rows, ...] = (
    _ROWS_A
    + _ROWS_B
    + _ROWS_C
    + _ROWS_D
    + _ROWS_E
    + _ROWS_F
    + _ROWS_G
    + _ROWS_H
    + _ROWS_I
    + _ROWS_J
    + _ROWS_K
    + _ROWS_L
    + _ROWS_M
    + _ROWS_N
    + _ROWS_O
    + _ROWS_P
    + _ROWS_Q
    + _ROWS_R
    + _ROWS_S
    + _ROWS_T
    + _ROWS_U
    + _ROWS_V
    + _ROWS_W
    + _ROWS_X
    + _ROWS_Y
    + _ROWS_Z
    + _ROWS_AA
    + _ROWS_AB
    + _ROWS_AC
    + _ROWS_AD
    + _ROWS_AE
    + _ROWS_AF
    + _ROWS_AG
    + _ROWS_AH
    + _ROWS_AI
    + _ROWS_AJ
    + _ROWS_AK
    + _ROWS_AL
    + _ROWS_AM
    + _ROWS_AN
    + _ROWS_AO
    + _ROWS_AP
    + _ROWS_AQ
    + _ROWS_AR
    + _ROWS_AS
    + _ROWS_AT
    + _ROWS_AU
    + _ROWS_AV
    + _ROWS_AW
)

UI_CATALOG: Dict[str, Translations] = {
    zh: {"zh-TW": tw, "en": en, "ja": ja} for zh, tw, en, ja in _ALL
}
