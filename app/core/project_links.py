"""project_links.py - 项目主页、反馈与打赏链接的集中配置。

开源发布后只需要改动本文件（或设置环境变量 ``RAMC_GITHUB_REPO``），
软件内所有 GitHub / 反馈 / 打赏跳转都会跟随更新，不需要改界面代码。

``GITHUB_REPO`` 必须是 ``owner/repo`` 形式；保留 ``OWNER/REPO`` 占位时
联网更新会明确提示「尚未配置仓库地址」，不会向占位地址发请求。
"""

from __future__ import annotations

import os
from typing import Optional

PLACEHOLDER_REPO = "OWNER/REPO"
DEFAULT_REPO = "2275JiDanke/RamC"
DEFAULT_QQ_GROUP = "121280571"
DEFAULT_TELEGRAM_URL = "https://t.me/RamC_11223"


def github_repo() -> str:
    """返回当前配置的 GitHub 仓库（owner/repo）。"""
    raw = os.environ.get("RAMC_GITHUB_REPO", "").strip() or DEFAULT_REPO
    return raw.strip("/")


def repo_configured(repository: Optional[str] = None) -> bool:
    repo = (repository if repository is not None else github_repo()).strip().strip("/")
    if not repo or "/" not in repo:
        return False
    owner, name = repo.split("/", 1)
    if not owner or not name:
        return False
    if repo.upper() == PLACEHOLDER_REPO:
        return False
    return not (owner.upper() == "OWNER" or name.upper() == "REPO")


def github_repo_url(repository: Optional[str] = None) -> str:
    repo = (repository if repository is not None else github_repo()).strip().strip("/")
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


def feedback_qq_group() -> str:
    """反馈 QQ 群号；可用环境变量 ``RAMC_FEEDBACK_QQ_GROUP`` 覆盖为其他群号或链接。"""
    return os.environ.get("RAMC_FEEDBACK_QQ_GROUP", "").strip() or DEFAULT_QQ_GROUP


def feedback_telegram_url() -> str:
    """反馈 Telegram 群链接；可用环境变量 ``RAMC_FEEDBACK_TELEGRAM_URL`` 覆盖。"""
    return os.environ.get("RAMC_FEEDBACK_TELEGRAM_URL", "").strip() or DEFAULT_TELEGRAM_URL