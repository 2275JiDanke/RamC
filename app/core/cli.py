"""cli.py - 无界面入口：扫描 / 清理 / 规则导出（零 Qt 依赖）。

为什么要它：
  扫描与清理的逻辑本来就全在 core 层（不导入 Qt），但以前只能靠开窗口点按钮
  才能触发。结果有三个问题：CI 无法验证「在真机上到底扫到了什么」；用户想定
  时任务（计划任务 / 脚本）没入口；调参时得反复点 UI。
  这里把同一批 core 函数暴露成命令行，输出既能给人看，也能 `--json` 喂脚本。

约定：
  - 子命令一律不写盘，除非显式 `--apply`（`--trim` 默认只做 dry-run）。
  - 退出码：0 成功、1 运行错误、2 参数错误。CI 只用退出码判断。
  - 参数解析不用 argparse：这里要保证「未知参数不要直接退出控制台」，
    并且要能被单测直接调用，手写解析更可控。
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import i18n
from .config import APP_NAME, APP_VERSION, Config
from .constants import CONFIG_VERSION
from .format import fmt_mb
from .scanner import AgentScanner, AgentStatus

USAGE = """用法：RamC [选项]

图形界面
  （不带参数）              启动窗口；已有实例会直接唤出它的窗口
  --autostart               仅供开机自启使用：允许按设置隐藏到托盘
  --recover                 仅供唤醒守护使用：静默回托盘并复核托盘图标（不弹窗）

Agent 集成
  --mcp                     启动本地 stdio MCP Server（需先在设置页开启；仅 stdio，
                            不监听端口、不联网；写工具需二次授权并写本地审计）

查询
  -v, --version             版本号
  -h, --help                本帮助
  --paths [--json]          显示设置 / 规则 / 历史 / 峰值 / 日志的实际路径
  --scan [--json]           扫描一次并输出结果（不开窗口）
  --trim [--apply]          预览将清理的进程；加 --apply 才真正清理
  --scheduled-clean         仅供计划任务兜底：主程序不在时按定时清理口径清一次
                            （电池 / 锁屏 / 全屏 / 会议 / 今天已跳过都自动让路）
  --export-rules [路径]      把当前规则导出成 rules.json（默认写到配置目录）
  --export-template [路径]   把自定义规则导出成可分享的模板（默认配置目录）
  --import-template 路径     导入规则模板；加 --dry-run 只预览不写盘
  --export-pack [路径]       把自定义规则导出为带版本与 SHA-256 校验的规则包
  --preview-pack 路径|链接   只读校验规则包 / ramc:// 导入链接并输出预览
  --import-pack 路径|链接    显式导入规则包：默认只预览，加 --apply 才写入
                            加 --trust-signer 时把已验签公钥记入本机信任表
  --rule-pack-report [路径]  导出团队规则分发合规报告 JSON（可配合 --rule-pack 指定包）
  --rule-pack 路径           配合 --rule-pack-report：加入待评估规则包（可重复）
  --rule-pack-audit          查看最近规则包分发审计记录（配合 --json 输出完整结构）
  --register-protocol        注册 ramc:// 规则包导入链接（仅当前用户）
  --unregister-protocol      取消注册 ramc:// 链接
  --protocol-status          查看 ramc:// 协议注册状态
  --policy-status [--json]   查看企业策略（policy.json / 组策略）来源、版本、签名与生效项
--admin-view [--json]      查看本机 / 团队配置管理摘要（只读、不上传；与设置页一致）
  --validate-policy [路径]   校验企业策略文件（含签名与信任链；默认校验当前生效文件）
  --policy-report [路径]     导出企业策略合规结论 JSON（默认用户目录）
  --trust-policy-key 公钥.json  把管理员策略验签公钥加入机器级信任表（需管理员）
  --export-policy-template [路径]  导出空白企业策略模板（默认用户目录）
  --export-ignore [路径]     把未识别进程忽略名单导出成可分享的模板
  --import-ignore 路径       导入忽略名单；加 --dry-run 只预览不写盘
                            加 --skip-stale 跳过本机找不到的路径条目
  --export-scan [路径]       扫描一次并把结果写成 CSV（默认写到数据目录）
  --compare-scan A.csv B.csv 对比两份扫描 CSV，按 Agent 列出增减
                            可加 --min-delta MB 只看超过阈值的项
  --diag-pack [路径]         收集环境、脱敏配置、扫描结果与日志尾部，
                            打成一个 zip（默认写到数据目录）
  --snapshot [路径]          收集问题现场快照（扫描/趋势/回读/规则命中/自身占用/
                            日志尾部/备注），按 .json 或 .zip 输出
  --snapshot-note 文本       配合 --snapshot 写入问题备注（写入前同样脱敏）
  --export-history [路径]    把清理历史导出成 CSV（默认写到当前目录）
  --guard-status [--json]    查看性能守护当前配置、有效状态、守护目标与预算上限
  --cleanup-skips [--json]   列出「一键优化跳过名单」（含限时到期与采纳率 / 清理有效率）
  --skip-agent 规则id [--skip-days N]
                            把一个 Agent 加入跳过名单（等同界面点「一键优化跳过」）；
                            传 --skip-days 为限时跳过，N 天后自动恢复（不传为永久）
  --unskip-agent 规则id      从跳过名单移出（按 Agent 恢复）
  --expire-cleanup-skips     按时间恢复所有已到期的限时跳过项
  --cleanup-advice [--json]  基于回读数据列出「清了也白清」的智能跳过建议与量化指标
  --clear-cleanup-skips      清空整个跳过名单
  --check-update [目录]      只读检查本地更新源（可按 --update-channel 指定 stable/beta），
                            只提示已验签候选，不安装
  --verify-update 清单       校验签名更新清单（可选 --asset 资产核对大小与 SHA-256）
  --stage-update 清单 --asset 资产 --target-exe 目标
                            验签并暂存新 exe 与更新脚本，不替换任何文件
  --apply-update 清单 --asset 资产 --target-exe 目标 [--restart]
                            人工确认后暂存并启动脚本：等待当前进程退出再替换，
                            替换前自动备份，失败自动还原；--restart 替换后拉起
  --rollback-update [备份]   用最近一次（或指定）备份回滚目标 exe
  --trust-update-key 公钥.json  把更新验签公钥记入本机信任表（不联网）
  --update-channel stable|beta  配合 --check-update 或默认配置的更新通道
  --update-feed 目录         配合 --check-update 指定本地更新源（也可在设置页配置）
  --asset 路径               配合 --verify-update / --stage-update / --apply-update
  --target-exe 路径          指定被替换的程序（源码模式下必填）
  --manifest=路径 / --asset=路径 / --target-exe=路径 也支持等号写法

通用参数
  --data-dir 路径           把所有数据（设置/规则/历史/峰值/日志）收进该目录
  --lang 语言               CLI 导出报告使用的语言：zh-CN / zh-TW / en / ja（默认跟随设置）
                            也可用环境变量 RAMC_DATA_DIR；图形界面同样生效
  --policy-file 路径         使用指定企业策略文件（预览/测试；默认读 ProgramData）
                            也可用环境变量 RAMC_POLICY_FILE

--trim 可选参数
  --layer l1|l2|all         清理层级，默认 all（l1=进程工作集，l2=系统缓存）
  --pid 1234,5678           只清理指定 PID（显式手动选择，不受批量阈值/跳过名单限制）
  --agent doubao,cursor     只清理指定规则 id（见 --scan 输出；显式手动选择）
  --include-kept            连「保留」进程一起清理（默认跳过）
  --sample-ms 0..3000       代价采样窗口，覆盖配置里的 cleanup.cost_sample_ms

  批量模式（未指定 --pid / --agent）会应用跳过名单；若企业策略托管
  cleanup.min_process_memory_mb，批量 --trim --apply 会强制启用最小内存阈值。

示例
  RamC --scan --json > scan.json
  RamC --trim --pid 1234
  RamC --trim --agent doubao --layer l1 --apply
  RamC --scheduled-clean --json
  RamC --export-template D:\\rules\\team.json
  RamC --import-template D:\\rules\\team.json --dry-run
  RamC --export-pack D:\\rules\\team.rpack.json
  RamC --preview-pack D:\\rules\\team.rpack.json
  RamC --import-pack "ramc://import?path=D%3A%5Crules%5Cteam.rpack.json" --apply
  RamC --export-scan D:\\logs\\scan.csv
  RamC --import-ignore team.json --skip-stale
  RamC --data-dir D:\\Portable\\RamC
  RamC --cleanup-skips --json
  RamC --cleanup-advice --json
  RamC --skip-agent doubao --skip-days 7
  RamC --expire-cleanup-skips
  RamC --policy-status --json
  RamC --admin-view --json
  RamC --validate-policy D:\\policy.json
  RamC --policy-report D:\\policy-compliance.json
  RamC --trust-policy-key D:\\policy-public.json
  RamC --rule-pack-report D:\\rules-compliance.json --rule-pack D:\\rules\\team.rpack.json
  RamC --rule-pack-audit --json
  RamC --export-policy-template D:\\policy-template.json
  RamC --verify-update D:\\update\\manifest.json --asset D:\\update\\RamC-0.61.0.exe
  RamC --trust-update-key D:\\update\\public_key.json
  RamC --apply-update D:\\update\\manifest.json --asset D:\\update\\RamC-0.61.0.exe
  RamC --rollback-update
