"""project_links.py - 项目主页、反馈与打赏链接的集中配置。

开源发布后只需要改动本文件（或源码运行时用环境变量 ``RAMC_GITHUB_REPO``），
软件内所有 GitHub / 反馈 / 打赏跳转都会跟随更新，不需要改界面代码。

``GITHUB_REPO`` 必须是 ``owner/repo`` 形式；保留 ``OWNER/REPO`` 占位时
联网更新会明确提示「尚未配置仓库地址」，不会向占位地址发请求。
"""

from __future__ import annotations

import os
import re
import sys
import urllib.parse
from typing import Optional

PLACEHOLDER_REPO = "OWNER/REPO"
DEFAULT_REPO = "2275JiDanke/RamC"
DEFAULT_QQ_GROUP = "121280571"
DEFAULT_TELEGRAM_URL = "https://t.me/RamC_11223"

# GitHub owner / repo 保守白名单：禁止斜杠注入、查询串、路径穿越与空白。
_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}$")
_QQ_GROUP_RE = re.compile(r"^[0-9]{5,15}$")
_TELEGRAM_PATH_RE = re.compile(r"^/[A-Za-z0-9_+]{3,64}/?$")


def _env_overrides_allowed() -> bool:
    """打包后的官方发行版忽略环境变量覆盖，避免被外部环境改写链接/更新源。"""
    return not bool(getattr(sys, "frozen", False))


def _clean_env(name: str) -> str:
    if not _env_overrides_allowed():
        return ""
    raw = os.environ.get(name, "")
    if any(ch in raw for ch in ("\x00", "\r", "\n")):
        return ""
    return raw.strip()


def _normalize_repo(raw: str) -> str:
    repo = (raw or "").strip().strip("/")
    if not repo or ".." in repo or not _REPO_RE.fullmatch(repo):
        return ""
    return repo


def github_repo() -> str:
    """返回当前配置的 GitHub 仓库（owner/repo）；非法环境变量回退占位。"""
    raw = _clean_env("RAMC_GITHUB_REPO")
    if not raw:
        return DEFAULT_REPO
    repo = _normalize_repo(raw)
    if repo:
        return repo
    # 测试与占位默认值：保留 OWNER/REPO，供 repo_configured 判定未配置。
    if raw.upper() == PLACEHOLDER_REPO:
        return PLACEHOLDER_REPO
    return PLACEHOLDER_REPO


def repo_configured(repository: Optional[str] = None) -> bool:
    repo = (repository if repository is not None else github_repo()).strip().strip("/")
    if not repo or "/" not in repo:
        return False
    if repo.upper() == PLACEHOLDER_REPO:
        return False
    if not _normalize_repo(repo):
        return False
    owner, name = repo.split("/", 1)
    return not (owner.upper() == "OWNER" or name.upper() == "REPO")


def github_repo_url(repository: Optional[str] = None) -> str:
    raw = (repository if repository is not None else github_repo()).strip().strip("/")
    if raw.upper() == PLACEHOLDER_REPO:
        repo = PLACEHOLDER_REPO
    else:
        repo = _normalize_repo(raw) or PLACEHOLDER_REPO
    return f"https://github.com/{repo}"


def github_releases_url(repository: Optional[str] = None) -> str:
    return f"{github_repo_url(repository)}/releases"


def github_issues_url(repository: Optional[str] = None) -> str:
    return f"{github_repo_url(repository)}/issues"


def github_feedback_url(repository: Optional[str] = None) -> str:
    """项目简介里的「反馈与社区」区块（QQ 群号 / Telegram / 二维码集中放这里）。"""
    return f"{github_repo_url(repository)}#反馈与社区"


def github_donate_url(repository: Optional[str] = None) -> str:
    """项目简介里的「打赏支持」区块。"""
    return f"{github_repo_url(repository)}#打赏支持"


def _clean_qq_override(raw: str) -> str:
    if not raw:
        return ""
    if _QQ_GROUP_RE.fullmatch(raw):
        return raw
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return ""
    if (
        parsed.scheme == "https"
        and parsed.hostname in ("qm.qq.com", "qq.com")
        and not parsed.username
        and not parsed.password
    ):
        return raw
    return ""


def feedback_qq_group() -> str:
    """反馈 QQ 群号；源码运行时可用环境变量覆盖为其他群号或 qm.qq.com 链接。"""
    raw = _clean_env("RAMC_FEEDBACK_QQ_GROUP")
    return _clean_qq_override(raw) or DEFAULT_QQ_GROUP


def _clean_telegram_override(raw: str) -> str:
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return ""
    if (
        parsed.scheme == "https"
        and parsed.hostname == "t.me"
        and not parsed.username
        and not parsed.password
        and _TELEGRAM_PATH_RE.fullmatch(parsed.path or "")
    ):
        return raw
    return ""


def feedback_telegram_url() -> str:
    """反馈 Telegram 群链接；源码运行时可用环境变量覆盖。"""
    raw = _clean_env("RAMC_FEEDBACK_TELEGRAM_URL")
    return _clean_telegram_override(raw) or DEFAULT_TELEGRAM_URL
