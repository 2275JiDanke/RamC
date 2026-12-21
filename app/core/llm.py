"""llm.py - 本地 LLM 模型管理（v0.54.0，批次 AP35）。

回答的问题是：Ollama / LM Studio / ComfyUI 把模型加载进内存或显存后，
即使一段时间不用也不会主动退出；用户想释放时只能回到各自界面逐个卸载。
这里只做三件事：
  - 只读探测：Ollama `GET /api/ps`、LM Studio `GET /api/v1/models`（旧版回退
    `/api/v0/models`）、ComfyUI `GET /system_stats`；
  - 显式卸载：Ollama `POST /api/generate`（`keep_alive: 0`）、
    LM Studio `POST /api/v1/models/unload`（`instance_id`）、
    ComfyUI `POST /free`（`unload_models` + `free_memory`）；
  - 可选 NVIDIA 显存：只调用本机 `nvidia-smi`，没有就返回 None。

安全边界（硬约束）：
  - 主机名写死 `127.0.0.1`，只有端口可配，且端口必须是 1–65535 的整数；
  - 请求禁用环境变量代理并拒绝任何 HTTP 重定向——即使本机服务返回 302
    指向外网，也不会把请求带出去；
  - 响应有字节上限与总截止时间，超时短（默认 0.8 秒），单个服务失败只记在该服务上，
    扫描函数整体永不向外抛异常，不影响主流程；卸载限制模型数量与总时长。
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import math
import os
import socket
import stat
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import i18n

LOOPBACK = "127.0.0.1"
DEFAULT_TIMEOUT_SEC = 0.8
MAX_RESPONSE_BYTES = 512 * 1024
MAX_UNLOAD_MODELS = 32
MAX_MODELS_PER_PROVIDER = 64
MAX_UNLOAD_SECONDS = 5.0
GPU_TIMEOUT_SEC = 1.5
_READ_CHUNK_BYTES = 16 * 1024

PROVIDER_ORDER: Tuple[str, ...] = ("ollama", "lmstudio", "comfyui")
PROVIDER_NAMES: Dict[str, str] = {
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
    "comfyui": "ComfyUI",
}
DEFAULT_PORTS: Dict[str, int] = {
    "ollama": 11434,
    "lmstudio": 1234,
    "comfyui": 8188,
}
_ENABLED_KEYS = {
    "ollama": "ollama_enabled",
    "lmstudio": "lmstudio_enabled",
    "comfyui": "comfyui_enabled",
}
_PORT_KEYS = {
    "ollama": "ollama_port",
    "lmstudio": "lmstudio_port",
    "comfyui": "comfyui_port",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """拒绝一切重定向：本机服务返回的 Location 也不能把请求带离 127.0.0.1。"""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None


# 显式空代理表：忽略 HTTP_PROXY / HTTPS_PROXY / 系统代理，避免本机探测被代理转发
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


@dataclass(frozen=True)
class LoadedModel:
    """一个已加载（驻留内存 / 显存）的模型实例。"""

    provider: str
    model_id: str
    display_name: str = ""
    size_bytes: int = 0
    vram_bytes: int = 0
    detail: str = ""

    @property
    def title(self) -> str:
        return self.display_name or self.model_id


@dataclass(frozen=True)
class ServiceProcess:
    """监听本地模型服务端口的归属进程（v0.68.0 / AP77）。"""

    pid: int
    name: str
    memory_mb: float = 0.0
    private_mb: float = 0.0


@dataclass(frozen=True)
class GpuProcess:
    """显卡上正在使用显存的进程（v0.68.0 / AP77）。"""

    pid: int
    name: str
    used_mb: int = 0


@dataclass
class ProviderState:
    provider: str
    name: str
    enabled: bool = True
    port: int = 0
    reachable: bool = False
    models: List[LoadedModel] = field(default_factory=list)
    error: str = ""
    note: str = ""
    processes: List[ServiceProcess] = field(default_factory=list)

    @property
    def can_unload(self) -> bool:
        """是否提供可点击的卸载 / 释放动作。"""
        if not self.enabled or not self.reachable:
            return False
        if self.provider == "comfyui":
            return True
        return bool(self.models)


@dataclass(frozen=True)
class GpuInfo:
    name: str
    used_mb: int
    total_mb: int
    processes: Tuple[GpuProcess, ...] = ()


@dataclass
class LlmSnapshot:
    enabled: bool = True
    providers: List[ProviderState] = field(default_factory=list)
    gpu: Optional[GpuInfo] = None
    scanned_ts: float = 0.0
    error: str = ""

    @property
    def total_models(self) -> int:
        return sum(len(p.models) for p in self.providers if p.reachable)

    @property
    def reachable_count(self) -> int:
        return sum(1 for p in self.providers if p.reachable)

    @property
    def total_size_bytes(self) -> int:
        return sum(m.size_bytes for p in self.providers if p.reachable for m in p.models)

    @property
    def total_vram_bytes(self) -> int:
        return sum(m.vram_bytes for p in self.providers if p.reachable for m in p.models)


@dataclass
class UnloadResult:
    provider: str
    requested: int = 0
    ok: int = 0
    failed: int = 0
    messages: List[str] = field(default_factory=list)

    @property
    def all_ok(self) -> bool:
        return self.failed == 0 and self.ok > 0

    def summary(self) -> str:
        name = PROVIDER_NAMES.get(self.provider, self.provider)
        if self.ok and not self.failed:
            return i18n.tr("{name}：已卸载 / 释放 {n} 项", name=name, n=self.ok)
        if self.ok and self.failed:
            reason = self.messages[0] if self.messages else i18n.tr("未知原因")
            return i18n.tr(
                "{name}：成功 {ok} 项，失败 {fail} 项（{reason}）",
                name=name,
                ok=self.ok,
                fail=self.failed,
                reason=i18n.translate_text(reason),
            )
        if self.failed:
            reason = self.messages[0] if self.messages else i18n.tr("未知原因")
            return i18n.tr(
                "{name}：卸载失败（{reason}）",
                name=name,
                reason=i18n.translate_text(reason),
            )
        return i18n.tr("{name}：没有可卸载的模型", name=name)


RequestFn = Callable[[int, str, str, Optional[Dict[str, Any]], float], Tuple[Optional[int], Optional[Dict[str, Any]], str]]


def _valid_port(value: Any, default: int) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return default
    if 1 <= port <= 65535:
        return port
    return default


def _url(port: int, path: str) -> str:
    """拼出唯一的合法目标：http://127.0.0.1:<port><固定路径>。"""
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("端口必须在 1–65535 之间")
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("只允许站内绝对路径")
    return f"http://{LOOPBACK}:{port}{path}"