"""

_LAYER_LABELS = {"l1": "L1 进程工作集", "l2": "L2 系统缓存", "all": "L1 + L2"}
_ENCODING_READY = False
_CONSOLE_READY = False


# ----------------------------------------------------------------------
# 输出
# ----------------------------------------------------------------------
def _ensure_console() -> None:
    """windowed 打包后 stdout 经常不可用：挂到父控制台，否则 --version 什么都看不到。

    源码运行时 stdout 正常，直接沿用，不去碰 pytest/capsys。
    windowed exe 即使被 `>` 重定向，Python 也可能给出指向无效句柄的伪装流：
    这时先看 Win32 标准输出句柄，是文件/管道就包成文本流，保证
    `--scan --json > x` 真的写进文件；只有句柄是控制台时才 AttachConsole + CONOUT$。
    """
    global _CONSOLE_READY
    if _CONSOLE_READY or not sys.platform.startswith("win"):
        return
    _CONSOLE_READY = True
    # 源码运行时 stdout 是正常流（pytest/capsys 也靠它），不要替换；
    # 打包成 windowed exe 后，即使被 `>` 重定向，sys.stdout 也可能是一个
    # 指向无效句柄的伪装流，必须按 Win32 标准句柄重新包一次。
    if sys.stdout is not None and not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        kernel = ctypes.windll.kernel32
        kernel.GetStdHandle.restype = ctypes.c_void_p
        kernel.GetFileType.argtypes = [ctypes.c_void_p]
        kernel.GetFileType.restype = ctypes.c_uint
        handle = kernel.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        file_type = kernel.GetFileType(handle) if handle else 0
        # FILE_TYPE_DISK=1 / FILE_TYPE_PIPE=3：重定向到文件或管道，优先于控制台
        if file_type in (1, 3):
            import msvcrt

            fd = msvcrt.open_osfhandle(int(handle), os.O_WRONLY)
            stream = os.fdopen(
                fd, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False
            )
            sys.stdout = stream
            sys.stderr = stream
            return
        kernel.AttachConsole(-1)
        stream = open("CONOUT$", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        sys.stdout = stream
        sys.stderr = stream
    except Exception:  # noqa: BLE001 - 没有控制台是正常情况
        pass


def sanitize_terminal_text(text: str) -> str:
    """把 C0/C1 控制字符替换为可见转义，阻断 ESC/OSC 终端注入。

    保留换行、回车、制表符；DEL 与 C1 控制字符（0x7F–0x9F）同样转义。
    """
    out: List[str] = []
    for ch in str(text):
        code = ord(ch)
        if ch in "\n\r\t":
            out.append(ch)
        elif code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            out.append(f"\\x{code:02x}")
        else:
            out.append(ch)
    return "".join(out)


def _escape_json_terminal_controls(text: str) -> str:
    """JSON 文本里的 DEL/C1 改为等值 \\uXXXX，避免终端把原始 C1 当控制序列。"""
    out: List[str] = []
    for ch in text:
        code = ord(ch)
        if code == 0x7F or 0x80 <= code <= 0x9F:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


def _out(text: str = "") -> None:
    """统一的文本出口：stdout 可能是 None（windowed 无控制台），不能直接 print。"""
    global _ENCODING_READY
    _ensure_console()
    stream = sys.stdout
    if stream is None:
        return
    # 被重定向到文件/管道时强制 UTF-8：中文在 cp936 下写出、下游按 UTF-8 读就是乱码。
    # 真正的终端（isatty）保持系统代码页，否则在 cmd 里会花屏。
    if not _ENCODING_READY:
        _ENCODING_READY = True
        try:
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None and not stream.isatty():
                reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):  # pragma: no cover
            pass
    try:
        stream.write(sanitize_terminal_text(text) + "\n")
        stream.flush()
    except (OSError, ValueError):  # 控制台已关闭
        pass


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------
def parse_args(argv: Sequence[str]) -> Dict[str, Any]:
    """把命令行拆成 {command, flags, values}；不合法时抛 ValueError。

    command 取值：help / version / scan / trim / scheduled_clean / export_rules /
    export_template / import_template / export_ignore / import_ignore / export_scan /
    export_history / paths / cleanup_skips / skip_agent / unskip_agent / clear_cleanup_skips /
    expire_cleanup_skips / cleanup_advice /
    policy_status / validate_policy / export_policy_template。
    """
    args = [str(item) for item in argv[1:]]
    result: Dict[str, Any] = {"command": "", "flags": set(), "values": {}}

    def take_value(index: int, name: str) -> Tuple[str, int]:
        if index + 1 >= len(args) or args[index + 1].startswith("-"):
            raise ValueError(f"{name} 需要一个值")
        return args[index + 1], index + 1

    index = 0
    while index < len(args):
        item = args[index]
        lowered = item.lower()
        if lowered in ("-h", "--help", "/?"):
            result["command"] = "help"
        elif lowered in ("-v", "--version"):
            result["command"] = result["command"] or "version"
        elif lowered == "--scan":
            result["command"] = "scan"
        elif lowered == "--trim":
            result["command"] = "trim"
        elif lowered == "--scheduled-clean":
            # 计划任务兜底拉起：程序不在时按定时清理口径清一次，跑完即退
            result["command"] = "scheduled_clean"
        elif lowered == "--mcp":
            result["command"] = "mcp"
        elif lowered == "--paths":
            result["command"] = result["command"] or "paths"
        elif lowered == "--export-rules":
            result["command"] = "export_rules"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--export-history":
            result["command"] = "export_history"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--export-scan":
            result["command"] = "export_scan"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--diag-pack":
            result["command"] = "diag_pack"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--snapshot":
            result["command"] = "snapshot"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--snapshot-note":
            if index + 1 >= len(args):
                raise ValueError("--snapshot-note 需要一段备注文本")
            result["command"] = result["command"] or "snapshot"
            result["values"]["note"] = args[index + 1]
            index += 1
        elif lowered == "--compare-scan":
            result["command"] = "compare_scan"
            values: List[str] = []
            while index + 1 < len(args) and len(values) < 2 and not args[index + 1].startswith("-"):
                index += 1
                values.append(args[index])
            if len(values) != 2:
                raise ValueError("--compare-scan 需要两个 CSV：基准 对照")
            result["values"]["before"], result["values"]["after"] = values
        elif lowered == "--export-ignore":
            result["command"] = "export_ignore"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--import-ignore":
            result["command"] = "import_ignore"
            value, index = take_value(index, item)
            result["values"]["path"] = value
        elif lowered == "--export-template":
            result["command"] = "export_template"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--import-template":
            result["command"] = "import_template"
            value, index = take_value(index, item)
            result["values"]["path"] = value
        elif lowered == "--export-pack":
            result["command"] = "export_pack"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--preview-pack":
            result["command"] = "preview_pack"
            value, index = take_value(index, item)
            result["values"]["source"] = value
        elif lowered == "--import-pack":
            result["command"] = "import_pack"
            value, index = take_value(index, item)
            result["values"]["source"] = value
        elif lowered == "--rule-pack-report":
            result["command"] = "rule_pack_report"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered.startswith("--rule-pack-report="):
            result["command"] = "rule_pack_report"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--rule-pack-report 需要一个值")
            result["values"]["path"] = value
        elif lowered == "--rule-pack":
            value, index = take_value(index, item)
            packs = result["values"].setdefault("packs", [])
            if not isinstance(packs, list):
                raise ValueError("--rule-pack 参数结构错误")
            packs.append(value)
        elif lowered == "--rule-pack-audit":
            result["command"] = "rule_pack_audit"
        elif lowered == "--register-protocol":
            result["command"] = "register_protocol"
        elif lowered == "--unregister-protocol":
            result["command"] = "unregister_protocol"
        elif lowered == "--protocol-status":
            result["command"] = result["command"] or "protocol_status"
        elif lowered == "--guard-status":
            result["command"] = result["command"] or "guard_status"
        elif lowered == "--policy-status":
            result["command"] = result["command"] or "policy_status"
        elif lowered == "--admin-view":
            result["command"] = "admin_view"
        elif lowered == "--validate-policy":
            result["command"] = "validate_policy"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--export-policy-template":
            result["command"] = "export_policy_template"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered == "--policy-report":
            result["command"] = "policy_report"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["path"] = args[index + 1]
                index += 1
        elif lowered.startswith("--policy-report="):
            result["command"] = "policy_report"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--policy-report 需要一个值")
            result["values"]["path"] = value
        elif lowered == "--trust-policy-key":
            result["command"] = "trust_policy_key"
            value, index = take_value(index, item)
            result["values"]["key"] = value
        elif lowered.startswith("--trust-policy-key="):
            result["command"] = "trust_policy_key"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--trust-policy-key 需要一个值")
            result["values"]["key"] = value
        elif lowered == "--policy-file":
            value, index = take_value(index, item)
            result["values"]["policy_file"] = value
        elif lowered == "--check-update":
            result["command"] = "check_update"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["feed"] = args[index + 1]
                index += 1
        elif lowered.startswith("--check-update="):
            result["command"] = "check_update"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--check-update 需要一个更新源目录")
            result["values"]["feed"] = value
        elif lowered in ("--update-channel", "--update-feed"):
            value, index = take_value(index, item)
            result["values"][lowered[2:].replace("-", "_")] = value
        elif lowered.startswith("--update-channel=") or lowered.startswith("--update-feed="):
            key, _, value = item[2:].partition("=")
            value = value.strip()
            if not value:
                raise ValueError(f"--{key} 需要一个值")
            result["values"][key.replace("-", "_")] = value
        elif lowered in ("--verify-update", "--stage-update", "--apply-update"):
            result["command"] = lowered[2:].replace("-", "_")
            value, index = take_value(index, item)
            result["values"]["manifest"] = value
        elif lowered == "--rollback-update":
            result["command"] = "rollback_update"
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                result["values"]["backup"] = args[index + 1]
                index += 1
        elif lowered == "--trust-update-key":
            result["command"] = "trust_update_key"
            value, index = take_value(index, item)
            result["values"]["key"] = value
        elif lowered in ("--asset", "--target-exe", "--manifest"):
            value, index = take_value(index, item)
            result["values"][lowered[2:].replace("-", "_")] = value
        elif lowered == "--restart":
            result["flags"].add("restart")
        elif lowered.startswith("ramc://"):
            # 通过系统协议处理器拉起：协议唤起只能是唯一参数，且链接形状必须合法；
            # 旧版未加引号的注册命令被拆分注入的额外参数在这里直接拒绝。
            if len(args) != 1 or index != 0:
                raise ValueError("ramc:// 链接必须作为唯一参数传入")
            from .url_protocol import parse_import_url

            _target, _error = parse_import_url(item)
            if _error:
                raise ValueError(f"规则包链接无效：{_error}")
            result["values"]["open_rule_pack_url"] = item
        elif lowered == "--cleanup-skips":
            result["command"] = "cleanup_skips"
        elif lowered == "--clear-cleanup-skips":
            result["command"] = "clear_cleanup_skips"
        elif lowered == "--expire-cleanup-skips":
            result["command"] = "expire_cleanup_skips"
        elif lowered == "--cleanup-advice":
            result["command"] = "cleanup_advice"
        elif lowered == "--skip-days":
            value, index = take_value(index, item)
            result["values"]["skip_days"] = value
        elif lowered in ("--skip-agent", "--unskip-agent"):
            result["command"] = "skip_agent" if lowered == "--skip-agent" else "unskip_agent"
            value, index = take_value(index, item)
            result["values"]["rule_id"] = value
        elif lowered == "--json":
            result["flags"].add("json")
        elif lowered == "--autostart":
            result["flags"].add("autostart")
        elif lowered == "--recover":
            # 唤醒守护（任务计划）/ RegisterApplicationRestart 拉起：无命令行动作，
            # 交给 GUI 走「静默回托盘 + 复核托盘图标」的启动路径
            result["flags"].add("recover")
        elif lowered == "--apply":
            result["flags"].add("apply")
        elif lowered == "--dry-run":
            result["flags"].add("dry_run")
        elif lowered == "--trust-signer":
            result["flags"].add("trust_signer")
        elif lowered == "--skip-stale":
            result["flags"].add("skip_stale")
        elif lowered == "--include-kept":
            result["flags"].add("include_kept")
        elif lowered == "--data-dir":
            value, index = take_value(index, item)
            result["values"]["data_dir"] = value
        elif lowered == "--lang":
            value, index = take_value(index, item)
            if value not in ("system", *i18n.SUPPORTED_LOCALES):
                raise ValueError(
                    "--lang 只支持：" + " / ".join(("system", *i18n.SUPPORTED_LOCALES))
                )
            result["values"]["lang"] = value
        elif lowered in ("--layer", "--pid", "--agent", "--sample-ms", "--min-delta"):
            value, index = take_value(index, item)
            result["values"][lowered[2:].replace("-", "_")] = value
        elif lowered.startswith("--import-template="):
            result["command"] = "import_template"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--import-template 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--export-template="):
            result["command"] = "export_template"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--export-template 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--export-pack="):
            result["command"] = "export_pack"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--export-pack 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--preview-pack=") or lowered.startswith("--import-pack="):
            key, _, value = item[2:].partition("=")
            value = value.strip()
            if not value:
                raise ValueError(f"--{key} 需要一个值")
            result["command"] = key.replace("-", "_")
            result["values"]["source"] = value
        elif lowered.startswith("--validate-policy="):
            result["command"] = "validate_policy"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--validate-policy 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--export-policy-template="):
            result["command"] = "export_policy_template"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--export-policy-template 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--policy-file="):
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--policy-file 需要一个值")
            result["values"]["policy_file"] = value
        elif (
            lowered.startswith("--verify-update=")
            or lowered.startswith("--stage-update=")
            or lowered.startswith("--apply-update=")
        ):
            key, _, value = item[2:].partition("=")
            value = value.strip()
            if not value:
                raise ValueError(f"--{key} 需要一个值")
            result["command"] = key.replace("-", "_")
            result["values"]["manifest"] = value
        elif lowered.startswith("--trust-update-key="):
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--trust-update-key 需要一个值")
            result["command"] = "trust_update_key"
            result["values"]["key"] = value
        elif (
            lowered.startswith("--asset=")
            or lowered.startswith("--target-exe=")
            or lowered.startswith("--manifest=")
        ):
            key, _, value = item[2:].partition("=")
            value = value.strip()
            if not value:
                raise ValueError(f"--{key} 需要一个值")
            result["values"][key.replace("-", "_")] = value
        elif lowered.startswith("--import-ignore="):
            result["command"] = "import_ignore"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--import-ignore 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--export-ignore="):
            result["command"] = "export_ignore"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--export-ignore 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--diag-pack="):
            result["command"] = "diag_pack"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--diag-pack 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--snapshot-note="):
            result["command"] = result["command"] or "snapshot"
            value = item.split("=", 1)[1]
            if not value.strip():
                raise ValueError("--snapshot-note 需要一个值")
            result["values"]["note"] = value
        elif lowered.startswith("--snapshot="):
            result["command"] = "snapshot"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--snapshot 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--skip-agent=") or lowered.startswith("--unskip-agent="):
            key, _, value = item[2:].partition("=")
            value = value.strip()
            if not value:
                raise ValueError(f"--{key} 需要一个值")
            result["command"] = "skip_agent" if key == "skip-agent" else "unskip_agent"
            result["values"]["rule_id"] = value
        elif lowered.startswith("--export-scan="):
            result["command"] = "export_scan"
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--export-scan 需要一个值")
            result["values"]["path"] = value
        elif lowered.startswith("--skip-days="):
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--skip-days 需要一个值")
            result["values"]["skip_days"] = value
        elif lowered.startswith("--data-dir="):
            value = item.split("=", 1)[1].strip()
            if not value:
                raise ValueError("--data-dir 需要一个值")
            result["values"]["data_dir"] = value
        elif lowered.startswith("--lang="):
            value = item.split("=", 1)[1].strip()
            if value not in ("system", *i18n.SUPPORTED_LOCALES):
                raise ValueError(
                    "--lang 只支持：" + " / ".join(("system", *i18n.SUPPORTED_LOCALES))
                )
            result["values"]["lang"] = value
        elif (
            lowered.startswith("--layer=")
            or lowered.startswith("--pid=")
            or lowered.startswith("--agent=")
            or lowered.startswith("--sample-ms=")
            or lowered.startswith("--min-delta=")
        ):
            key, _, value = item[2:].partition("=")
            if not value:
                raise ValueError(f"--{key} 需要一个值")
            result["values"][key.replace("-", "_")] = value
        else:
            raise ValueError(f"未知参数：{item}")
        index += 1

    if not result["command"]:
        result["command"] = ""  # 空 = 启动界面
    return result


# ----------------------------------------------------------------------
# 扫描
# ----------------------------------------------------------------------
def scan_payload(config: Config) -> Dict[str, Any]:
    """扫描一次，返回可直接 json.dumps 的结构（不含任何 Qt 对象）。"""
    scanner = AgentScanner(config)
    statuses = scanner.scan(config.enabled_rules())
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "config_version": CONFIG_VERSION,
        "scan_ms": scanner.last_scan_ms,
        "scan_timings": scanner.last_timings.to_dict(),
        "agents": [_agent_dict(status) for status in statuses],
    }


def _agent_dict(status: AgentStatus) -> Dict[str, Any]:
    return {
        "id": status.rule_id,
        "name": status.name,
        "vendor": status.vendor,
        "enabled": status.enabled,
        "builtin": status.builtin,
        "running": status.running,
        "process_count": status.process_count,
        "total_mb": status.total_memory_mb,
        "private_mb": status.total_private_mb,
        "cpu_percent": status.cpu_percent,
        "idle_sec": status.idle_sec,
        "processes": [
            {
                "pid": proc.pid,
                "name": proc.name,
                "mb": proc.memory_mb,
                "private_mb": proc.private_mb,
                "can_clean": proc.can_clean,
                "keep_hint": proc.keep_hint,
                "reason": proc.match_reason,
            }
            for proc in status.processes
        ],
    }


def _width(text: str) -> int:
    """终端显示宽度：中文/全角算 2 列，用于把表格对齐。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, width: int, align: str = "left") -> str:
    padding = max(0, width - _width(text))
    if align == "right":
        return " " * padding + text
    return text + " " * padding


