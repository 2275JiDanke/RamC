"""mcp_server.py - RamC 本地 stdio MCP Server（beta0.0.15 AP-180）。

仅通过标准输入/输出按行交换 JSON-RPC 2.0 消息（stdout 只写 JSON-RPC），
不监听任何端口、不联网。入口默认关闭：只有设置页「Agent 集成（MCP）」
开启后 ``RamC --mcp`` / ``python -m app.mcp_server`` 才提供服务；开启后
默认只读，写工具需再打开控制权限开关。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

from .core import mcp_service
from .core.config import Config
from .core.constants import APP_NAME, APP_VERSION

SERVER_NAME = APP_NAME
SERVER_VERSION = APP_VERSION
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26")
MAX_LINE_BYTES = 1024 * 1024
MAX_MESSAGE_BYTES = 512 * 1024

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_INTERNAL_ERROR = -32603

_EMPTY_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}


def _tool(
    name: str,
    description: str,
    input_schema: Dict[str, Any],
    *,
    read_only: bool,
) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": input_schema,
        "annotations": dict(
            mcp_service._READ_ONLY_ANNOTATIONS if read_only else mcp_service._CONTROL_ANNOTATIONS
        ),
    }


def tool_definitions() -> List[Dict[str, Any]]:
    """MCP tools/list 返回的 7 个工具定义（5 只读 + 2 受控写工具）。"""
    return [
        _tool(
            "ramc_get_status",
            "Read-only snapshot of system memory, RamC's own footprint, guard state and MCP permissions. Does not scan processes or change anything.",
            _EMPTY_SCHEMA,
            read_only=True,
        ),
        _tool(
            "ramc_list_managed_apps",
            "Read-only list of managed applications (rules) with current running state and memory usage. Optional filters: running_only, category.",
            {
                "type": "object",
                "properties": {
                    "running_only": {"type": "boolean", "default": False},
                    "category": {"type": "string", "maxLength": 48, "default": ""},
                },
                "additionalProperties": False,
            },
            read_only=True,
        ),
        _tool(
            "ramc_explain_process",
            "Read-only explanation for a process PID or name: whether a managed-app rule matches, whether it is cleanable, protected or in the skip list. Returns no command line or file paths.",
            {
                "type": "object",
                "properties": {
                    "pid": {"type": "integer", "minimum": 1, "maximum": 4194304},
                    "name": {"type": "string", "maxLength": 128},
                },
                "additionalProperties": False,
            },
            read_only=True,
        ),
        _tool(
            "ramc_preview_cleanup",
            "Read-only preview of what the safe L1 background working-set cleanup would select now, including estimated reclaimable MB and skip reasons. Never executes cleanup.",
            _EMPTY_SCHEMA,
            read_only=True,
        ),
        _tool(
            "ramc_get_guard_status",
            "Read-only view of RamC performance guard configuration and effective state: mode, target apps, caps and pause protections.",
            _EMPTY_SCHEMA,
            read_only=True,
        ),
        _tool(
            "ramc_trim_background",
            "Controlled write tool: perform safe L1 working-set trim for non-foreground, non-protected background managed processes. Requires control permission. Honors skip list, guard targets, scene avoidance and battery policy; writes local audit log.",
            _EMPTY_SCHEMA,
            read_only=False,
        ),
        _tool(
            "ramc_set_focus_target",
            "Controlled write tool: add an existing managed-app rule or running process name as a performance guard focus target. Requires control permission; does not accept arbitrary paths or commands; writes local audit log.",
            {
                "type": "object",
                "properties": {
                    "rule_id": {"type": "string", "maxLength": 64},
                    "process_name": {"type": "string", "maxLength": 128},
                },
                "additionalProperties": False,
            },
            read_only=False,
        ),
    ]


_RESOURCE_DEFS: Tuple[Tuple[str, str, str], ...] = (
    (
        "ramc://status",
        "RamC status snapshot",
        "System memory, RamC footprint and integration state.",
    ),
    ("ramc://guard", "RamC guard status", "Performance guard effective state and targets."),
    ("ramc://managed-apps", "RamC managed apps", "Managed applications and their memory usage."),
)


def mcp_command_line() -> Tuple[str, List[str]]:
    """当前程序作为 MCP Server 的命令与参数（用于生成客户端配置片段）。"""
    if getattr(sys, "frozen", False):
        return sys.executable, ["--mcp"]
    return sys.executable, ["-m", "app.mcp_server"]


def client_config(target: str = "claude") -> Dict[str, Any]:
    """生成 Claude Desktop / Cursor / VS Code 的 stdio MCP 客户端配置。"""
    command, args = mcp_command_line()
    entry: Dict[str, Any] = {"command": command, "args": args}
    key = str(target or "claude").strip().lower()
    if key == "vscode":
        vscode_entry = {"type": "stdio", **entry}
        return {"servers": {"ramc": vscode_entry}}
    if key in ("claude", "cursor"):
        return {"mcpServers": {"ramc": entry}}
    raise ValueError(f"unsupported MCP client target: {target!r}")


def client_config_json(target: str = "claude") -> str:
    return json.dumps(client_config(target), ensure_ascii=False, indent=2)


class McpServer:
    """单进程、同步、逐行 JSON-RPC 2.0 MCP Server。"""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._tools = {item["name"]: item for item in tool_definitions()}

    # ------------------------------------------------------------------
    # JSON-RPC helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _error(
        request_id: Any,
        code: int,
        message: str,
        *,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        err: Dict[str, Any] = {"code": int(code), "message": str(message)}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": request_id, "error": err}

    @staticmethod
    def _result(request_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def handle_line(self, line: str) -> Optional[str]:
        """处理一行输入；通知或空行返回 None，否则返回一行 JSON 响应。"""
        text = str(line or "").strip()
        if not text:
            return None
        if len(text.encode("utf-8", errors="replace")) > MAX_MESSAGE_BYTES:
            payload = self._error(
                None,
                _INVALID_REQUEST,
                "Message too large",
                data={"code": "message_too_large"},
            )
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        try:
            message = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            payload = self._error(
                None,
                _PARSE_ERROR,
                "Parse error",
                data={"code": "parse_error"},
            )
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        response = self.handle_message(message)
        if response is None:
            return None
        return json.dumps(response, ensure_ascii=False, separators=(",", ":"))

    def handle_message(self, message: Any) -> Optional[Dict[str, Any]]:
        if isinstance(message, list):
            return self._error(
                None,
                _INVALID_REQUEST,
                "Batch requests are not supported",
                data={"code": "batch_not_supported"},
            )
        if not isinstance(message, dict):
            return self._error(
                None,
                _INVALID_REQUEST,
                "Invalid Request",
                data={"code": "invalid_request"},
            )
        has_id = "id" in message
        request_id = message.get("id")
        method = message.get("method")
        if not isinstance(method, str) or not method:
            if not has_id:
                return None
            return self._error(
                request_id,
                _INVALID_REQUEST,
                "Invalid Request",
                data={"code": "invalid_request"},
            )
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            if not has_id:
                return None
            return self._error(
                request_id,
                _INVALID_PARAMS,
                "params must be an object",
                data={"code": "invalid_params"},
            )
        # 通知（无 id）不回复；MCP 客户端初始化完成通知等均走这里。
        if not has_id:
            return None
        try:
            if method == "initialize":
                return self._result(request_id, self._initialize(params))
            if method == "ping":
                return self._result(request_id, {})
            if method == "tools/list":
                return self._result(request_id, {"tools": tool_definitions()})
            if method == "tools/call":
                return self._tools_call(request_id, params)
            if method == "resources/list":
                return self._result(request_id, self._resources_list())
            if method == "resources/read":
                return self._resources_read(request_id, params)
            return self._error(
                request_id,
                _METHOD_NOT_FOUND,
                "Method not found",
                data={"code": "method_not_found", "method": method[:64]},
            )
        except Exception:  # noqa: BLE001 - 协议层不把内部异常抛给客户端
            return self._error(
                request_id,
                _INTERNAL_ERROR,
                "Internal error",
                data={"code": "internal_error"},
            )

    def _initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
        flags = mcp_service._integration_flags(self.config)
        mode = "read_write" if flags["allow_control"] else "read_only"
        return {
            "protocolVersion": version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False},
            },
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": (
                "RamC local stdio MCP server. "
                f"Integration mode: {mode}. "
                "Read-only tools never modify the system. Control tools require explicit "
                "second permission; all calls are audited locally. No network, no port listening."
            ),
        }

    def _tools_call(self, request_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or name not in self._tools:
            return self._error(
                request_id,
                _INVALID_PARAMS,
                "Unknown tool",
                data={"code": "unknown_tool", "tool": str(name)[:64]},
            )
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return self._error(
                request_id,
                _INVALID_PARAMS,
                "arguments must be an object",
                data={"code": "invalid_arguments"},
            )
        schema = self._tools[name]["inputSchema"]
        allowed_keys = set(schema.get("properties", {}).keys())
        if not allowed_keys:
            if arguments:
                return self._error(
                    request_id,
                    _INVALID_PARAMS,
                    "This tool takes no arguments",
                    data={
                        "code": "invalid_arguments",
                        "argument": sorted(arguments.keys())[0][:48],
                    },
                )
        else:
            extra = sorted(set(arguments.keys()) - allowed_keys)
            if extra:
                return self._error(
                    request_id,
                    _INVALID_PARAMS,
                    f"Unexpected argument: {extra[0]}",
                    data={"code": "invalid_arguments", "argument": extra[0][:48]},
                )
        try:
            payload = self._dispatch_tool(name, arguments)
        except Exception:  # noqa: BLE001
            payload = {
                "ok": False,
                "code": "internal_error",
                "message": "Tool execution failed.",
            }
        is_error = not bool(payload.get("ok", True))
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return self._result(
            request_id,
            {
                "content": [{"type": "text", "text": text}],
                "structuredContent": payload,
                "isError": is_error,
            },
        )

    def _dispatch_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if not mcp_service._integration_flags(self.config)["enabled"]:
            return {
                "ok": False,
                "code": "mcp_disabled",
                "message": "RamC MCP integration is disabled in settings.",
            }
        if name == "ramc_get_status":
            return mcp_service.get_status(self.config)
        if name == "ramc_list_managed_apps":
            return mcp_service.list_managed_apps(
                self.config,
                running_only=args.get("running_only", False),
                category=args.get("category", ""),
            )
        if name == "ramc_explain_process":
            return mcp_service.explain_process(
                self.config,
                pid=args.get("pid"),
                name=args.get("name", ""),
            )
        if name == "ramc_preview_cleanup":
            return mcp_service.preview_cleanup(self.config)
        if name == "ramc_get_guard_status":
            return mcp_service.get_guard_status(self.config)
        if name == "ramc_trim_background":
            return mcp_service.trim_background(self.config)
        if name == "ramc_set_focus_target":
            return mcp_service.set_focus_target(
                self.config,
                rule_id=args.get("rule_id", ""),
                process_name=args.get("process_name", ""),
            )
        return {
            "ok": False,
            "code": "unknown_tool",
            "message": "Unknown tool.",
        }

    def _resources_list(self) -> Dict[str, Any]:
        return {
            "resources": [
                {
                    "uri": uri,
                    "name": name,
                    "description": description,
                    "mimeType": "application/json",
                }
                for uri, name, description in _RESOURCE_DEFS
            ]
        }

    def _resources_read(self, request_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        if not mcp_service._integration_flags(self.config)["enabled"]:
            return self._error(
                request_id,
                _INVALID_PARAMS,
                "MCP integration is disabled",
                data={"code": "mcp_disabled"},
            )
        uri = params.get("uri")
        if uri == "ramc://status":
            payload = mcp_service.get_status(self.config)
        elif uri == "ramc://guard":
            payload = mcp_service.get_guard_status(self.config)
        elif uri == "ramc://managed-apps":
            payload = mcp_service.list_managed_apps(self.config)
        else:
            return self._error(
                request_id,
                _INVALID_PARAMS,
                "Unknown resource",
                data={"code": "unknown_resource"},
            )
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return self._result(
            request_id,
            {
                "contents": [
                    {
                        "uri": str(uri),
                        "mimeType": "application/json",
                        "text": text,
                    }
                ]
            },
        )


def serve(
    config: Config,
    *,
    stdin: Optional[Any] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
) -> int:
    """启动 stdio MCP Server；总开关关闭时写 stderr 并返回 2。

    逐行读取并立即刷新响应，适配长期驻留的 MCP 客户端；stdout 只写 JSON-RPC。
    """
    flags = mcp_service._integration_flags(config)
    if not flags["enabled"]:
        err = stderr if stderr is not None else sys.stderr
        if err is not None:
            err.write(
                "RamC MCP integration is disabled. Enable it in Settings > About & Trust > "
                "Agent integration (MCP) first.\n"
            )
            with contextlib.suppress(Exception):
                err.flush()
        return 2
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    in_buffer: Any = getattr(in_stream, "buffer", in_stream)
    out_buffer: Any = getattr(out_stream, "buffer", out_stream)
    server = McpServer(config)
    while True:
        try:
            raw = in_buffer.readline(MAX_LINE_BYTES + 2)
        except Exception:  # noqa: BLE001 - 输入关闭/解码异常时结束
            break
        if not raw:
            break
        was_text = isinstance(raw, str)
        raw_bytes = raw.encode("utf-8", errors="replace") if was_text else raw
        too_large = len(raw_bytes) > MAX_LINE_BYTES
        if too_large:
            # 超长行剩余片段丢弃到换行，避免把残片当成下一条请求。
            while len(raw_bytes) > 0 and not raw_bytes.endswith(b"\n"):
                try:
                    more = in_buffer.readline(MAX_LINE_BYTES + 2)
                except Exception:  # noqa: BLE001
                    more = b""
                if not more:
                    break
                raw_bytes = (
                    more.encode("utf-8", errors="replace") if isinstance(more, str) else more
                )
        if too_large:
            payload = server._error(
                None,
                _INVALID_REQUEST,
                "Line too large",
                data={"code": "message_too_large"},
            )
            response: Optional[str] = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        else:
            response = server.handle_line(raw_bytes.decode("utf-8", errors="replace"))
        if response is None:
            continue
        encoded = (response + "\n").encode("utf-8")
        try:
            if isinstance(out_buffer, io.TextIOBase) or not hasattr(out_buffer, "write"):
                out_stream.write(response + "\n")
                out_stream.flush()
            else:
                out_buffer.write(encoded)
                out_buffer.flush()
        except Exception:  # noqa: BLE001 - 输出管道已关闭
            return 0
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    """``python -m app.mcp_server`` 入口：支持 ``--data-dir`` 便于测试/多实例。"""
    args = list(sys.argv[1:] if argv is None else argv)
    data_dir = ""
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--data-dir" and index + 1 < len(args):
            data_dir = args[index + 1]
            index += 2
            continue
        if item.startswith("--data-dir="):
            data_dir = item.split("=", 1)[1]
        index += 1
    if data_dir:
        from .core import datadir

        if datadir.set_override(data_dir) is None:
            sys.stderr.write("Invalid --data-dir value\n")
            return 2
    config = Config()
    return serve(config)


if __name__ == "__main__":  # pragma: no cover - 由 python -m 执行
    raise SystemExit(main())