def _error_text(status: Optional[int], raw: bytes, fallback: str) -> str:
    detail = ""
    if raw:
        text = raw[:4096].decode("utf-8", "replace").strip()
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                for key in ("error", "message", "detail"):
                    value = parsed.get(key)
                    if isinstance(value, str) and value.strip():
                        detail = value.strip()[:160]
                        break
                    if isinstance(value, dict):
                        inner = value.get("message")
                        if isinstance(inner, str) and inner.strip():
                            detail = inner.strip()[:160]
                            break
        except (ValueError, TypeError, RecursionError):
            detail = ""
    if status is None:
        return detail or fallback
    prefix = f"HTTP {status}"
    if status in (401, 403):
        prefix = f"HTTP {status}（需要 API Token 或未授权）"
    return f"{prefix}：{detail}" if detail else prefix


def _response_socket(stream: Any) -> Any:
    """尽力拿到 HTTP 响应的底层 socket，用于按剩余总预算重设单次读取超时。"""
    fp = getattr(stream, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    if sock is None:
        sock = getattr(fp, "_sock", None)
    return sock


def _read_bounded_stream(stream: Any, limit: int, deadline: float) -> bytes:
    """按块读取响应并受总截止时间约束，防止慢速滴流服务无限占用线程。"""
    chunks: List[bytes] = []
    total = 0
    reader = getattr(stream, "read1", None) or stream.read
    sock = _response_socket(stream)
    while total <= limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("读取超过总时长上限")
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.settimeout(remaining)
        chunk = reader(min(_READ_CHUNK_BYTES, limit + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def request_json(
    port: int,
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    timeout: float = DEFAULT_TIMEOUT_SEC,
) -> Tuple[Optional[int], Optional[Dict[str, Any]], str]:
    """向 127.0.0.1:<port> 发一个 JSON 请求；永不抛异常，失败返回友好中文原因。"""
    try:
        url = _url(port, path)
    except ValueError as exc:
        return None, None, str(exc)
    timeout = max(0.2, min(float(timeout), 3.0))
    deadline = time.monotonic() + timeout
    data: Optional[bytes] = None
    headers = {"Accept": "application/json"}
    if body is not None:
        try:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError):
            return None, None, "请求内容无法序列化"
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        remaining = max(0.01, deadline - time.monotonic())
        with _OPENER.open(req, timeout=remaining) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = _read_bounded_stream(resp, MAX_RESPONSE_BYTES, deadline)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = _read_bounded_stream(exc, MAX_RESPONSE_BYTES, deadline)
        except Exception:  # noqa: BLE001 - 读错误体失败不影响主错误码
            raw = b""
        return status, None, _error_text(status, raw[:MAX_RESPONSE_BYTES], "请求被拒绝")
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return None, None, "连接超时"
        if isinstance(reason, ConnectionRefusedError):
            return None, None, "未运行或端口未开放"
        return None, None, f"无法连接（{reason}）"
    except TimeoutError:
        return None, None, "连接超时"
    except (OSError, ValueError) as exc:
        if isinstance(exc, socket.timeout):
            return None, None, "连接超时"
        return None, None, f"无法连接（{exc}）"
    except Exception as exc:  # noqa: BLE001 - 任何意外都降级成一条错误文本
        return None, None, f"请求失败（{exc}）"
    if len(raw) > MAX_RESPONSE_BYTES:
        return None, None, "响应过大，已忽略"
    if status != 200:
        return status, None, _error_text(status, raw, "请求失败")
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return status, {}, ""
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None, None, "返回格式异常"
    if not isinstance(parsed, dict):
        return None, None, "返回格式异常"
    return status, parsed, ""


def _int(value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(number):
        return 0
    try:
        return max(0, int(round(number)))
    except (ValueError, OverflowError):
        return 0


def _requester(requester: Optional[RequestFn]) -> RequestFn:
    return requester or request_json


# ----------------------------------------------------------------------
# 三个服务的探测
# ----------------------------------------------------------------------
def fetch_ollama(
    port: int,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    requester: Optional[RequestFn] = None,
) -> ProviderState:
    state = ProviderState("ollama", PROVIDER_NAMES["ollama"], port=port)
    req = _requester(requester)
    status, data, err = req(port, "GET", "/api/ps", None, timeout)
    if status != 200 or data is None:
        state.error = err or "无响应"
        return state
    state.reachable = True
    items = data.get("models")
    if not isinstance(items, list):
        state.error = "返回格式异常"
        return state
    for item in items[:MAX_MODELS_PER_PROVIDER]:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("name") or item.get("model") or "").strip()
        if not model_id:
            continue
        details_raw = item.get("details")
        details: Dict[str, Any] = details_raw if isinstance(details_raw, dict) else {}
        parts: List[str] = []
        param = details.get("parameter_size")
        quant = details.get("quantization_level")
        if isinstance(param, str) and param:
            parts.append(param)
        if isinstance(quant, str) and quant:
            parts.append(quant)
        expires = item.get("expires_at")
        if isinstance(expires, str) and expires:
            parts.append(f"保留至 {expires[:19].replace('T', ' ')}")
        state.models.append(
            LoadedModel(
                provider="ollama",
                model_id=model_id,
                display_name=model_id,
                size_bytes=_int(item.get("size")),
                vram_bytes=_int(item.get("size_vram")),
                detail=" · ".join(parts),
            )
        )
    return state


def _parse_lmstudio_v1(data: Dict[str, Any]) -> Optional[List[LoadedModel]]:
    raw = data.get("models")
    if not isinstance(raw, list):
        return None
    models: List[LoadedModel] = []
    for entry in raw[:MAX_MODELS_PER_PROVIDER]:
        if len(models) >= MAX_MODELS_PER_PROVIDER:
            break
        if not isinstance(entry, dict):
            continue
        key = str(entry.get("key") or entry.get("id") or "").strip()
        display = str(entry.get("display_name") or key).strip()
        size = _int(entry.get("size_bytes"))
        instances = entry.get("loaded_instances")
        if isinstance(instances, list) and instances:
            for inst in instances[:MAX_MODELS_PER_PROVIDER]:
                if len(models) >= MAX_MODELS_PER_PROVIDER:
                    break
                if not isinstance(inst, dict):
                    continue
                instance_id = str(inst.get("id") or key).strip()
                if not instance_id:
                    continue
                models.append(
                    LoadedModel(
                        provider="lmstudio",
                        model_id=instance_id,
                        display_name=display or instance_id,
                        size_bytes=size,
                        detail=f"实例 {instance_id}" if instance_id != display else "",
                    )
                )
        elif entry.get("state") == "loaded" and key:
            models.append(
                LoadedModel(
                    provider="lmstudio",
                    model_id=key,
                    display_name=display or key,
                    size_bytes=size,
                )
            )
    return models


def fetch_lmstudio(
    port: int,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    requester: Optional[RequestFn] = None,
) -> ProviderState:
    state = ProviderState("lmstudio", PROVIDER_NAMES["lmstudio"], port=port)
    req = _requester(requester)
    status, data, err = req(port, "GET", "/api/v1/models", None, timeout)
    if status == 200 and data is not None:
        models = _parse_lmstudio_v1(data)
        if models is not None:
            state.reachable = True
            state.models = models
            return state
        first_error = "返回格式异常"
    else:
        first_error = err or "无响应"
    # 旧版 LM Studio 没有 /api/v1/*，只在确认端点不存在或格式不符时回退，避免无谓双请求
    fallback_ok = status in (None, 404, 405) or (status == 200 and data is None)
    # status is None 通常是服务没开（同一端口没必要再试一次），直接返回首个错误
    if status is None:
        state.error = first_error
        return state
    if not fallback_ok:
        state.error = first_error
        return state
    status2, data2, err2 = req(port, "GET", "/api/v0/models", None, timeout)
    if status2 != 200 or data2 is None:
        state.error = err2 or first_error
        return state
    raw = data2.get("data")
    if not isinstance(raw, list):
        state.error = "返回格式异常"
        return state
    state.reachable = True
    for entry in raw[:MAX_MODELS_PER_PROVIDER]:
        if len(state.models) >= MAX_MODELS_PER_PROVIDER:
            break
        if not isinstance(entry, dict):
            continue
        if entry.get("state") != "loaded":
            continue
        model_id = str(entry.get("id") or "").strip()
        if not model_id:
            continue
        state.models.append(
            LoadedModel(
                provider="lmstudio",
                model_id=model_id,
                display_name=model_id,
            )
        )
    return state


def fetch_comfyui(
    port: int,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    requester: Optional[RequestFn] = None,
) -> ProviderState:
    state = ProviderState("comfyui", PROVIDER_NAMES["comfyui"], port=port)
    req = _requester(requester)
    status, data, err = req(port, "GET", "/system_stats", None, timeout)
    if status != 200 or data is None:
        state.error = err or "无响应"
        return state
    state.reachable = True
    state.note = "ComfyUI 不提供已加载模型清单；可一键卸载模型并释放显存与缓存"
    return state


_FETCHERS: Dict[str, Callable[..., ProviderState]] = {
    "ollama": fetch_ollama,
    "lmstudio": fetch_lmstudio,
    "comfyui": fetch_comfyui,
}


# ----------------------------------------------------------------------
# 显存（可选）
# ----------------------------------------------------------------------
def _windows_system_directory() -> Optional[Path]:
    """用 GetSystemDirectoryW 取固定的系统目录（通常是 C:\\Windows\\System32）。"""
    if os.name != "nt":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        getter = kernel32.GetSystemDirectoryW
        getter.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
        getter.restype = ctypes.c_uint
        buffer = ctypes.create_unicode_buffer(260)
        length = int(getter(buffer, len(buffer)))
        if length <= 0 or length >= len(buffer):
            return None
        return Path(buffer.value)
    except Exception:  # noqa: BLE001 - 取不到系统目录时不启用显存查询
        return None


def _is_plain_regular_file(path: Path) -> bool:
    """确认路径是普通文件且整条路径没有符号链接 / 重解析点。"""
    try:
        if not path.is_file():
            return False
        lexical = os.path.normcase(os.path.abspath(path))
        resolved = os.path.normcase(os.path.realpath(path))
        if lexical != resolved:
            return False
        current = path
        while True:
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode):
                return False
            attributes = getattr(info, "st_file_attributes", 0)
            if attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return False
            parent = current.parent
            if parent == current:
                break
            current = parent
        return stat.S_ISREG(path.lstat().st_mode)
    except (OSError, ValueError):
        return False


def _find_nvidia_smi() -> Optional[str]:
    """只在固定系统目录查找 nvidia-smi.exe，绝不按 PATH / 当前目录搜索。"""
    if os.name != "nt":
        return None
    system_dir = _windows_system_directory()
    if system_dir is None:
        return None
    candidate = system_dir / "nvidia-smi.exe"
    if _is_plain_regular_file(candidate):
        return str(candidate)
    return None


def _run_nvidia_smi(exe: str, args: List[str], timeout: float) -> Optional[str]:
    kwargs: Dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": max(0.05, float(timeout)),
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run([exe, *args], **kwargs)
    if proc.returncode != 0 or not proc.stdout:
        return None
    return str(proc.stdout)


def _pid_process_name(pid: int) -> str:
    try:
        import psutil  # 延迟导入：没有显卡或缺少依赖时不影响扫描

        return str(psutil.Process(int(pid)).name() or f"PID {pid}")
    except Exception:  # noqa: BLE001 - 进程可能已退出或无权限
        return f"PID {pid}"


def _parse_gpu_processes(text: str) -> Tuple[GpuProcess, ...]:
    used_by_pid: Dict[int, int] = {}
    names: Dict[int, str] = {}
    for line in text.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) != 2:
            continue
        try:
            pid = int(float(parts[0]))
            used = max(0, int(round(float(parts[1]))))
        except (TypeError, ValueError, OverflowError):
            continue
        if pid <= 0:
            continue
        used_by_pid[pid] = used_by_pid.get(pid, 0) + used
        names.setdefault(pid, _pid_process_name(pid))
    rows = [
        GpuProcess(pid=pid, name=names[pid], used_mb=used)
        for pid, used in used_by_pid.items()
    ]
    rows.sort(key=lambda item: (-item.used_mb, item.pid))
    return tuple(rows[:32])