def render_scan_table(payload: Dict[str, Any]) -> str:
    """把扫描结果排成人可读的表格（只列运行中的 Agent）。"""
    rows = [agent for agent in payload["agents"] if agent["running"]]
    header = ("Agent", "进程", "工作集", "私有", "CPU", "空闲")
    table = [header]
    for agent in rows:
        table.append(
            (
                f"{agent['name']}({agent['id']})",
                str(agent["process_count"]),
                fmt_mb(agent["total_mb"]),
                fmt_mb(agent["private_mb"]),
                f"{agent['cpu_percent']:.0f}%",
                f"{agent['idle_sec']:.0f}s",
            )
        )

    widths = [max(_width(row[i]) for row in table) for i in range(len(header))]
    lines = []
    for position, row in enumerate(table):
        cells = [
            _pad(row[0], widths[0]),
            _pad(row[1], widths[1], "right"),
            _pad(row[2], widths[2], "right"),
            _pad(row[3], widths[3], "right"),
            _pad(row[4], widths[4], "right"),
            _pad(row[5], widths[5], "right"),
        ]
        lines.append("  ".join(cells).rstrip())
        if position == 0:
            lines.append("  ".join("-" * width for width in widths))

    total = sum(agent["total_mb"] for agent in rows)
    lines.append("")
    lines.append(
        f"运行中 {len(rows)} 个 Agent，合计 {fmt_mb(total)}；扫描耗时 {payload['scan_ms']:.0f} ms"
    )
    timings = payload.get("scan_timings") or {}
    stages = timings.get("stages") or {}
    if stages:
        labels = {
            "enumerate": "枚举",
            "cmdline": "命令行",
            "match": "匹配",
            "memory": "内存",
            "children": "子进程",
            "unmatched": "未识别",
            "summarize": "汇总",
        }
        ordered = sorted(
            ((str(key), float(value or 0.0)) for key, value in stages.items()),
            key=lambda item: -item[1],
        )[:4]
        lines.append(
            "耗时构成："
            + " · ".join(f"{labels.get(key, key)} {value:.1f} ms" for key, value in ordered)
        )
    idle = [agent["name"] for agent in payload["agents"] if not agent["running"]]
    if idle:
        lines.append("未运行：" + "、".join(idle))
    return "\n".join(lines)


def _emit_json(payload: Dict[str, Any]) -> None:
    """把 JSON 以 **UTF-8 字节** 写到 stdout。

    不能直接 print：打包成 windowed exe 后 stdout 重定向到文件时用的是系统
    代码页（简中默认 cp936），中文会变成 GBK 字节，下游按 UTF-8 读就是乱码，
    json.load 直接失败。JSON 是机器契约，必须固定 UTF-8。
    """
    text = _escape_json_terminal_controls(json.dumps(payload, ensure_ascii=False, indent=2))
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        try:
            buffer.write((text + "\n").encode("utf-8"))
            buffer.flush()
            return
        except (OSError, ValueError):
            # windowed exe 的伪装流可能没有可写句柄；退回 _out 至少别崩
            pass
    _out(text)


# ----------------------------------------------------------------------
# 清理
# ----------------------------------------------------------------------
def build_cleanup_plan(
    config: Config, values: Dict[str, str], include_kept: bool = False
) -> Tuple[List[int], Dict[str, Any], List[str]]:
    """解析 --pid / --agent，返回 (pids, cleanup_options, 说明行)。"""
    from .memory import cleanup_options_differ, normalize_cleanup_options

    raw_options = config.section("cleanup")
    options = normalize_cleanup_options(raw_options)
    if cleanup_options_differ(raw_options, options):
        notes_cleanup_issue = True
    else:
        notes_cleanup_issue = False
    layer = (values.get("layer") or "all").lower()
    if layer not in _LAYER_LABELS:
        raise ValueError(f"--layer 只能是 l1 / l2 / all，收到 {layer}")
    managed: List[str] = []
    if config.is_managed("cleanup.process_working_set"):
        managed.append("cleanup.process_working_set")
    else:
        options["process_working_set"] = layer in ("l1", "all")
    if config.is_managed("cleanup.system_cache_enabled"):
        managed.append("cleanup.system_cache_enabled")
    else:
        options["system_cache_enabled"] = layer in ("l2", "all")

    notes: List[str] = [f"层级：{_LAYER_LABELS[layer]}"]
    if notes_cleanup_issue:
        notes.append("清理配置中的阈值 / 采样窗口 / 跳过名单超出安全边界，已按合法区间夹取")
    if managed:
        notes.append("企业策略管理的项已忽略命令行覆盖：" + "、".join(managed))
    sample = values.get("sample_ms")
    if sample:
        try:
            sample_ms = int(sample)
        except ValueError as exc:
            raise ValueError(f"--sample-ms 需要整数毫秒，收到 {sample}") from exc
        if config.is_managed("cleanup.cost_sample_ms"):
            notes.append("企业策略管理的 cleanup.cost_sample_ms 已忽略 --sample-ms")
        else:
            # 越界直接夹取而不是报错：这个参数是调参用的，钳到合法区间更有用
            options["cost_sample_ms"] = max(0, min(3000, sample_ms))
    notes.append(f"代价采样窗口：{options.get('cost_sample_ms', 250)} ms")
    explicit_pids = _split_pids(values.get("pid", ""))
    agent_ids = {
        item.strip().lower() for item in (values.get("agent") or "").split(",") if item.strip()
    }

    pids: List[int] = []
    batch_mode = not explicit_pids and not agent_ids
    if batch_mode:
        try:
            skip_ids = {
                str(item or "").strip().lower()
                for item in config.cleanup_skip_ids()
                if str(item or "").strip()
            }
        except Exception:  # noqa: BLE001 - 跳过名单损坏不应让清理预览崩溃
            skip_ids = set()
        skipped_agents = 0
        scanner = AgentScanner(config)
        for status in scanner.scan(config.enabled_rules()):
            if not status.running:
                continue
            if status.rule_id.strip().lower() in skip_ids:
                skipped_agents += 1
                continue
            pids.extend(status.cleanable_pids)
        notes.append("未指定 --pid/--agent，目标为所有运行中 Agent 的可清理进程")
        if skipped_agents:
            notes.append(f"已按跳过名单跳过 {skipped_agents} 个 Agent")
        if config.is_managed("cleanup.min_process_memory_mb"):
            notes.append(
                "企业策略管理的 cleanup.min_process_memory_mb 已生效："
                "批量清理将启用最小进程内存阈值"
            )
    else:
        if explicit_pids:
            pids.extend(explicit_pids)
            notes.append(f"指定 PID：{', '.join(str(pid) for pid in explicit_pids)}")
        if agent_ids:
            scanner = AgentScanner(config)
            matched_names: List[str] = []
            matched_ids: set = set()
            for status in scanner.scan(config.enabled_rules()):
                if status.rule_id.lower() not in agent_ids or not status.running:
                    continue
                matched_ids.add(status.rule_id.lower())
                matched_names.append(status.name)
                pids.extend(status.cleanable_pids)
            # 用 id 比对，不能用显示名：豆包的 id 是 doubao、名字是「豆包」，
            # 早先拿名字去减 id，导致明明扫到了还提示「未匹配到 doubao」
            missing = agent_ids - matched_ids
            notes.append("指定 Agent：" + ("、".join(matched_names) if matched_names else "无"))
            if missing:
                notes.append("未匹配到：" + "、".join(sorted(missing)))

    if not include_kept:
        pids = _drop_kept(pids)
    return _dedupe(pids), options, notes


def _dedupe(pids: List[int]) -> List[int]:
    """去重但保持原顺序，便于输出稳定（不用 set 推导式，可读性差且 mypy 会报错）。"""
    seen = set()
    unique: List[int] = []
    for pid in pids:
        if pid in seen:
            continue
        seen.add(pid)
        unique.append(pid)
    return unique


def _split_pids(text: str) -> List[int]:
    pids = []
    for chunk in (text or "").replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            pids.append(int(chunk))
        except ValueError as exc:
            raise ValueError(f"--pid 里有非数字：{chunk}") from exc
    return pids


def _attach_create_times(pids: List[int]) -> List[tuple[int, float]]:
    """在进入清理前为每个 PID 捕获 create_time，交给 memory.cleanup 防 PID 复用。"""
    import psutil

    targets: List[tuple[int, float]] = []
    for pid in pids:
        try:
            created = float(psutil.Process(pid).create_time())
            if not math.isfinite(created) or created <= 0:
                created = 0.0
        except Exception:  # noqa: BLE001 - 进程已退出时保留 0，由清理层 fail-closed
            created = 0.0
        targets.append((pid, created))
    return targets


def _drop_kept(pids: List[int]) -> List[int]:
    """去掉「保留」进程（命令行解释器、WebView 宿主等）。"""
    from .matcher import classify_process

    kept: List[int] = []
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil 是硬依赖
        return pids
    for pid in pids:
        try:
            name = psutil.Process(pid).name().lower()
        except Exception:  # noqa: BLE001 - 进程可能刚退出
            kept.append(pid)
            continue
        can_clean, _hint = classify_process(name)
        if can_clean:
            kept.append(pid)
    return kept


