"""store.py - 配置的物理存储：路径、原子写入、损坏隔离。

与 Config 的分工：
  - store 只管「字节 ↔ dict」，不关心语义、版本、规则；
  - 写失败抛异常，由 Config 统一转成日志 + False，避免吞掉错误细节。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from ...log import get_logger
from ..safe_json import load_json_file

logger = get_logger("config.store")


def default_path() -> Path:
    """默认配置文件位置；`--data-dir` 时由 datadir 统一改向。"""
    from ..datadir import config_path

    return config_path()


def load(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[Exception]]:
    """读取配置。返回 (数据, 错误)：文件不存在时是 (None, None)。"""
    if not path.exists():
        return None, None
    data, error = load_json_file(
        path,
        max_bytes=4 * 1024 * 1024,
        max_depth=12,
        prefix="配置读取失败：",
    )
    if error:
        return None, ValueError(error)
    if not isinstance(data, dict):
        return None, ValueError("配置文件根节点必须是对象")
    return data, None


def save(path: Path, data: Dict[str, Any]) -> None:
    """原子写入：先写同目录临时文件，再 os.replace 替换。

    中途断电/崩溃最多丢掉这一次修改，不会留下半个 JSON。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_path = tempfile.mkstemp(prefix="res_cfg_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            with contextlib.suppress(OSError):
                os.remove(tmp_path)
        raise


def quarantine(path: Path, exc: Exception) -> Optional[Path]:
    """把损坏的配置挪到旁边留证，避免下一次保存直接覆盖用户数据。"""
    try:
        # 加毫秒，避免同一秒内两次损坏互相覆盖
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        backup = path.with_name(f"config.broken-{stamp}.json")
        path.replace(backup)
    except Exception as move_exc:  # noqa: BLE001
        logger.error("配置读取失败(%s)，且备份失败: %s", exc, move_exc)
        return None
    logger.warning("配置读取失败(%s)，原文件已备份为 %s，本次使用默认配置", exc, backup.name)
    return backup
