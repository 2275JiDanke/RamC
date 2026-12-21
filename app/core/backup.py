"""backup.py - 配置与规则的一键备份 / 恢复（纯文件操作，零 Qt）。

为什么按「原始文件」备份而不是序列化 Config：
  rules.json 是覆盖层，恢复时若只写 config.json、却留着旧的 rules.json，
  旧覆盖会立刻把新配置改回去。打包两个文件、恢复时一起替换，语义才干净。

备份结构：
  backup.json   清单（格式版本、程序版本、配置版本、时间、规则条数）
  config.json   原样
  rules.json    存在才带（真实格式是 {"rules": [...]}，历史备份里的裸数组也兼容）
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import shutil
import stat
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

from ..log import get_logger
from .safe_json import parse_json_text, read_bounded_text

logger = get_logger("backup")

BACKUP_FORMAT = 1
MANIFEST_NAME = "backup.json"
CONFIG_NAME = "config.json"
RULES_NAME = "rules.json"
MAX_UNCOMPRESSED = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_MEMBERS = 64
_ALLOWED_MEMBERS = frozenset({MANIFEST_NAME, CONFIG_NAME, RULES_NAME})


class BackupError(Exception):
    """备份文件不可用，消息可直接展示给用户。"""


@dataclass
class BackupInfo:
    app_version: str
    config_version: int
    created_at: float
    rules_count: int
    has_rules: bool

    def created_text(self) -> str:
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.created_at))
        except (OSError, OverflowError, ValueError):
            return "时间未知"


@dataclass(frozen=True)
class BackupSnapshot:
    """一次读取并与用户确认绑定的备份快照；恢复时直接写入它，不再按路径重开。"""

    info: BackupInfo
    config_text: str
    rules_text: Optional[str]
    digest: str = ""


def _rules_entries(raw: object) -> Optional[List[Any]]:
    """rules.json 的顶层可以是真实格式 {"rules": [...]}，也兼容历史裸数组。"""
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict) and isinstance(raw.get("rules"), list):
        return raw["rules"]
    return None


def _parse_rules_text(text: str, context: str = "rules.json") -> List[Any]:
    raw, error = parse_json_text(
        text, max_bytes=MAX_UNCOMPRESSED, max_depth=16, prefix=f"{context} "
    )
    if error:
        raise BackupError(error)
    entries = _rules_entries(raw)
    if entries is None:
        raise BackupError(
            f"{context} 结构不正确：需要 {{\"rules\": [...]}} 或规则数组，拒绝操作"
        )
    return entries


def _copy_file_atomic(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    temp = Path(tmp_name)
    try:
        with source.open("rb") as src, os.fdopen(fd, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(temp, target)
    except OSError:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
        raise


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except OSError:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
        raise


def _display_version(value: Any) -> str:
    """app_version 只用于展示：清掉控制字符并限制长度，避免伪造清单撑爆弹窗。"""
    text = "".join(
        ch for ch in str(value if value is not None else "?") if ch.isprintable()
    ).strip()
    if not text:
        return "?"
    if len(text) > 32:
        text = text[:31] + "…"
    return text


def _summary(manifest: dict) -> BackupInfo:
    try:
        rules_count = int(manifest.get("rules_count", 0) or 0)
        config_version = int(manifest.get("config_version", 0) or 0)
        created_at = float(manifest.get("created_at", 0) or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BackupError(f"备份清单字段损坏：{exc}") from exc
    if rules_count < 0 or config_version < 0:
        raise BackupError("备份清单字段损坏：计数不能为负数")
    if not math.isfinite(created_at):
        raise BackupError("备份清单字段损坏：created_at 不是有限数值")
    try:
        time.localtime(created_at)
    except (OSError, OverflowError, ValueError) as exc:
        raise BackupError(f"备份清单字段损坏：created_at 超出时间范围（{exc}）") from exc
    return BackupInfo(
        app_version=_display_version(manifest.get("app_version", "?")),
        config_version=config_version,
        created_at=created_at,
        rules_count=rules_count,
        has_rules=bool(manifest.get("has_rules", False)),
    )


def create_backup(
    config_path: Path,
    rules_path: Path,
    target: Path,
    app_version: str,
    config_version: int,
) -> BackupInfo:
    """把 config.json（和可选的 rules.json）打包，先写临时文件再原子替换。"""
    if not config_path.is_file():
        raise BackupError(f"找不到配置文件：{config_path}")
    config_text, config_error = read_bounded_text(
        config_path, max_bytes=MAX_UNCOMPRESSED, prefix="读取配置失败："
    )
    if config_error or config_text is None:
        raise BackupError(config_error or "读取配置失败")
    data, parse_error = parse_json_text(
        config_text, max_bytes=MAX_UNCOMPRESSED, max_depth=16, prefix="读取配置失败："
    )
    if parse_error:
        raise BackupError(parse_error)
    if not isinstance(data, dict):
        raise BackupError("config.json 不是 JSON 对象，拒绝备份")

    has_rules = rules_path.is_file()
    rules_count = 0
    rules_text: Optional[str] = None
    if has_rules:
        rules_text, rules_error = read_bounded_text(
            rules_path, max_bytes=MAX_UNCOMPRESSED, prefix="读取 rules.json 失败："
        )
        if rules_error or rules_text is None:
            raise BackupError(rules_error or "读取 rules.json 失败")
        rules_count = len(_parse_rules_text(rules_text))

    manifest = {
        "format": BACKUP_FORMAT,
        "app_version": app_version,
        "config_version": int(config_version),
        "created_at": time.time(),
        "rules_count": rules_count,
        "has_rules": has_rules,
    }
    temp: Optional[Path] = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        temp = Path(tmp_name)
        with os.fdopen(fd, "wb") as stream:
            with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(
                    MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2)
                )
                archive.writestr(CONFIG_NAME, config_text)
                if rules_text is not None:
                    archive.writestr(RULES_NAME, rules_text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, target)
    except (OSError, ValueError) as exc:
        if temp is not None:
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)
        raise BackupError(f"写入备份失败：{exc}") from exc
    return _summary(manifest)


def _read_archive_bytes(path: Path) -> bytes:
    """有界读取备份归档字节：先确认普通文件与大小，再读取，避免超大文件占内存。"""
    if not path.is_file():
        raise BackupError(f"找不到备份文件：{path}")
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise BackupError("备份文件不是普通文件，已拒绝")
            if info.st_size > MAX_ARCHIVE_BYTES:
                raise BackupError(
                    f"备份文件过大（上限 {MAX_ARCHIVE_BYTES // (1024 * 1024)} MB），已拒绝"
                )
            data = stream.read(MAX_ARCHIVE_BYTES + 1)
    except BackupError:
        raise
    except OSError as exc:
        raise BackupError(f"读取备份失败：{exc}") from exc
    if len(data) > MAX_ARCHIVE_BYTES:
        raise BackupError(
            f"备份文件过大（上限 {MAX_ARCHIVE_BYTES // (1024 * 1024)} MB），已拒绝"
        )
    return data


def load_backup(path: Path) -> BackupSnapshot:
    """一次性读取并校验备份，返回与用户确认绑定的快照。

    归档按字节一次性读入再解析：成员数量、归档大小、成员名称、总解压大小都有上限；
    之后的确认→恢复直接使用该快照，不再按路径二次打开，消除确认后替换文件的 TOCTOU。
    """
    target = Path(path).expanduser()
    raw = _read_archive_bytes(target)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_MEMBERS:
                raise BackupError(
                    f"备份成员过多（共 {len(infos)} 个，上限 {MAX_MEMBERS} 个），已拒绝"
                )
            names_list = [info.filename for info in infos]
            if len(set(names_list)) != len(names_list):
                raise BackupError("备份包含重复成员，已拒绝")
            names = set(names_list)
            unknown = names - _ALLOWED_MEMBERS
            if unknown:
                raise BackupError("备份包含未知文件，已拒绝")
            if MANIFEST_NAME not in names or CONFIG_NAME not in names:
                raise BackupError("备份结构不完整：缺少 backup.json 或 config.json")
            total = sum(info.file_size for info in infos)
            if total > MAX_UNCOMPRESSED:
                raise BackupError("备份解压后过大，已拒绝")
            manifest_text = archive.read(MANIFEST_NAME).decode("utf-8-sig")
            config_text = archive.read(CONFIG_NAME).decode("utf-8-sig")
            rules_text: Optional[str] = None
            if RULES_NAME in names:
                rules_text = archive.read(RULES_NAME).decode("utf-8-sig")
            manifest = json.loads(manifest_text)
            config = json.loads(config_text)
            rules: object = json.loads(rules_text) if rules_text is not None else None
    except BackupError:
        raise
    except RecursionError as exc:
        raise BackupError("备份内容嵌套层级过深，已拒绝") from exc
    except zipfile.BadZipFile as exc:
        raise BackupError("不是有效的 zip 备份文件") from exc
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise BackupError(f"读取备份失败：{exc}") from exc

    if not isinstance(manifest, dict) or not isinstance(config, dict):
        raise BackupError("备份内容格式不正确")
    try:
        fmt = int(manifest.get("format", 0) or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise BackupError(f"备份清单字段损坏：{exc}") from exc
    if fmt > BACKUP_FORMAT:
        raise BackupError("备份由更新版本生成，当前程序无法识别")
    info = _summary(manifest)
    # 确认弹窗里的规则数量 / 是否含规则按压缩包真实内容计算，不信任可伪造的清单字段
    actual_has_rules = rules_text is not None
    if actual_has_rules and _rules_entries(rules) is None:
        raise BackupError("备份里的 rules.json 结构不正确")
    info.has_rules = actual_has_rules
    info.rules_count = len(_rules_entries(rules) or []) if actual_has_rules else 0
    return BackupSnapshot(
        info=info,
        config_text=config_text,
        rules_text=rules_text,
        digest=digest,
    )


def inspect_backup(path: Path) -> BackupInfo:
    """只读清单与结构，不落盘；恢复前用它给用户确认。"""
    return load_backup(path).info


def _rollback_restore(backup_dir: Path, config_path: Path, rules_path: Path) -> None:
    """恢复中途写盘失败时，尽量用恢复前留的副本把原文件放回去。"""
    for target in (config_path, rules_path):
        saved = backup_dir / target.name
        try:
            if saved.is_file():
                _copy_file_atomic(saved, target)
            elif target.is_file():
                target.unlink()
        except OSError as exc:
            logger.error("回滚 %s 失败：%s", target, exc)


def restore_backup_snapshot(
    snapshot: BackupSnapshot,
    config_path: Path,
    rules_path: Path,
    stamp: Optional[str] = None,
) -> Tuple[BackupInfo, Path]:
    """把用户确认过的快照写入 config.json / rules.json；现有文件先留 .bak。

    直接使用快照内容，不再按路径重新打开归档：确认后即使磁盘上的备份文件被替换，
    恢复的仍是用户确认的那一份。
    """
    info = snapshot.info
    config_text = snapshot.config_text
    rules_text = snapshot.rules_text
    suffix = stamp or time.strftime("%Y%m%d-%H%M%S")
    backup_dir = config_path.parent / f"restore-before-{suffix}"

    # 写入前再校验一次内容结构：备份损坏时绝不碰现有文件
    try:
        config_obj = json.loads(config_text)
    except RecursionError as exc:
        raise BackupError("备份里的 config.json 嵌套层级过深，已拒绝") from exc
    except ValueError as exc:
        raise BackupError(f"备份里的 config.json 不是合法 JSON：{exc}") from exc
    if not isinstance(config_obj, dict):
        raise BackupError("备份里的 config.json 不是 JSON 对象")
    if rules_text is not None:
        entries = _parse_rules_text(rules_text, "备份里的 rules.json")
        try:
            raw_rules = json.loads(rules_text)
        except RecursionError as exc:
            raise BackupError("备份里的 rules.json 嵌套层级过深，已拒绝") from exc
        except ValueError as exc:
            raise BackupError(f"备份里的 rules.json 不是合法 JSON：{exc}") from exc
        if not isinstance(raw_rules, dict):
            # 遗留裸数组格式：落盘前统一封装成 rules.json 真实格式，
            # 否则 rules_store.load 会忽略整份规则，用户以为恢复成功但规则丢失。
            rules_text = json.dumps({"rules": entries}, ensure_ascii=False, indent=2)

    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"无法创建恢复前的备份目录：{exc}") from exc

    # 先留旧文件，再写新文件：写失败时用户还能把 .bak 拷回去
    for source in (config_path, rules_path):
        if source.is_file():
            try:
                _copy_file_atomic(source, backup_dir / source.name)
            except OSError as exc:
                raise BackupError(f"备份当前文件失败：{exc}") from exc

    try:
        _write_atomic(config_path, config_text)
        if rules_text is not None:
            _write_atomic(rules_path, rules_text)
        elif rules_path.is_file():
            # 备份里没有覆盖层，就必须把现有 rules.json 移走，否则旧覆盖会改回新配置
            rules_path.unlink()
    except OSError as exc:
        _rollback_restore(backup_dir, config_path, rules_path)
        raise BackupError(f"写入恢复文件失败（已尝试回滚原文件）：{exc}") from exc
    return info, backup_dir


def restore_backup(
    path: Path,
    config_path: Path,
    rules_path: Path,
    stamp: Optional[str] = None,
) -> Tuple[BackupInfo, Path]:
    """校验后替换 config.json / rules.json；现有文件先留 .bak。

    返回 (备份信息, 备份目录)。备份目录里是本次被覆盖前的原文件。
    只读取一次归档，后续恢复使用同一份快照内容。
    """
    snapshot = load_backup(path)
    return restore_backup_snapshot(snapshot, config_path, rules_path, stamp=stamp)