def run_trim(
    config: Config,
    values: Dict[str, str],
    apply: bool,
    include_kept: bool = False,
    respect_min_size: bool = False,
    json_out: bool = False,
) -> int:
    """执行（或预览）一次清理。返回退出码。"""
    pids, options, notes = build_cleanup_plan(config, values, include_kept)
    batch_mode = not _split_pids(values.get("pid", "")) and not (values.get("agent") or "").strip()
    try:
        min_size_managed = bool(config.is_managed("cleanup.min_process_memory_mb"))
    except Exception:  # noqa: BLE001 - 兼容 Config.__new__ 测试桩 / 策略缺失
        min_size_managed = False
    if not respect_min_size and batch_mode and min_size_managed:
        respect_min_size = True
    if not json_out:
        for note in notes:
            _out(note)

    system_cache = bool(options.get("system_cache_enabled", True))
    if not pids and not system_cache:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "trim",
                    "applied": False,
                    "layer": values.get("layer", "all"),
                    "pids": [],
                    "system_cache": False,
                    "notes": notes + ["没有可清理的进程，且系统缓存清理已关闭"],
                }
            )
        else:
            _out("没有可清理的进程，且系统缓存清理已关闭 —— 无事可做。")
        return 0

    if not apply:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "trim",
                    "applied": False,
                    "layer": values.get("layer", "all"),
                    "pids": pids,
                    "system_cache": system_cache,
                    "notes": notes,
                }
            )
            return 0
        _out(f"\n[dry-run] 将清理 {len(pids)} 个进程：")
        for pid in pids[:40]:
            _out(f"  PID {pid}")
        if len(pids) > 40:
            _out(f"  …另有 {len(pids) - 40} 个")
        if options.get("system_cache_enabled", True):
            _out("  系统缓存：Standby / 文件缓存（需管理员权限）")
        _out("\n加 --apply 才会真正执行。")
        return 0

    from .memory import cleanup

    result = cleanup(_attach_create_times(pids), options, respect_min_size=respect_min_size)
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "trim",
                "applied": True,
                "layer": values.get("layer", "all"),
                "requested_pids": pids,
                "system_cache": system_cache,
                "success": result.success,
                "freed_mb": round(result.freed_mb, 2),
                "reclaimed_mb": round(result.reclaimed_mb, 2),
                "cache_freed_mb": round(result.cache_freed_mb, 2),
                "cleaned_processes": result.cleaned_processes,
                "skipped_processes": result.skipped_processes,
                "system_actions": result.system_actions,
                "notes": notes + result.notes,
                "errors": result.errors,
                "duration_ms": round(result.duration_ms, 1),
                "refaults": result.refaults,
                "io_read_mb": round(result.io_read_mb, 2),
                "io_write_mb": round(result.io_write_mb, 2),
                "cost_measured": result.cost_measured,
            }
        )
        return 0 if result.success else 1
    _out("")
    _out(result.summary())
    if result.errors:
        for error in result.errors[:10]:
            _out(f"  错误：{error}")
    _out(f"耗时 {result.duration_ms:.0f} ms")
    return 0 if result.success else 1


# ----------------------------------------------------------------------
# 计划任务兜底清理
# ----------------------------------------------------------------------
def run_scheduled_clean(config: Config, json_out: bool = False) -> int:
    """计划任务兜底：程序不在时按「定时清理」的口径清一次，跑完即退。

    这条路径由 Windows 任务计划拉起（见 app/core/schedule_task.py），所以判断
    顺序和界面里的定时清理保持一致，且**任何一条不满足都只跳过、不记账**：
      1. 定时清理没开 → 跳过；
      2. 主程序在跑 → 跳过（它自己的定时器会处理，避免两边同时清）；
      3. 今天从托盘跳过 → 跳过；
      4. 电池供电且要求跳过 → 跳过；
      5. 锁屏 / 全屏 / 演示 / 会议 → 让路（解锁或退出全屏后，界面里的定时器
         与下一次计划任务触发会自然补上）；
      6. 没有低活跃的可清理 Agent → 跳过。
    只走 L1：计划任务是普通权限，L2 系统缓存既清不动也不该在后台偷偷做。
    """
    from datetime import datetime

    from ..log import get_logger
    from .presence import avoid_reason, detect
    from .schedule import is_on_battery, pick_cleanable_pids, slot_key
    from .single_instance import gui_running

    logger = get_logger("scheduled")

    def _skip(reason: str) -> int:
        payload: Dict[str, Any] = {
            "app": APP_NAME,
            "version": APP_VERSION,
            "command": "scheduled_clean",
            "applied": False,
            "reason": reason,
        }
        if json_out:
            _emit_json(payload)
        else:
            _out(f"计划任务清理跳过：{reason}")
        logger.info("计划任务清理跳过：%s", reason)
        return 0

    if not bool(config.get("cleanup.schedule_enabled", False)):
        return _skip("定时清理未开启")
    if not bool(config.get("cleanup.process_working_set", True)):
        return _skip("工作集清理（L1）已关闭")
    if gui_running():
        return _skip("主程序正在运行，交给它自己的定时器")
    today = time.strftime("%Y-%m-%d")
    if str(config.get("meta.schedule_skip_date", "") or "") == today:
        return _skip("今天已从托盘跳过")
    if bool(config.get("cleanup.schedule_skip_on_battery", True)) and is_on_battery():
        return _skip("电池供电，按设置跳过")
    scene = avoid_reason(config, detect())
    if scene:
        return _skip(f"场景避让（{scene}）")

    scanner = AgentScanner(config)
    statuses = scanner.scan(config.enabled_rules())
    pids = pick_cleanable_pids(
        statuses,
        set(config.cleanup_skip_ids()),
        quiet_only=bool(config.get("cleanup.schedule_quiet_only", True)),
        idle_cpu_max=float(config.get("monitor.alert_idle_cpu_max", 5.0)),
    )
    if not pids:
        return _skip("没有低活跃的可清理 Agent")

    from .memory import cleanup, normalize_cleanup_options, protected_names
    from .report import append_schedule_event

    # 计划任务兜底只允许 L1，且不能把 cleanup 配置里的系统缓存开关带进后台：
    # 即使当前令牌有管理员权限，后台也绝不碰 L2 系统缓存。
    options = normalize_cleanup_options(config.section("cleanup"))
    options["process_working_set"] = True
    options["system_cache_enabled"] = False
    min_mb = float(options.get("min_process_memory_mb", 50) or 0)
    blocked = protected_names(options.get("protected_process_names", []))
    by_pid = {
        int(proc.pid): proc
        for status in statuses
        for proc in (getattr(status, "processes", ()) or ())
        if getattr(proc, "pid", 0)
    }
    pids = [
        pid
        for pid in pids
        if (proc := by_pid.get(pid)) is not None
        and bool(getattr(proc, "can_clean", False))
        and str(getattr(proc, "name", "") or "").lower() not in blocked
        and float(getattr(proc, "memory_mb", 0.0) or 0.0) >= min_mb
    ]
    if not pids:
        return _skip("没有达到清理条件的 Agent（保护名单 / 最小阈值）")
    schedule_targets = [
        (pid, float(getattr(by_pid.get(pid), "create_time", 0.0) or 0.0)) for pid in pids
    ]
    result = cleanup(schedule_targets, options)
    timestamp = time.time()
    slot = slot_key(datetime.now())
    config.set("meta.schedule_last_ts", timestamp, autosave=False)
    config.set("meta.schedule_last_slot", slot, autosave=False)
    config.set("meta.last_cleanup_ts", timestamp, autosave=False)
    config.set("meta.last_cleanup_freed_mb", result.freed_mb, autosave=False)
    # v0.52.0：计划任务兜底拉起的清理也进定时账本，周报才能统计到两条路径的成功率
    append_schedule_event(
        config,
        ts=timestamp,
        trigger="time",
        slot=slot,
        ok=bool(result.success),
        freed_mb=float(result.freed_mb),
        cleaned=int(result.cleaned_processes),
        save=False,
    )
    config.save()
    # 记录页要能看到「这次不是人点的」：scope 写清楚来源，agents 留空（没有逐进程明细）
    config.add_history(
        {
            "ts": timestamp,
            "scope": "定时清理（计划任务兜底）",
            "pids": len(pids),
            "cleaned": result.cleaned_processes,
            "skipped": result.skipped_processes,
            "freed": round(float(result.freed_mb), 1),
            "reclaimed": round(float(result.reclaimed_mb), 1),
            "cache": round(float(result.cache_freed_mb), 1),
            "level": "L1",
            "system": "/".join(result.system_actions),
            "refaults": int(getattr(result, "refaults", 0) or 0),
            "io_read": round(float(getattr(result, "io_read_mb", 0.0) or 0.0), 1),
            "io_write": round(float(getattr(result, "io_write_mb", 0.0) or 0.0), 1),
            "agents": [],
        }
    )
    summary = f"清理 {len(pids)} 个进程，释放 {result.freed_mb:.0f} MB"
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "scheduled_clean",
                "applied": True,
                "pids": pids,
                "success": result.success,
                "freed_mb": round(float(result.freed_mb), 2),
                "reclaimed_mb": round(float(result.reclaimed_mb), 2),
                "duration_ms": round(result.duration_ms, 1),
                "notes": result.notes,
            }
        )
    else:
        _out(f"计划任务清理完成：{summary}")
        if result.errors:
            for error in result.errors[:5]:
                _out(f"  错误：{error}")
    logger.info("计划任务清理完成：%s", summary)
    return 0 if result.success else 1


# ----------------------------------------------------------------------
# 扫描 CSV 导出
# ----------------------------------------------------------------------
def run_export_scan(config: Config, path: Optional[str], json_out: bool = False) -> int:
    """扫描一次并写成 CSV；返回退出码。"""
    from . import datadir
    from .scan_export import default_path as scan_default_path
    from .scan_export import rows_from_statuses, write_csv

    scanner = AgentScanner(config)
    statuses = scanner.scan(config.enabled_rules())
    rows = rows_from_statuses(statuses)
    if path:
        target = Path(path).expanduser()
    else:
        base = datadir.roaming_root()
        target = scan_default_path(base)
    saved, error = write_csv(rows, target)
    running = sum(1 for status in statuses if status.running)
    if saved is None:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "export_scan",
                    "exported": 0,
                    "rows": 0,
                    "path": "",
                    "error": error,
                }
            )
        else:
            _out(f"导出扫描结果失败：{error}")
        return 1
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "export_scan",
                "exported": len(rows),
                "rows": len(rows),
                "running_agents": running,
                "scan_ms": round(scanner.last_scan_ms, 1),
                "path": str(saved),
                "error": "",
            }
        )
    else:
        _out(f"已导出 {len(rows)} 行扫描结果（{running} 个 Agent 在运行）→ {saved}")
        _out(f"扫描耗时 {scanner.last_scan_ms:.0f} ms；CSV 用 UTF-8 带 BOM，Excel 可直接打开。")
    return 0


# ----------------------------------------------------------------------
# 诊断包
# ----------------------------------------------------------------------
def run_diag_pack(config: Config, path: Optional[str], json_out: bool = False) -> int:
    """收集环境 / 脱敏配置 / 扫描结果 / 日志尾部，打成 zip；返回退出码。"""
    from .diagnostic import DiagnosticError, build_pack, pack_members

    target = Path(path).expanduser() if path else None
    try:
        saved = build_pack(config, target)
    except DiagnosticError as exc:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "diag_pack",
                    "path": "",
                    "members": [],
                    "error": str(exc),
                }
            )
        else:
            _out(f"导出诊断包失败：{exc}")
        return 1
    members = pack_members(saved)
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "diag_pack",
                "path": str(saved),
                "members": members,
                "error": "",
            }
        )
    else:
        _out(f"已导出诊断包 → {saved}")
        _out("包含：" + "、".join(members))
        _out("配置与日志已做路径/用户名脱敏，可直接发给维护者。")
    return 0


# ----------------------------------------------------------------------
# 问题现场快照（v0.68.0 / AP78）
# ----------------------------------------------------------------------
def run_snapshot(
    config: Config,
    path: Optional[str],
    note: str = "",
    json_out: bool = False,
) -> int:
    """收集问题现场快照（JSON 或 ZIP）；返回退出码。"""
    from .scene_snapshot import SnapshotError, build_snapshot, snapshot_members

    target = Path(path).expanduser() if path else None
    try:
        saved = build_snapshot(config, target, scan=True, note=note)
    except SnapshotError as exc:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "snapshot",
                    "path": "",
                    "members": [],
                    "error": str(exc),
                }
            )
        else:
            _out(f"导出问题现场快照失败：{exc}")
        return 1
    members = snapshot_members(saved)
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "snapshot",
                "path": str(saved),
                "members": members,
                "error": "",
            }
        )
    else:
        _out(f"已导出问题现场快照 → {saved}")
        _out("包含：" + "、".join(members))
        _out("路径、用户名、凭据与命令行参数值已脱敏，可直接外发。")
    return 0