def _query_gpu_processes(exe: str, timeout: float) -> Tuple[GpuProcess, ...]:
    if timeout <= 0.05:
        return ()
    try:
        stdout = _run_nvidia_smi(
            exe,
            [
                "--query-compute-apps=pid,used_memory",
                "--format=csv,noheader,nounits",
            ],
            timeout,
        )
        if not stdout:
            return ()
        return _parse_gpu_processes(stdout)
    except Exception:  # noqa: BLE001 - 进程清单失败不影响显存总量
        return ()


def query_gpu(timeout: float = GPU_TIMEOUT_SEC) -> Optional[GpuInfo]:
    """只读查询 NVIDIA 显存与占用进程；失败 / 超时一律返回 None。"""
    try:
        exe = _find_nvidia_smi()
        if not exe:
            return None
        timeout = max(0.2, min(float(timeout), 3.0))
        deadline = time.monotonic() + timeout
        stdout = _run_nvidia_smi(
            exe,
            [
                "--query-gpu=name,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            timeout,
        )
        if not stdout:
            return None
        rows: List[Tuple[str, int, int]] = []
        for line in stdout.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 3 or not parts[0]:
                continue
            try:
                used = max(0, int(round(float(parts[1]))))
                total = max(0, int(round(float(parts[2]))))
            except (TypeError, ValueError):
                continue
            if total <= 0:
                continue
            rows.append((parts[0], used, total))
        if not rows:
            return None
        # 进程列表复用同一个总预算：主查询慢时直接用剩余时间，绝不额外无限等待
        processes = _query_gpu_processes(exe, deadline - time.monotonic())
        if len(rows) == 1:
            return GpuInfo(rows[0][0], rows[0][1], rows[0][2], processes)
        name = f"{rows[0][0]} 等 {len(rows)} 张"
        return GpuInfo(
            name,
            sum(r[1] for r in rows),
            sum(r[2] for r in rows),
            processes,
        )
    except Exception:  # noqa: BLE001 - 显存只是附加信息，失败不提示也不影响主流程
        return None


def _discover_service_processes(
    ports: Dict[str, int], max_per_provider: int = 8
) -> Dict[str, List[ServiceProcess]]:
    """按服务端口反查监听进程；只读，无权限 / 不支持时返回空列表。"""
    result: Dict[str, List[ServiceProcess]] = {provider: [] for provider in ports}
    try:
        import psutil

        connections = psutil.net_connections(kind="tcp")
    except Exception:  # noqa: BLE001 - 进程归属是增强信息，失败不影响探测
        return result
    port_pids: Dict[int, List[int]] = {}
    for conn in connections:
        try:
            if getattr(conn, "status", "") != psutil.CONN_LISTEN:
                continue
            pid = getattr(conn, "pid", None)
            laddr = getattr(conn, "laddr", None)
            port = int(getattr(laddr, "port", 0) or 0)
        except (TypeError, ValueError, OSError):
            continue
        if not pid or port <= 0:
            continue
        bucket = port_pids.setdefault(port, [])
        if int(pid) not in bucket:
            bucket.append(int(pid))
    for provider, port in ports.items():
        found: List[ServiceProcess] = []
        for pid in port_pids.get(int(port), [])[: max(1, int(max_per_provider))]:
            try:
                proc = psutil.Process(pid)
                name = str(proc.name() or f"PID {pid}")
                info = proc.memory_info()
                rss_mb = round(float(getattr(info, "rss", 0) or 0) / (1024 * 1024), 1)
                private_raw = getattr(info, "private", 0) or 0
                private_mb = round(float(private_raw) / (1024 * 1024), 1)
            except Exception:  # noqa: BLE001 - 进程退出 / 权限不足时跳过
                continue
            found.append(
                ServiceProcess(
                    pid=pid,
                    name=name,
                    memory_mb=max(0.0, rss_mb),
                    private_mb=max(0.0, private_mb),
                )
            )
        result[provider] = found
    return result


# ----------------------------------------------------------------------
# 扫描与卸载
# ----------------------------------------------------------------------
def _disabled_state(provider: str, port: int, master_enabled: bool) -> ProviderState:
    state = ProviderState(provider, PROVIDER_NAMES[provider], enabled=False, port=port)
    state.note = "本地模型管理已关闭" if not master_enabled else "已在设置中关闭"
    return state


ProcessReaderFn = Callable[[Dict[str, int]], Dict[str, List[ServiceProcess]]]


def scan_llm(
    section: Optional[Dict[str, Any]] = None,
    fetcher: Optional[Callable[[str, int, float], ProviderState]] = None,
    gpu_reader: Optional[Callable[[], Optional[GpuInfo]]] = None,
    process_reader: Optional[ProcessReaderFn] = None,
) -> LlmSnapshot:
    """探测所有启用的本地服务；单个失败只落在该服务上，整体永不抛异常。"""
    section = section or {}
    master = bool(section.get("enabled", True))
    timeout = section.get("timeout_sec", DEFAULT_TIMEOUT_SEC)
    try:
        timeout = max(0.2, min(float(timeout), 3.0))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SEC
    snapshot = LlmSnapshot(enabled=master, scanned_ts=time.time())
    if not master:
        for provider in PROVIDER_ORDER:
            port = _valid_port(section.get(_PORT_KEYS[provider]), DEFAULT_PORTS[provider])
            snapshot.providers.append(_disabled_state(provider, port, False))
        return snapshot
    for provider in PROVIDER_ORDER:
        port = _valid_port(section.get(_PORT_KEYS[provider]), DEFAULT_PORTS[provider])
        if not bool(section.get(_ENABLED_KEYS[provider], True)):
            snapshot.providers.append(_disabled_state(provider, port, True))
            continue
        try:
            if fetcher is None:
                state = _FETCHERS[provider](port, timeout)
            else:
                state = fetcher(provider, port, timeout)
            if not isinstance(state, ProviderState):
                raise TypeError("探测结果类型异常")
            state.enabled = True
        except Exception as exc:  # noqa: BLE001 - 不影响其它服务与主流程
            state = ProviderState(
                provider,
                PROVIDER_NAMES[provider],
                port=port,
                error=f"探测失败（{exc}）",
            )
        snapshot.providers.append(state)
    # 进程归属：只对已连通服务按端口查监听进程。注入 fetcher 的纯测试默认不碰主机进程表；
    # 生产扫描（fetcher is None）或显式提供 process_reader 时才查询，失败静默降级。
    reachable_ports = {
        state.provider: state.port for state in snapshot.providers if state.reachable
    }
    if reachable_ports:
        reader = process_reader
        if reader is None and fetcher is None:
            reader = _discover_service_processes
        if reader is not None:
            try:
                found = reader(reachable_ports)
            except Exception:  # noqa: BLE001
                found = {}
            if isinstance(found, dict):
                for state in snapshot.providers:
                    if not state.reachable:
                        continue
                    rows = found.get(state.provider)
                    if rows:
                        state.processes = list(rows)
    if bool(section.get("show_gpu", True)):
        try:
            snapshot.gpu = (gpu_reader or query_gpu)()
        except Exception:  # noqa: BLE001
            snapshot.gpu = None
    return snapshot


def port_for(section: Optional[Dict[str, Any]], provider: str) -> int:
    section = section or {}
    default = DEFAULT_PORTS.get(provider, 0)
    return _valid_port(section.get(_PORT_KEYS.get(provider, ""), default), default)


def _post_ok(
    provider: str,
    port: int,
    path: str,
    body: Dict[str, Any],
    timeout: float,
    requester: Optional[RequestFn],
) -> Tuple[bool, str]:
    req = _requester(requester)
    status, data, err = req(port, "POST", path, body, timeout)
    if status != 200 or data is None:
        return False, err or "无响应"
    error = data.get("error")
    if isinstance(error, str) and error.strip():
        return False, error.strip()[:160]
    return True, ""


def unload_models(
    provider: str,
    port: int,
    model_ids: Optional[List[str]] = None,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    requester: Optional[RequestFn] = None,
) -> UnloadResult:
    """显式卸载指定模型；ComfyUI 忽略 model_ids，调用一次 /free。永不抛异常。"""
    name = PROVIDER_NAMES.get(provider, provider)
    result = UnloadResult(provider=provider)
    try:
        timeout = max(0.2, min(float(timeout), 3.0))
        port = _valid_port(port, 0)
        if port == 0:
            result.failed = 1
            result.messages.append("端口无效")
            return result
        if provider == "comfyui":
            result.requested = 1
            ok, msg = _post_ok(
                provider,
                port,
                "/free",
                {"unload_models": True, "free_memory": True},
                timeout,
                requester,
            )
            if ok:
                result.ok = 1
            else:
                result.failed = 1
                result.messages.append(msg)
            return result
        ids = list(
            dict.fromkeys(
                mid.strip()
                for mid in (model_ids or [])
                if isinstance(mid, str) and mid.strip()
            )
        )
        if provider not in ("ollama", "lmstudio"):
            result.failed = 1
            result.messages.append(f"未知服务：{name}")
            return result
        if not ids:
            result.messages.append("没有可卸载的模型")
            return result
        if len(ids) > MAX_UNLOAD_MODELS:
            result.failed = 1
            result.messages.append(
                f"模型数量过多（{len(ids)} 个，上限 {MAX_UNLOAD_MODELS} 个），已拒绝"
            )
            return result
        result.requested = len(ids)
        deadline = time.monotonic() + min(
            MAX_UNLOAD_SECONDS, timeout * max(1, len(ids))
        )
        for index, model_id in enumerate(ids):
            remaining = deadline - time.monotonic()
            if remaining <= 0.05:
                result.failed += len(ids) - index
                result.messages.append("卸载总时长超过上限，已停止后续请求")
                break
            if provider == "ollama":
                path = "/api/generate"
                body: Dict[str, Any] = {"model": model_id, "keep_alive": 0, "stream": False}
            else:
                path = "/api/v1/models/unload"
                body = {"instance_id": model_id}
            ok, msg = _post_ok(
                provider,
                port,
                path,
                body,
                min(timeout, max(0.05, remaining)),
                requester,
            )
            if ok:
                result.ok += 1
            else:
                result.failed += 1
                if msg and msg not in result.messages:
                    result.messages.append(msg)
        return result
    except Exception as exc:  # noqa: BLE001 - 卸载失败只返回结果，不打断主流程
        result.failed = max(1, result.failed)
        result.messages.append(f"卸载失败（{exc}）")
        return result


# ----------------------------------------------------------------------
# 展示辅助
# ----------------------------------------------------------------------
def fmt_size(num_bytes: int) -> str:
    try:
        value = float(num_bytes)
    except (TypeError, ValueError):
        return "0 B"
    if value <= 0:
        return "0 B"
    if value >= 2**30:
        return f"{value / 2**30:.1f} GB"
    if value >= 2**20:
        return f"{value / 2**20:.0f} MB"
    if value >= 2**10:
        return f"{value / 2**10:.0f} KB"
    return f"{int(value)} B"


def format_gpu(gpu: Optional[GpuInfo]) -> str:
    if gpu is None:
        return ""
    if gpu.total_mb >= 1024:
        return i18n.tr(
            "{name} · 显存已用 {used} / {total} GB",
            name=gpu.name,
            used=f"{gpu.used_mb / 1024:.1f}",
            total=f"{gpu.total_mb / 1024:.1f}",
        )
    return i18n.tr(
        "{name} · 显存已用 {used} / {total} MB",
        name=gpu.name,
        used=f"{gpu.used_mb:.0f}",
        total=f"{gpu.total_mb:.0f}",
    )


def describe_snapshot(snapshot: Optional[LlmSnapshot]) -> str:
    """一句话概括扫描结果，供卡片状态行与通知复用。"""
    if snapshot is None:
        return i18n.tr("尚未扫描 · 仅访问本机 127.0.0.1")
    if not snapshot.enabled:
        return i18n.tr("本地模型管理已关闭（设置 → 清理策略 → 本地模型管理）")
    count = snapshot.total_models
    if count:
        text = i18n.tr(
            "已加载 {n} 个模型 · 占用 {size}",
            n=count,
            size=fmt_size(snapshot.total_size_bytes),
        )
        if snapshot.total_vram_bytes > 0:
            text += i18n.tr("（其中显存 {vram}）", vram=fmt_size(snapshot.total_vram_bytes))
        return text
    if snapshot.reachable_count:
        online = "、".join(p.name for p in snapshot.providers if p.reachable)
        return i18n.tr("{online} 在线，当前未加载模型", online=online)
    errors = [p.name for p in snapshot.providers if p.enabled and p.error]
    if errors:
        return i18n.tr(
            "未检测到本地模型服务（已尝试：{errors}）", errors="、".join(errors)
        )
    return i18n.tr("未检测到本地模型服务")