# ----------------------------------------------------------------------
# 扫描对比
# ----------------------------------------------------------------------
def run_compare_scan(
    before: str,
    after: str,
    min_delta: float = 0.0,
    json_out: bool = False,
) -> int:
    """对比两份扫描 CSV；按 Agent 给出增减。"""
    from .scan_diff import diff_scans, summarize

    if not before or not after:
        _out("用法：--compare-scan 基准.csv 对照.csv [--min-delta 50] [--json]")
        return 2
    diffs, error = diff_scans(Path(before), Path(after))
    if error:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "compare_scan",
                    "error": error,
                    "agents": [],
                }
            )
        else:
            _out(f"无法对比：{error}")
        return 1

    kept = [item for item in diffs if abs(item.delta_mb) >= min_delta]
    summary = summarize(diffs, min_delta)
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "compare_scan",
                "before": str(before),
                "after": str(after),
                "min_delta": min_delta,
                "summary": summary,
                "agents": [
                    {
                        "id": item.agent_id,
                        "name": item.name,
                        "before_mb": item.before_mb,
                        "after_mb": item.after_mb,
                        "delta_mb": item.delta_mb,
                        "delta_private_mb": item.delta_private,
                        "before_processes": item.before_processes,
                        "after_processes": item.after_processes,
                        "new": item.is_new,
                        "gone": item.is_gone,
                    }
                    for item in kept
                ],
            }
        )
        return 0

    if min_delta <= 0:
        # 文本模式默认把「几乎没变」的 Agent 滤掉：19 条 0 MB 会把真正的变化埋掉
        kept = [item for item in diffs if abs(item.delta_mb) >= 0.1]
    if not kept:
        _out(f"两份文件的 Agent 合计变化都在 {min_delta:.0f} MB 以内（共 {len(diffs)} 个 Agent）。")
        return 0
    _out(
        f"合计 {fmt_mb(summary['before_mb'])} → {fmt_mb(summary['after_mb'])}"
        f"（{summary['delta_mb']:+.1f} MB）"
    )
    _out(
        f"涨 {summary['grew']} · 降 {summary['shrunk']} · 新增 {summary['new']} · 退出 {summary['gone']}"
    )
    _out("")
    header = ("Agent", "之前", "之后", "变化", "进程")
    rows = []
    for item in kept[:20]:
        delta = (
            f"新增 {fmt_mb(item.after_mb)}"
            if item.is_new
            else f"退出 -{fmt_mb(item.before_mb)}"
            if item.is_gone
            else f"{item.delta_mb:+.1f} MB"
        )
        rows.append(
            (
                f"{item.name}({item.agent_id})",
                fmt_mb(item.before_mb),
                fmt_mb(item.after_mb),
                delta,
                f"{item.before_processes}→{item.after_processes}",
            )
        )
    table = [header] + rows
    widths = [max(_width(row[i]) for row in table) for i in range(len(header))]
    lines = []
    for position, row in enumerate(table):
        cells = [
            _pad(row[0], widths[0]),
            _pad(row[1], widths[1], "right"),
            _pad(row[2], widths[2], "right"),
            _pad(row[3], widths[3], "right"),
            _pad(row[4], widths[4], "right"),
        ]
        lines.append("  ".join(cells).rstrip())
        if position == 0:
            lines.append("  ".join("-" * width for width in widths))
    _out("\n".join(lines))
    if len(kept) > 20:
        _out(f"…另有 {len(kept) - 20} 条，加 --json 看全部")
    return 0


# ----------------------------------------------------------------------
# 规则导出
# ----------------------------------------------------------------------
def run_export_history(config: Config, path: Optional[str]) -> int:
    """导出清理历史 CSV；没有记录时明确说一声，而不是写一个只有表头的文件。"""
    records = config.history()
    if not records:
        _out("还没有清理记录，无需导出。")
        return 0
    default = time.strftime("RamC-history-%Y%m%d-%H%M.csv", time.localtime())
    target = Path(path).expanduser() if path else Path.cwd() / default
    try:
        saved = config.export_history_csv(str(target))
    except OSError as exc:
        _out(f"导出失败：{exc}")
        return 1
    _out(f"已导出 {len(records)} 条清理记录 → {saved}")
    return 0


def run_export_rules(config: Config, path: Optional[str]) -> int:
    target = config.export_rules(path)
    if target is None:
        _out("导出规则失败，详见日志。")
        return 1
    _out(f"已导出 {len(config.rules)} 条规则到 {target}")
    _out("改完重启程序即可生效；文件里的 id 会覆盖同名规则，新 id 直接追加。")
    return 0


def _default_template_path(config: Config) -> Path:
    """模板默认放在 rules.json 旁边，脚本不传路径时也能找到。"""
    return config.rules_path.with_name("rules-template.json")


def run_export_template(config: Config, path: Optional[str]) -> int:
    """导出**自定义规则**为模板：内置规则不放进去，避免导入方覆盖本地内置项。"""
    from .rule_template_io import export_rules as write_template

    rules = [rule for rule in config.rules if not rule.get("builtin")]
    if not rules:
        _out("当前没有自定义规则可导出；先添加规则，或用 --export-rules 导出完整规则表。")
        return 0
    target = Path(path).expanduser() if path else _default_template_path(config)
    saved, error = write_template(rules, target, title="RamC 自定义规则")
    if saved is None:
        _out(f"导出模板失败：{error}")
        return 1
    _out(f"已导出 {len(rules)} 条自定义规则模板 → {saved}")
    _out("模板不含 id，导入方会生成新规则；内置规则不会被覆盖。")
    return 0


def run_import_template(
    config: Config, path: str, dry_run: bool = False, json_out: bool = False
) -> int:
    """导入模板；默认直接写盘，--dry-run 只预览。"""
    from .rule_template_io import load_rules, prepare_import

    imported, error = load_rules(Path(path))
    if error:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_template",
                    "applied": False,
                    "added": 0,
                    "skipped": 0,
                    "error": error,
                }
            )
        else:
            _out(f"无法导入：{error}")
        return 1
    fresh, skipped = prepare_import(config.rules, imported)
    names = [str(rule.get("name") or rule.get("id")) for rule in fresh]
    if not fresh:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_template",
                    "applied": False,
                    "added": 0,
                    "skipped": skipped,
                    "error": "",
                }
            )
        else:
            _out(f"没有新规则：{len(imported)} 条模板都与现有条件重复或被跳过。")
        return 0
    if dry_run:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_template",
                    "applied": False,
                    "added": 0,
                    "would_add": len(fresh),
                    "skipped": skipped,
                    "rules": names,
                }
            )
        else:
            _out(f"[dry-run] 将新增 {len(fresh)} 条、跳过 {skipped} 条：")
            for name in names[:20]:
                _out(f"  · {name}")
            if len(names) > 20:
                _out(f"  …另有 {len(names) - 20} 条")
            _out("\n去掉 --dry-run 才会写入配置。")
        return 0

    added = config.add_rules(fresh)
    if added != len(fresh):
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_template",
                    "applied": False,
                    "added": added,
                    "skipped": skipped,
                    "error": "写入配置失败，已回滚本次新增",
                }
            )
        else:
            _out("写入配置失败，已回滚本次新增，详见日志。")
        return 1
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "import_template",
                "applied": True,
                "added": added,
                "skipped": skipped,
                "rules": names,
            }
        )
    else:
        _out(f"已导入 {added} 条规则，跳过 {skipped} 条 → {config.path}")
        _out("重启程序后生效；重复导入不会产生重复规则。")
    return 0


def _pack_summary_payload(preview: Any, command: str, **extra: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": command,
        "ok": bool(preview.ok),
        "error": preview.error,
        "path": preview.path,
        "pack": {
            "id": preview.pack_id,
            "name": preview.name,
            "version": preview.version,
            "publisher": preview.publisher,
            "description": preview.description,
            "format_version": preview.format_version,
        },
        "checksum": {"algorithm": "sha256", "value": preview.checksum, "ok": preview.checksum_ok},
        "signature": {
            "status": preview.signature_status,
            "detail": preview.signature_detail,
            "key_id": preview.signer_key_id,
            "trusted": preview.is_trusted_signer,
            "trust_source": preview.trust_source,
            "organization_enforced": preview.organization_enforced,
        },
        "requirements": dict(preview.requirements),
        "deprecation": dict(preview.deprecation),
        "compatible": preview.compatible,
        "platform_supported": preview.platform_supported,
        "deprecated": preview.deprecated,
        "expired": preview.expired,
        "total_rules": len(preview.rules),
        "skipped": preview.skipped,
        "would_add": len(preview.fresh),
        "warnings": list(preview.warnings),
        "rules": [str(rule.get("name") or "") for rule in preview.fresh],
    }
    payload.update(extra)
    return payload


def _out_pack_preview(preview: Any, title: str = "规则包预览") -> None:
    _out(f"{title}：{preview.name} v{preview.version}")
    _out(f"  发布者：{preview.publisher or '未填写'}")
    _out(f"  校验：SHA-256 通过（{preview.checksum[:16]}…）")
    if preview.organization_enforced:
        _out("  组织策略：已配置受信公钥，强制验签")
    if preview.requirements:
        bits = []
        if preview.requirements.get("min_app_version"):
            bits.append(f"最低版本 {preview.requirements['min_app_version']}")
        if preview.requirements.get("max_app_version"):
            bits.append(f"最高版本 {preview.requirements['max_app_version']}")
        if preview.requirements.get("platforms"):
            bits.append("平台 " + "/".join(preview.requirements["platforms"]))
        _out("  兼容要求：" + "；".join(bits))
    if preview.deprecated:
        _out("  弃用状态：" + ("已过期" if preview.expired else "已弃用（未过期）"))
    _out(f"  签名：{preview.signature_detail}")
    _out(
        f"  规则：共 {len(preview.rules)} 条，将新增 {len(preview.fresh)} 条，跳过 {preview.skipped} 条"
    )
    for warning in preview.warnings:
        _out(f"  ! {warning}")
    for rule in preview.fresh[:20]:
        _out(f"  · {rule.get('name') or '导入的规则'}")
    if len(preview.fresh) > 20:
        _out(f"  …另有 {len(preview.fresh) - 20} 条")


def run_export_pack(config: Config, path: Optional[str], json_out: bool = False) -> int:
    """把自定义规则导出为未签名规则包（用户可再用签名工具追加签名）。"""
    from .rule_pack import RulePackError, build_pack, write_pack

    rules = [rule for rule in config.rules if not rule.get("builtin")]
    if not rules:
        _out("当前没有自定义规则可导出；先添加规则再导出规则包。")
        return 0
    target = Path(path).expanduser() if path else config.rules_path.with_name("rules-pack.json")
    try:
        pack = build_pack(
            rules,
            name="RamC 自定义规则包",
            version="1.0.0",
            description="由 RamC 导出的自定义规则包",
        )
    except RulePackError as exc:
        _out(f"生成规则包失败：{exc}")
        return 1
    saved, error = write_pack(pack, target)
    if saved is None:
        _out(f"写入规则包失败：{error}")
        return 1
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "export_pack",
                "path": str(saved),
                "rules": len(pack["rules"]),
                "checksum": pack["checksum"]["value"],
                "signed": False,
            }
        )
    else:
        _out(f"已导出 {len(pack['rules'])} 条规则包 → {saved}")
        _out("当前为未签名规则包：对方导入前会看到「未签名」提示并需手动确认，不会自动更新。")
    return 0


def run_preview_pack(config: Config, source: str, json_out: bool = False) -> int:
    """只读校验并预览规则包 / ramc:// 链接，不写配置。"""
    from .rule_pack import preview_from_source

    preview = preview_from_source(source, config.rules)
    if not preview.ok:
        if json_out:
            _emit_json(_pack_summary_payload(preview, "preview_pack"))
        else:
            _out(f"规则包不可用：{preview.error}")
        return 1
    if json_out:
        _emit_json(_pack_summary_payload(preview, "preview_pack", applied=False))
    else:
        _out_pack_preview(preview)
        _out("\n只读预览：尚未写入任何规则。")
    return 0


def run_import_pack(
    config: Config,
    source: str,
    *,
    apply: bool = False,
    trust_signer: bool = False,
    json_out: bool = False,
) -> int:
    """规则包导入：默认只预览；必须显式 --apply 才写入配置。"""
    from .rule_pack import preview_from_source, record_pack_audit, trust_key

    preview = preview_from_source(source, config.rules)
    if not preview.ok:
        audit_error = record_pack_audit(
            preview,
            action="import",
            applied=False,
            added=0,
            error=preview.error,
            actor="cli",
            source=source,
        )
        if json_out:
            _emit_json(
                _pack_summary_payload(
                    preview, "import_pack", applied=False, added=0, audit_error=audit_error
                )
            )
        else:
            _out(f"无法导入规则包：{preview.error}")
            if audit_error:
                _out(f"审计记录失败：{audit_error}")
        return 1
    if not apply:
        audit_error = record_pack_audit(
            preview,
            action="import_preview",
            applied=False,
            added=0,
            error="未加 --apply：仅预览",
            actor="cli",
            source=source,
        )
        if json_out:
            _emit_json(
                _pack_summary_payload(
                    preview, "import_pack", applied=False, added=0, audit_error=audit_error
                )
            )
        else:
            _out_pack_preview(preview)
            _out("\n未加 --apply：仅预览，不写入配置。")
            if audit_error:
                _out(f"审计记录失败：{audit_error}")
        return 0

    trusted_note = ""
    if trust_signer and preview.signature_status == "valid_untrusted":
        key_id, error = trust_key(
            preview.signer_public_key,
            label=preview.publisher or preview.name,
        )
        if error:
            trusted_note = f"信任公钥失败：{error}"
        else:
            trusted_note = f"已信任公钥 {key_id}"

    if not preview.fresh:
        audit_error = record_pack_audit(
            preview,
            action="import",
            applied=False,
            added=0,
            error="没有新规则",
            actor="cli",
            source=source,
        )
        if json_out:
            _emit_json(
                _pack_summary_payload(
                    preview,
                    "import_pack",
                    applied=False,
                    added=0,
                    trusted_note=trusted_note,
                    audit_error=audit_error,
                )
            )
        else:
            _out(f"没有新规则：{len(preview.rules)} 条规则都与现有条件重复或被跳过。")
            if trusted_note:
                _out(trusted_note)
            if audit_error:
                _out(f"审计记录失败：{audit_error}")
        return 0

    added = config.add_rules(preview.fresh)
    if added != len(preview.fresh):
        audit_error = record_pack_audit(
            preview,
            action="import",
            applied=False,
            added=added,
            error="写入配置失败，已回滚本次新增",
            actor="cli",
            source=source,
        )
        if json_out:
            _emit_json(
                _pack_summary_payload(
                    preview,
                    "import_pack",
                    applied=False,
                    added=added,
                    error="写入配置失败，已回滚本次新增",
                    audit_error=audit_error,
                )
            )
        else:
            _out("写入配置失败，已回滚本次新增，详见日志。")
            if audit_error:
                _out(f"审计记录失败：{audit_error}")
        return 1
    audit_error = record_pack_audit(
        preview,
        action="import",
        applied=True,
        added=added,
        actor="cli",
        source=source,
    )
    if json_out:
        _emit_json(
            _pack_summary_payload(
                preview,
                "import_pack",
                applied=True,
                added=added,
                trusted_note=trusted_note,
                audit_error=audit_error,
            )
        )
    else:
        _out(f"已导入 {added} 条规则，跳过 {preview.skipped} 条 → {config.path}")
        if trusted_note:
            _out(trusted_note)
        if audit_error:
            _out(f"审计记录失败：{audit_error}")
        _out("规则包不会自动热更新；后续更新仍需重新预览并确认。")
    return 0


def run_protocol_command(action: str, json_out: bool = False) -> int:
    """ramc:// 协议：注册 / 取消注册 / 查看状态。"""
    from . import url_protocol

    if action == "register":
        ok, message = url_protocol.register_protocol()
    elif action == "unregister":
        ok, message = url_protocol.unregister_protocol()
    else:
        status = url_protocol.protocol_status()
        if json_out:
            _emit_json(
                {"app": APP_NAME, "version": APP_VERSION, "command": "protocol_status", **status}
            )
        else:
            _out(
                f"ramc:// 协议：{'已注册' if status['registered'] else '未注册'}"
                f"{'' if status['supported'] else '（当前系统不支持）'}"
            )
            if status["registered"]:
                _out(f"处理命令：{status['command']}")
        return 0
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": action,
                "ok": ok,
                "message": message,
                **url_protocol.protocol_status(),
            }
        )
    else:
        _out(message)
    return 0 if ok else 1


def run_rule_pack_report(
    config: Config,
    path: Optional[str],
    packs: Sequence[str] = (),
    json_out: bool = False,
) -> int:
    """导出团队规则分发合规报告（规则包校验 + 组织信任 + 分发审计）。"""
    from .rule_pack import build_compliance_report, write_compliance_report

    report = build_compliance_report(
        [Path(item) for item in packs],
        config.rules,
        app_version=APP_VERSION,
    )
    target = Path(path).expanduser() if path else Path.home() / "RamC-规则分发合规报告.json"
    written, error = write_compliance_report(target, report)
    ok = written is not None and bool(report["ok"])
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "rule_pack_report",
        "ok": ok,
        "path": str(written or target),
        "error": error,
        **report,
    }
    if json_out:
        _emit_json(payload)
    elif written is not None:
        _out(f"已导出规则分发合规报告：{written}")
        _out(
            f"结论：{report['conclusion_label']}（{report['conclusion']}）"
            f" · 规则包 {len(report['packs'])} 个"
            f" · 审计记录 {report['audit']['count']} 条"
        )
        enforced = report["organization_trust"]["enforced"]
        _out(f"组织强制验签：{'已启用' if enforced else '未启用'}")
    else:
        _out(error or "导出规则分发合规报告失败")
    return 0 if ok else 1


def run_rule_pack_audit(json_out: bool = False) -> int:
    """查看最近规则包分发审计记录。"""
    from .rule_pack import audit_path, load_audit_log

    log, error = load_audit_log()
    entries = list(log.get("entries") or [])
    recent = entries[-20:]
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "rule_pack_audit",
        "ok": not bool(error),
        "path": str(audit_path()),
        "count": len(entries),
        "entries": recent,
        "error": error,
    }
    if json_out:
        _emit_json(payload)
    elif error:
        _out(error)
    elif not recent:
        _out("暂无规则包分发审计记录。")
    else:
        _out(f"最近 {len(recent)} 条规则包分发审计记录（共 {len(entries)} 条）：")
        for item in recent:
            action = item.get("action") or "-"
            verdict = (
                "成功" if item.get("applied") else ("拒绝" if item.get("ok") is False else "未导入")
            )
            name = item.get("name") or item.get("key_id") or item.get("label") or "-"
            version = item.get("version") or ""
            detail = item.get("error") or ""
            _out(
                f"  {item.get('timestamp') or '-'} · {action} · {verdict}"
                f" · {name}{(' v' + str(version)) if version else ''}"
                f"{(' · ' + str(detail)) if detail else ''}"
            )
    return 0 if not error else 1


def run_guard_status(config: Config, json_out: bool = False) -> int:
    """查看性能守护配置与当前有效状态（只读，不扫描、不清理）。"""
    from . import scene_policy
    from .memory_guard import GuardConfig

    try:
        raw = config.section("guard")
    except Exception:  # noqa: BLE001
        raw = {}
    cfg = GuardConfig.from_dict(raw if isinstance(raw, dict) else {})
    armed = None
    try:
        armed = scene_policy.armed_state(config)
    except Exception:  # noqa: BLE001
        armed = None
    scene_gaming = isinstance(armed, dict) and str(armed.get("kind", "")) == "gaming"
    effective = bool(
        cfg.enabled or (cfg.link_gaming_scene and cfg.target_rule_ids and scene_gaming)
    )
    rules_by_id = {}
    try:
        for rule in config.rules:
            rules_by_id[str(rule.get("id", ""))] = rule
    except Exception:  # noqa: BLE001
        rules_by_id = {}
    targets: List[Dict[str, Any]] = []
    for rid in cfg.target_rule_ids:
        rule = rules_by_id.get(rid) or {}
        targets.append(
            {
                "id": rid,
                "name": str(rule.get("name") or rid),
                "enabled": bool(rule.get("enabled", True)),
                "process_names": list(rule.get("process_names", []) or []),
            }
        )
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "guard_status",
        "enabled": effective,
        "enabled_in_config": bool(cfg.enabled),
        "effective_from_scene": bool(effective and not cfg.enabled),
        "mode": cfg.mode,
        "targets": targets,
        "per_app_cap_enabled": bool(cfg.per_app_cap_enabled),
        "per_app_cap_mb": int(cfg.per_app_cap_mb),
        "global_cap_enabled": bool(cfg.global_cap_enabled),
        "global_cap_mb": int(cfg.global_cap_mb),
        "link_gaming_scene": bool(cfg.link_gaming_scene),
        "pause_on_meeting": bool(cfg.pause_on_meeting),
    }
    if json_out:
        _emit_json(payload)
        return 0
    _out(f"{APP_NAME} 性能守护状态")
    _out(
        f"有效状态：{'启用' if effective else '未启用'}"
        + ("（来自游戏场景联动）" if payload["effective_from_scene"] else "")
    )
    _out(
        f"配置开关：{'开' if cfg.enabled else '关'} · 模式：{'全局压制' if cfg.mode == 'global' else '指定应用运行时'}"
    )
    if targets:
        _out("守护目标：")
        for item in targets:
            mark = "" if item["enabled"] else "（规则未启用）"
            procs = ", ".join(str(x) for x in item["process_names"]) or "-"
            _out(f"  - {item['name']} [{item['id']}] {procs} {mark}")
    else:
        _out("守护目标：（未配置）")
    _out(
        f"单应用上限：{'开 ' + str(cfg.per_app_cap_mb) + ' MB' if cfg.per_app_cap_enabled else '关'} · "
        f"全局压制上限：{'开 ' + str(cfg.global_cap_mb) + ' MB' if cfg.global_cap_enabled else '关'}"
    )
    _out(
        f"游戏场景联动：{'开' if cfg.link_gaming_scene else '关'} · 会议暂停：{'开' if cfg.pause_on_meeting else '关'}"
    )
    return 0


def run_policy_status(config: Config, json_out: bool = False) -> int:
    """查看企业策略是否生效、来源、版本、签名、生效项、忽略原因与有效值。"""
    from . import admin_view
    from . import policy as policy_module

    change = config.check_policy_change()
    pol = config.policy
    effective = {key: config.get(key) for key in pol.settings}
    report = policy_module.compliance_report(
        pol,
        effective=effective,
        app_version=APP_VERSION,
        pending_change=change if change.changed else None,
    )
    management = admin_view.build_admin_view(config, pending_change=change)
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "policy_status",
        **pol.public_dict(),
        "effective": effective,
        "compliance": {
            "conclusion": report["conclusion"],
            "conclusion_label": report["conclusion_label"],
            "ok": report["ok"],
            "checks": report["checks"],
        },
        "pending_change": report["pending_change"],
        "management": management,
    }
    if json_out:
        _emit_json(payload)
        return 0 if pol.ok else 1
    if pol.error or pol.trust_error:
        _out(f"✗ {pol.error or pol.trust_error}")
    elif not pol.active:
        _out(f"未配置企业策略：{pol.path}")
        _out("当前完全按本机 config.json 运行。")
    else:
        _out(
            f"企业策略已生效：{len(pol.settings)} 项（来源：{pol.source}；"
            f"版本：{pol.revision or '-'}）"
        )
    path_suffix = ""
    if not pol.exists:
        path_suffix = "（不可访问）" if pol.access_denied else "（不存在）"
    _out(f"策略文件：{pol.path}{path_suffix}")
    if pol.organization:
        _out(f"组织：{pol.organization}")
    if pol.updated_at:
        _out(f"更新时间：{pol.updated_at}")
    if pol.revision:
        _out(f"策略版本：{pol.revision}")
    if pol.signature_status != "none":
        _out(f"策略签名：{pol.signature_status}（{pol.signature_detail}）")
    if pol.trust_scope == "none":
        _out("信任表：未加载（未配置或未启用信任表）")
    else:
        _out(f"信任表：{pol.trust_path}（{policy_module.trust_scope_label(pol.trust_scope)}）")
    if pol.description:
        _out(f"说明：{pol.description}")
    for key in sorted(pol.settings):
        value = effective.get(key, pol.settings[key])
        _out(f"  · {key} = {value!r}（{pol.origin_label(key) or '策略'}）")
    for item in pol.ignored:
        _out(f"忽略项[{item.get('source', '')}] {item.get('key', '')}：{item.get('reason', '')}")
    if change.changed:
        _out(change.message)
    for warning in pol.warnings:
        _out(f"警告：{warning}")
    if pol.registry_error:
        _out(f"警告：{pol.registry_error}")
    return 0 if pol.ok else 1


def run_admin_view(config: Config, json_out: bool = False) -> int:
    """输出本机 / 团队配置管理摘要（只读、不上传，与设置页同源）。"""
    from . import admin_view

    snapshot = admin_view.build_admin_view(config)
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "admin_view",
        "ok": True,
        **snapshot,
    }
    if json_out:
        _emit_json(payload)
        return 0
    _out(f"{APP_NAME} {APP_VERSION} 管理视图（只读，不上传）")
    pol = snapshot["policy"]
    if pol["error"] or pol.get("trust_error"):
        _out(f"企业策略：校验失败（{pol['error'] or pol.get('trust_error')}）")
    elif not pol["active"]:
        _out("企业策略：未配置（按本机 config.json 运行）")
    else:
        _out(
            f"企业策略：已生效 {pol['managed_count']} 项"
            f"（来源：{pol['source']}；组织：{pol['organization'] or '-'}；"
            f"最后策略时间：{pol['last_policy_time'] or '-'}）"
        )
    for item in pol["managed_keys"]:
        _out(f"  · {item['key']} = {item['value']!r}（{item['origin_label']}）")
    sched = snapshot["schedule"]
    _out(f"计划任务：{sched['status_text']}")
    team = snapshot["team"]
    org = team["organization_rule_pack_trust"]
    trust_text = f"强制验签（{len(org['keys'])} 个受信公钥）" if org["enforced"] else "未强制验签"
    if org.get("error"):
        trust_text += f"；错误：{org['error']}"
    _out(f"团队规则包：{trust_text}；自定义规则 {team['custom_rule_count']} 条")
    audit = team["audit"]
    audit_line = f"分发审计：{audit['count']} 条"
    if audit.get("error"):
        audit_line += f"（{audit['error']}）"
    elif audit.get("last_event"):
        last = audit["last_event"]
        audit_line += f"；最近：{last.get('timestamp', '-')} {last.get('action', '-')}"
    _out(audit_line)
    _out("诊断入口（仅本机，不上传）：")
    _out("  RamC --diag-pack")
    _out("  RamC --policy-status --json")
    _out("  RamC --admin-view --json")
    return 0


def run_validate_policy(
    path: Optional[str], json_out: bool = False, trust_path: Optional[str] = None
) -> int:
    """校验企业策略文件（不读注册表、不创建 Config、不写任何文件）。"""
    from . import datadir, policy

    target = Path(path).expanduser() if path else datadir.runtime_policy_path()
    snapshot, ok = policy.validate_policy_file(
        target,
        use_registry=False,
        trust_path=Path(trust_path).expanduser() if trust_path else None,
    )
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "validate_policy",
        "ok": ok,
        "path": str(target),
        "exists": snapshot.exists,
        "file_ok": snapshot.file_ok,
        "source": snapshot.source,
        "organization": snapshot.organization,
        "updated_at": snapshot.updated_at,
        "revision": snapshot.revision,
        "signature_status": snapshot.signature_status,
        "signature_detail": snapshot.signature_detail,
        "signer_key_id": snapshot.signer_key_id,
        "signature_trusted": snapshot.signature_trusted,
        "trust_path": str(snapshot.trust_path),
        "trust_scope": snapshot.trust_scope,
        "trusted_key_ids": list(snapshot.trusted_key_ids),
        "trust_error": snapshot.trust_error,
        "access_denied": snapshot.access_denied,
        "settings_count": len(snapshot.settings),
        "settings": snapshot.settings,
        "ignored": list(snapshot.ignored),
        "warnings": list(snapshot.warnings),
        "error": snapshot.error,
    }
    if json_out:
        _emit_json(payload)
    elif ok:
        _out(f"策略文件校验通过：{target}")
        _out(
            f"组织：{snapshot.organization or '未填写'} · 生效项 {len(snapshot.settings)} 个"
            f" · 版本 {snapshot.revision}"
        )
        if snapshot.signature_status != "none":
            _out(f"签名：{snapshot.signature_detail or snapshot.signature_status}")
        if snapshot.trust_scope == "none":
            _out("信任表：未加载（未配置或未启用信任表）")
        else:
            _out(
                f"信任表：{snapshot.trust_path}（{policy.trust_scope_label(snapshot.trust_scope)}）"
            )
        for warning in snapshot.warnings:
            _out(f"警告：{warning}")
    else:
        _out(f"策略文件校验失败：{target}")
        _out(snapshot.error or snapshot.trust_error or "策略文件不存在")
        if snapshot.trust_scope == "none":
            _out("信任表：未加载（未配置或未启用信任表）")
        else:
            _out(
                f"信任表：{snapshot.trust_path}（{policy.trust_scope_label(snapshot.trust_scope)}）"
            )
    return 0 if ok else 1


def run_trust_policy_key(key_path: Optional[str], json_out: bool = False) -> int:
    """把管理员策略验签公钥加入机器级信任表（需管理员）。"""
    from . import policy
    from .safe_json import load_json_file

    source = Path(str(key_path or "")).expanduser()
    raw: Any = None
    load_error = ""
    if not str(key_path or "").strip():
        load_error = "--trust-policy-key 需要公钥 JSON 路径"
    elif not source.is_file():
        load_error = f"公钥文件不存在：{source}"
    else:
        raw, load_error = load_json_file(
            source,
            max_bytes=policy.MAX_TRUST_BYTES,
            max_depth=8,
            prefix="公钥文件读取失败：",
        )
    written: Optional[Path] = None
    key_id = ""
    error = load_error
    if not error:
        if not isinstance(raw, dict):
            error = "公钥文件顶层必须是 JSON 对象"
        else:
            written, key_id, error = policy.trust_policy_key(raw)
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "trust_policy_key",
        "ok": written is not None and not error,
        "source": str(source),
        "trust_path": str(written or policy.datadir.policy_trust_path()),
        "key_id": key_id,
        "error": error,
    }
    if json_out:
        _emit_json(payload)
    elif payload["ok"]:
        _out(f"已信任企业策略管理员公钥：{key_id}")
        _out(f"信任表：{written}")
    else:
        _out(f"添加策略公钥失败：{error}")
    return 0 if payload["ok"] else 1


def run_policy_report(config: Config, path: Optional[str], json_out: bool = False) -> int:
    """导出当前策略合规结论 JSON（并可在 stdout 输出同一报告）。"""
    from . import policy

    change = config.check_policy_change()
    report = policy.compliance_report(
        config.policy,
        effective={key: config.get(key) for key in config.policy.settings},
        app_version=APP_VERSION,
        pending_change=change if change.changed else None,
    )
    target = Path(path).expanduser() if path else Path.home() / "RamC-策略合规报告.json"
    written, error = policy.write_compliance_report(target, report)
    ok = written is not None and bool(report["ok"])
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "policy_report",
        "ok": ok,
        "path": str(written or target),
        "error": error,
        **report,
    }
    if json_out:
        _emit_json(payload)
    elif written is not None:
        _out(f"已导出策略合规报告：{written}")
        _out(
            f"结论：{report['conclusion_label']}（{report['conclusion']}）"
            f" · 生效项 {len(config.policy.settings)} 个"
            f" · 策略版本 {config.policy.revision or '-'}"
        )
        _out(
            f"信任表：{config.policy.trust_path}"
            f"（{policy.trust_scope_label(config.policy.trust_scope)}）"
        )
        if change.changed:
            _out(change.message)
    else:
        _out(error or "导出策略合规报告失败")
    return 0 if ok else 1


def run_export_policy_template(path: Optional[str], json_out: bool = False) -> int:
    """导出空白企业策略模板（管理员复制后填写并部署到 ProgramData）。"""
    from . import policy

    target = Path(path).expanduser() if path else Path.home() / "RamC-企业策略模板.json"
    written, error = policy.write_template(target)
    payload: Dict[str, Any] = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "command": "export_policy_template",
        "ok": written is not None,
        "path": str(written or target),
        "error": error,
    }
    if json_out:
        _emit_json(payload)
    elif written is not None:
        _out(f"已导出企业策略模板：{written}")
    else:
        _out(error)
    return 0 if written is not None else 1


def run_paths(json_out: bool = False) -> int:
    """打印实际生效的数据路径；便携部署排障时先看这一屏。"""
    from . import datadir

    rows = datadir.describe()
    if json_out:
        payload: Dict[str, Any] = {
            "app": APP_NAME,
            "version": APP_VERSION,
            "command": "paths",
            "portable": datadir.is_portable(),
            "data_dir": str(datadir.override() or ""),
            "paths": {label: path for label, path in rows if label != "数据目录"},
        }
        _emit_json(payload)
        return 0
    _out(f"RamC {APP_VERSION}" + ("（便携数据目录）" if datadir.is_portable() else ""))
    width = max(_width(label) for label, _path in rows)
    for label, path in rows:
        _out(f"{_pad(label, width)}  {path}")
    return 0


# ----------------------------------------------------------------------
# 忽略名单导出 / 导入
# ----------------------------------------------------------------------
def _default_ignore_template_path(config: Config) -> Path:
    return config.path.with_name("ignore-template.json")


def _current_ignore_entries(config: Config) -> List[str]:
    from .ignore_rules import normalize_entries

    return normalize_entries(config.get("monitor.unmatched_ignore", []))


def run_export_ignore(config: Config, path: Optional[str], json_out: bool = False) -> int:
    """导出未识别进程忽略名单；空名单不写空文件。"""
    from .ignore_template_io import export_entries

    entries = _current_ignore_entries(config)
    if not entries:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "export_ignore",
                    "exported": 0,
                    "path": "",
                    "error": "",
                }
            )
        else:
            _out("当前没有忽略任何进程，无需导出。")
        return 0
    target = Path(path).expanduser() if path else _default_ignore_template_path(config)
    saved, error = export_entries(entries, target, title="RamC 忽略名单")
    if saved is None:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "export_ignore",
                    "exported": 0,
                    "path": "",
                    "error": error,
                }
            )
        else:
            _out(f"导出失败：{error}")
        return 1
    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "export_ignore",
                "exported": len(entries),
                "path": str(saved),
                "error": "",
            }
        )
    else:
        _out(f"已导出 {len(entries)} 条忽略规则 → {saved}")
        _out("路径级条目只对导出这台机器有效；跨机器分享建议只留进程名或命令行。")
    return 0


def run_import_ignore(
    config: Config,
    path: str,
    dry_run: bool = False,
    json_out: bool = False,
    skip_stale: bool = False,
) -> int:
    """导入忽略名单并按「范围 + 值」合并；--dry-run 只预览不写盘。"""
    from .ignore_template_io import (
        audit_entries,
        describe_entries,
        drop_stale_entries,
        load_entries,
        merge_entries,
    )

    imported, error = load_entries(Path(path))
    if error:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_ignore",
                    "applied": False,
                    "added": 0,
                    "skipped": 0,
                    "overflow": 0,
                    "total": len(_current_ignore_entries(config)),
                    "stale": [],
                    "stale_skipped": False,
                    "error": error,
                }
            )
        else:
            _out(f"无法导入：{error}")
        return 1

    audit = audit_entries(imported)
    from .ignore_rules import split_entry

    stale_names = [split_entry(entry)[1] for entry in audit.missing]
    stale_skipped = False
    if skip_stale and audit.stale_count:
        imported = drop_stale_entries(imported, audit)
        stale_skipped = True
        if not imported and not json_out:
            _out(
                f"没有可导入的条目：{audit.total} 条全部是本机找不到的路径"
                f"（共 {audit.stale_count} 条），已全部跳过。"
            )
            return 0

    existing = _current_ignore_entries(config)
    merged, added, skipped, overflow = merge_entries(existing, imported)
    fresh = [entry for entry in merged if entry not in set(existing)]
    labels = describe_entries(fresh)

    if audit.stale_count and not json_out:
        if stale_skipped:
            _out(f"已按 --skip-stale 跳过 {audit.stale_count} 条本机找不到的路径条目。")
        else:
            _out(
                f"注意：{audit.stale_count} 条路径级条目在本机找不到文件，"
                "导入后不会生效（跨机器分享时常见，可加 --skip-stale 跳过）："
            )
            for name in stale_names[:5]:
                _out(f"  ! {name}")
            if len(stale_names) > 5:
                _out(f"  …另有 {len(stale_names) - 5} 条")

    if dry_run:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_ignore",
                    "applied": False,
                    "added": 0,
                    "would_add": len(fresh),
                    "skipped": skipped,
                    "overflow": overflow,
                    "total": len(existing),
                    "entries": fresh,
                    "stale": stale_names,
                    "stale_skipped": stale_skipped,
                    "error": "",
                }
            )
        elif not fresh:
            _out(f"没有新增条目：{len(imported)} 条都与现有名单重复，或已超出 100 条上限。")
        else:
            _out(f"[dry-run] 将新增 {len(fresh)} 条、跳过 {skipped} 条、超上限丢弃 {overflow} 条：")
            for label in labels[:20]:
                _out(f"  · {label}")
            if len(labels) > 20:
                _out(f"  …另有 {len(labels) - 20} 条")
            _out("\n去掉 --dry-run 才会写入配置。")
        return 0

    if not fresh:
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_ignore",
                    "applied": False,
                    "added": 0,
                    "skipped": skipped,
                    "overflow": overflow,
                    "total": len(existing),
                    "entries": [],
                    "stale": stale_names,
                    "stale_skipped": stale_skipped,
                    "error": "",
                }
            )
        else:
            _out(f"没有新增条目：{len(imported)} 条都与现有名单重复，或已超出 100 条上限。")
        return 0

    if not config.set("monitor.unmatched_ignore", merged):
        if json_out:
            _emit_json(
                {
                    "app": APP_NAME,
                    "version": APP_VERSION,
                    "command": "import_ignore",
                    "applied": False,
                    "added": 0,
                    "skipped": skipped,
                    "overflow": overflow,
                    "total": len(existing),
                    "stale": stale_names,
                    "stale_skipped": stale_skipped,
                    "error": "写入配置失败",
                }
            )
        else:
            _out("写入配置失败，详见日志。")
        return 1

    if json_out:
        _emit_json(
            {
                "app": APP_NAME,
                "version": APP_VERSION,
                "command": "import_ignore",
                "applied": True,
                "added": added,
                "skipped": skipped,
                "overflow": overflow,
                "total": len(merged),
                "entries": fresh,
                "stale": stale_names,
                "stale_skipped": stale_skipped,
                "error": "",
            }
        )
    else:
        _out(f"已导入 {added} 条忽略规则，跳过 {skipped} 条 → {config.path}")
        _out("下一轮扫描生效；重复导入不会产生重复条目。")
    return 0


# ----------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------
def handle(argv: Sequence[str], config: Optional[Config] = None) -> Optional[int]:
    """处理命令行；返回 None 表示「不是 CLI 调用，继续启动界面」。

    执行阶段（例如 --layer / --pid / --sample-ms 非法）抛出的 ValueError 也
    统一转成可读参数错误和退出码 2，不能把 traceback 甩给用户。
    """
    try:
        return _handle(argv, config)
    except ValueError as exc:
        _out(f"参数错误：{exc}")
        return 2


_POLICY_READONLY_COMMANDS = frozenset(
    {"validate_policy", "export_policy_template", "policy_status", "policy_report", "admin_view"}
)


def _handle(argv: Sequence[str], config: Optional[Config] = None) -> Optional[int]:
    try:
        parsed = parse_args(argv)
    except ValueError as exc:
        _out(f"参数错误：{exc}\n")
        _out(USAGE)
        return 2

    # 数据目录必须在 Config / 日志初始化之前生效；图形界面模式也一样，
    # 所以即使 command 为空也先应用，再决定是否返回 None。
    data_dir = parsed["values"].get("data_dir")
    if data_dir:
        from . import datadir

        if datadir.set_override(data_dir) is None:
            _out("参数错误：--data-dir 不能为空")
            return 2

    command = parsed["command"]
    requested_lang = parsed["values"].get("lang")
    if requested_lang:
        i18n.set_language(str(requested_lang))
    elif config is not None:
        with contextlib.suppress(Exception):
            i18n.set_language(str(config.get("ui.language", "system")))
    policy_file = parsed["values"].get("policy_file")
    if policy_file:
        from . import datadir

        # 企业策略是机器级只读层：--policy-file 只允许用于只读校验 / 导出 /
        # 状态查看，GUI 启动与任何执行类命令都必须忽略，否则普通用户可以用
        # 一个缺失文件让 ProgramData 策略整份失效。
        if command in _POLICY_READONLY_COMMANDS:
            if datadir.set_policy_override(policy_file) is None:
                _out("参数错误：--policy-file 不能为空")
                return 2
        else:
            datadir.clear_policy_override()

    if not command:
        return None
    if command == "help":
        _out(f"{APP_NAME} {APP_VERSION}\n")
        _out(USAGE)
        return 0
    if command == "version":
        _out(f"{APP_NAME} {APP_VERSION}")
        return 0
    if command == "paths":
        return run_paths(json_out="json" in parsed["flags"])
    if command == "mcp":
        # MCP 协议独占 stdout：跳过 setup_cli_logging，避免任何额外输出混入 JSON-RPC。
        from .. import mcp_server

        return mcp_server.serve(config or Config())
    # CLI 命令在读取策略/配置前先初始化受控日志，避免 logging.lastResort
    # 把带控制字符的策略错误原样写到 stderr。
    from ..log import setup_cli_logging

    setup_cli_logging()
    if command == "validate_policy":
        return run_validate_policy(parsed["values"].get("path"), json_out="json" in parsed["flags"])
    if command == "export_policy_template":
        return run_export_policy_template(
            parsed["values"].get("path"), json_out="json" in parsed["flags"]
        )
    if command == "trust_policy_key":
        return run_trust_policy_key(parsed["values"].get("key"), json_out="json" in parsed["flags"])
    if command in (
        "check_update",
        "verify_update",
        "stage_update",
        "apply_update",
        "rollback_update",
        "trust_update_key",
    ):
        from . import cli_update

        json_flag = "json" in parsed["flags"]
        values = parsed["values"]
        if command == "check_update":
            cfg = config or Config()
            feed = (
                str(values.get("feed") or values.get("update_feed") or "").strip()
                or str(cfg.get("update.feed_dir", "") or "").strip()
            )
            channel = str(
                values.get("channel") or values.get("update_channel") or ""
            ).strip() or str(cfg.get("update.channel", "stable") or "stable")
            return cli_update.run_check_update(feed, channel, json_out=json_flag)
        if command == "verify_update":
            return cli_update.run_verify_update(
                str(values.get("manifest") or ""),
                str(values.get("asset") or ""),
                json_out=json_flag,
            )
        if command == "stage_update":
            return cli_update.run_stage_update(
                str(values.get("manifest") or ""),
                str(values.get("asset") or ""),
                str(values.get("target_exe") or ""),
                json_out=json_flag,
            )
        if command == "apply_update":
            return cli_update.run_apply_update(
                str(values.get("manifest") or ""),
                str(values.get("asset") or ""),
                str(values.get("target_exe") or ""),
                json_out=json_flag,
                restart="restart" in parsed["flags"],
            )
        if command == "rollback_update":
            return cli_update.run_rollback_update(
                str(values.get("backup") or ""),
                str(values.get("target_exe") or ""),
                json_out=json_flag,
            )
        return cli_update.run_trust_update_key(str(values.get("key") or ""), json_out=json_flag)

    config = config or Config()
    if not requested_lang:
        with contextlib.suppress(Exception):
            i18n.set_language(str(config.get("ui.language", "system")))
    if command == "guard_status":
        return run_guard_status(config, json_out="json" in parsed["flags"])
    if command == "policy_status":
        return run_policy_status(config, json_out="json" in parsed["flags"])
    if command == "admin_view":
        return run_admin_view(config, json_out="json" in parsed["flags"])
    if command == "policy_report":
        return run_policy_report(
            config,
            parsed["values"].get("path"),
            json_out="json" in parsed["flags"],
        )
    if command == "scan":
        payload = scan_payload(config)
        if "json" in parsed["flags"]:
            _emit_json(payload)
        else:
            _out(render_scan_table(payload))
        return 0
    if command == "trim":
        return run_trim(
            config,
            parsed["values"],
            apply="apply" in parsed["flags"],
            include_kept="include_kept" in parsed["flags"],
            json_out="json" in parsed["flags"],
        )
    if command == "scheduled_clean":
        return run_scheduled_clean(config, json_out="json" in parsed["flags"])
    if command == "export_rules":
        return run_export_rules(config, parsed["values"].get("path"))
    if command == "export_template":
        return run_export_template(config, parsed["values"].get("path"))
    if command == "import_template":
        return run_import_template(
            config,
            str(parsed["values"].get("path") or ""),
            dry_run="dry_run" in parsed["flags"],
            json_out="json" in parsed["flags"],
        )
    if command == "export_pack":
        return run_export_pack(
            config,
            parsed["values"].get("path"),
            json_out="json" in parsed["flags"],
        )
    if command == "preview_pack":
        return run_preview_pack(
            config,
            str(parsed["values"].get("source") or ""),
            json_out="json" in parsed["flags"],
        )
    if command == "import_pack":
        return run_import_pack(
            config,
            str(parsed["values"].get("source") or ""),
            apply="apply" in parsed["flags"],
            trust_signer="trust_signer" in parsed["flags"],
            json_out="json" in parsed["flags"],
        )
    if command == "rule_pack_report":
        packs = parsed["values"].get("packs") or []
        return run_rule_pack_report(
            config,
            parsed["values"].get("path"),
            [str(item) for item in packs] if isinstance(packs, list) else [],
            json_out="json" in parsed["flags"],
        )
    if command == "rule_pack_audit":
        return run_rule_pack_audit(json_out="json" in parsed["flags"])
    if command in ("register_protocol", "unregister_protocol", "protocol_status"):
        return run_protocol_command(
            command.split("_", 1)[0] if command != "protocol_status" else "status",
            json_out="json" in parsed["flags"],
        )
    if command == "export_ignore":
        return run_export_ignore(
            config,
            parsed["values"].get("path"),
            json_out="json" in parsed["flags"],
        )
    if command == "import_ignore":
        return run_import_ignore(
            config,
            str(parsed["values"].get("path") or ""),
            dry_run="dry_run" in parsed["flags"],
            json_out="json" in parsed["flags"],
            skip_stale="skip_stale" in parsed["flags"],
        )
    if command == "export_scan":
        return run_export_scan(
            config,
            parsed["values"].get("path"),
            json_out="json" in parsed["flags"],
        )
    if command == "diag_pack":
        return run_diag_pack(
            config,
            parsed["values"].get("path"),
            json_out="json" in parsed["flags"],
        )
    if command == "snapshot":
        return run_snapshot(
            config,
            parsed["values"].get("path"),
            note=str(parsed["values"].get("note") or ""),
            json_out="json" in parsed["flags"],
        )
    if command == "compare_scan":
        min_delta = 0.0
        raw = parsed["values"].get("min_delta")
        if raw:
            try:
                min_delta = max(0.0, float(raw))
            except ValueError:
                _out(f"参数错误：--min-delta 需要数字，收到 {raw}")
                return 2
        return run_compare_scan(
            str(parsed["values"].get("before") or ""),
            str(parsed["values"].get("after") or ""),
            min_delta=min_delta,
            json_out="json" in parsed["flags"],
        )
    if command == "export_history":
        return run_export_history(config, parsed["values"].get("path"))
    if command == "cleanup_skips":
        from .cli_skips import run_list

        return run_list(config, json_out="json" in parsed["flags"])
    if command in ("skip_agent", "unskip_agent"):
        from .cli_skips import run_set_skip

        raw_days = parsed["values"].get("skip_days")
        if command == "unskip_agent" and raw_days is not None:
            _out("参数错误：--skip-days 只能配合 --skip-agent 使用")
            return 2
        return run_set_skip(
            config,
            str(parsed["values"].get("rule_id") or ""),
            skipped=command == "skip_agent",
            days=raw_days,
            json_out="json" in parsed["flags"],
        )
    if command == "expire_cleanup_skips":
        from .cli_skips import run_expire

        return run_expire(config, json_out="json" in parsed["flags"])
    if command == "cleanup_advice":
        from .cli_skips import run_advice

        return run_advice(config, json_out="json" in parsed["flags"])
    if command == "clear_cleanup_skips":
        from .cli_skips import run_clear

        return run_clear(config, json_out="json" in parsed["flags"])
    _out(f"未知命令：{command}")
    return 2
