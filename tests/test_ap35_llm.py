"""AP35（v0.54.0）：本地 LLM 模型管理核心测试。

包含纯解析 / 分发测试，以及起一个真实 127.0.0.1 HTTP 服务的往返测试，
确认请求真的只走本机、POST 体符合各服务 API 约定、重定向不会被跟随。
"""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest

from app.core import llm
from app.core.llm import (
    DEFAULT_PORTS,
    GpuInfo,
    LlmSnapshot,
    LoadedModel,
    ProviderState,
    UnloadResult,
)


# ----------------------------------------------------------------------
# 假 HTTP 服务（只监听 127.0.0.1）
# ----------------------------------------------------------------------
class _State:
    def __init__(self) -> None:
        self.routes: Dict[Tuple[str, str], Tuple[int, Any, Dict[str, str]]] = {}
        self.requests: List[Tuple[str, str, Any]] = []


def _make_handler(state: _State):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # 安静
            pass

        def _handle(self, method: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body: Any = None
            if raw:
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = raw.decode("utf-8", "replace")
            state.requests.append((method, self.path, body))
            status, payload, headers = state.routes.get(
                (method, self.path), (404, {"error": "not found"}, {})
            )
            data = b"" if payload is None else json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if data:
                self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

    return Handler


@pytest.fixture
def local_server():
    state = _State()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _fake_requester(
    responses: Dict[Tuple[str, str], Tuple[Optional[int], Optional[Dict[str, Any]], str]],
    calls: Optional[List[Tuple[int, str, str, Any, float]]] = None,
):
    def req(
        port: int,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        timeout: float = 0.8,
    ) -> Tuple[Optional[int], Optional[Dict[str, Any]], str]:
        if calls is not None:
            calls.append((port, method, path, body, timeout))
        return responses.get((method, path), (None, None, "未运行或端口未开放"))

    return req


# ----------------------------------------------------------------------
# 配置与隐私边界
# ----------------------------------------------------------------------
def test_llm_settings_defaults_and_clamp(config):
    assert config.get("llm.enabled") is True
    assert config.get("llm.ollama_port") == 11434
    assert config.get("llm.lmstudio_port") == 1234
    assert config.get("llm.comfyui_port") == 8188
    assert config.get("llm.show_gpu") is True
    assert config.get("llm.timeout_sec") == 0.8
    assert config.set("llm.ollama_port", 70000)
    assert config.get("llm.ollama_port") == 65535
    assert config.set("llm.timeout_sec", 99)
    assert config.get("llm.timeout_sec") == 3.0


def test_url_only_loopback_and_valid_port():
    assert llm._url(11434, "/api/ps") == "http://127.0.0.1:11434/api/ps"
    for bad_port in (0, -1, 65536, "11434"):
        with pytest.raises(ValueError):
            llm._url(bad_port, "/api/ps")  # type: ignore[arg-type]
    for bad_path in ("api/ps", "http://evil.example/x", "//evil.example/x"):
        with pytest.raises(ValueError):
            llm._url(11434, bad_path)


def test_request_json_invalid_target_returns_error():
    status, data, err = llm.request_json(0, "GET", "/api/ps")
    assert status is None and data is None and "端口" in err
    status, data, err = llm.request_json(11434, "GET", "http://evil.example")
    assert status is None and "站内" in err


def test_no_redirect_and_no_proxy_handlers(monkeypatch, local_server):
    redirect = llm._NoRedirect()
    assert redirect.redirect_request(None, None, 302, "Found", {}, "http://example.com") is None
    handlers = llm._OPENER.handlers
    assert any(isinstance(h, llm._NoRedirect) for h in handlers)
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in handlers)
    # 环境里塞一个不存在的代理，本机探测仍必须直连成功
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    port, state = local_server
    state.routes[("GET", "/api/ps")] = (200, {"models": []}, {})
    st = llm.fetch_ollama(port)
    assert st.reachable and state.requests[-1][1] == "/api/ps"


# ----------------------------------------------------------------------
# 真实本地 HTTP 往返
# ----------------------------------------------------------------------
def test_real_http_ollama_ps_and_unload(local_server):
    port, state = local_server
    state.routes[("GET", "/api/ps")] = (
        200,
        {
            "models": [
                {
                    "name": "qwen3:8b",
                    "size": 6_591_830_464,
                    "size_vram": 5_333_539_264,
                    "expires_at": "2026-12-18T23:47:07.93355+08:00",
                    "details": {"parameter_size": "8.0B", "quantization_level": "Q4_K_M"},
                }
            ]
        },
        {},
    )
    state.routes[("POST", "/api/generate")] = (200, {"model": "qwen3:8b", "done": True}, {})
    st = llm.fetch_ollama(port)
    assert st.reachable and len(st.models) == 1
    model = st.models[0]
    assert model.model_id == "qwen3:8b"
    assert model.size_bytes == 6_591_830_464
    assert model.vram_bytes == 5_333_539_264
    assert "8.0B" in model.detail and "Q4_K_M" in model.detail
    assert "保留至" in model.detail
    assert st.can_unload

    res = llm.unload_models("ollama", port, ["qwen3:8b"])
    assert res.all_ok and res.ok == 1 and res.requested == 1
    post = [r for r in state.requests if r[0] == "POST"][0]
    assert post[1] == "/api/generate"
    assert post[2] == {"model": "qwen3:8b", "keep_alive": 0, "stream": False}


def test_real_http_lmstudio_v1_and_unload(local_server):
    port, state = local_server
    state.routes[("GET", "/api/v1/models")] = (
        200,
        {
            "models": [
                {
                    "type": "llm",
                    "key": "qwen/qwen3-8b",
                    "display_name": "Qwen3 8B",
                    "size_bytes": 5_000_000_000,
                    "loaded_instances": [{"id": "qwen/qwen3-8b", "config": {}}],
                },
                {
                    "type": "llm",
                    "key": "unloaded/model",
                    "display_name": "Unloaded",
                    "loaded_instances": [],
                },
            ]
        },
        {},
    )
    state.routes[("POST", "/api/v1/models/unload")] = (200, {"instance_id": "qwen/qwen3-8b"}, {})
    st = llm.fetch_lmstudio(port)
    assert st.reachable and [m.model_id for m in st.models] == ["qwen/qwen3-8b"]
    assert st.models[0].title == "Qwen3 8B"
    res = llm.unload_models("lmstudio", port, ["qwen/qwen3-8b"])
    assert res.all_ok
    post = [r for r in state.requests if r[0] == "POST"][0]
    assert post[1] == "/api/v1/models/unload"
    assert post[2] == {"instance_id": "qwen/qwen3-8b"}


def test_real_http_lmstudio_v0_fallback(local_server):
    port, state = local_server
    state.routes[("GET", "/api/v0/models")] = (
        200,
        {
            "object": "list",
            "data": [
                {"id": "loaded-a", "state": "loaded", "type": "llm"},
                {"id": "not-loaded-b", "state": "not-loaded", "type": "llm"},
            ],
        },
        {},
    )
    st = llm.fetch_lmstudio(port)
    assert st.reachable
    assert [m.model_id for m in st.models] == ["loaded-a"]
    paths = [r[1] for r in state.requests]
    assert paths == ["/api/v1/models", "/api/v0/models"]


def test_real_http_comfyui_stats_and_free(local_server):
    port, state = local_server
    state.routes[("GET", "/system_stats")] = (200, {"system": {"os": "nt"}, "devices": []}, {})
    state.routes[("POST", "/free")] = (200, {}, {})
    st = llm.fetch_comfyui(port)
    assert st.reachable and st.models == [] and st.can_unload
    assert "不提供已加载模型清单" in st.note
    res = llm.unload_models("comfyui", port, [])
    assert res.all_ok and res.requested == 1 and res.ok == 1
    post = [r for r in state.requests if r[0] == "POST"][0]
    assert post[1] == "/free"
    assert post[2] == {"unload_models": True, "free_memory": True}


def test_real_http_redirect_not_followed(local_server):
    port, state = local_server
    state.routes[("GET", "/api/ps")] = (302, {}, {"Location": "http://example.com/steal"})
    st = llm.fetch_ollama(port)
    assert not st.reachable
    assert "HTTP 302" in st.error
    assert [r[1] for r in state.requests] == ["/api/ps"]


def test_real_http_error_status_is_friendly(local_server):
    port, state = local_server
    state.routes[("GET", "/api/ps")] = (401, {"error": "invalid token"}, {})
    st = llm.fetch_ollama(port)
    assert not st.reachable
    assert "401" in st.error and "API Token" in st.error and "invalid token" in st.error


def test_unreachable_port_reports_reason():
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    st = llm.fetch_ollama(port, timeout=0.2)
    assert not st.reachable
    assert st.error


# ----------------------------------------------------------------------
# 解析细节（假 requester）
# ----------------------------------------------------------------------
def test_ollama_empty_and_malformed():
    calls: List[Any] = []
    req = _fake_requester({("GET", "/api/ps"): (200, {"models": []}, "")}, calls)
    st = llm.fetch_ollama(11434, requester=req)
    assert st.reachable and st.models == [] and not st.can_unload
    assert calls[0][:3] == (11434, "GET", "/api/ps")

    req2 = _fake_requester({("GET", "/api/ps"): (200, {"models": "oops"}, "")})
    st2 = llm.fetch_ollama(11434, requester=req2)
    assert st2.reachable and "格式异常" in st2.error

    req3 = _fake_requester({("GET", "/api/ps"): (None, None, "未运行或端口未开放")})
    st3 = llm.fetch_ollama(11434, requester=req3)
    assert not st3.reachable and "未运行" in st3.error


def test_lmstudio_v1_non_list_then_v0_and_total_failure():
    calls: List[Any] = []
    req = _fake_requester(
        {
            ("GET", "/api/v1/models"): (200, {"models": [{"key": "a", "state": "loaded"}]}, ""),
        },
        calls,
    )
    st = llm.fetch_lmstudio(1234, requester=req)
    assert st.reachable and [m.model_id for m in st.models] == ["a"]

    down = _fake_requester({})
    st_down = llm.fetch_lmstudio(1234, requester=down)
    assert not st_down.reachable and "未运行" in st_down.error

    malformed = _fake_requester(
        {
            ("GET", "/api/v1/models"): (200, {"models": "bad"}, ""),
            ("GET", "/api/v0/models"): (200, {"data": "bad"}, ""),
        }
    )
    st_bad = llm.fetch_lmstudio(1234, requester=malformed)
    assert not st_bad.reachable and "格式异常" in st_bad.error


def test_comfyui_unreachable():
    req = _fake_requester({("GET", "/system_stats"): (None, None, "连接超时")})
    st = llm.fetch_comfyui(8188, requester=req)
    assert not st.reachable and st.error == "连接超时" and not st.can_unload


def test_unload_dispatch_variants_and_errors():
    calls: List[Any] = []

    def req(port, method, path, body=None, timeout=0.8):
        calls.append((port, method, path, body, timeout))
        if path == "/api/generate" and body["model"] == "bad":
            return 500, None, "HTTP 500：boom"
        return 200, {"done": True}, ""

    res = llm.unload_models("ollama", 11434, ["ok1", "bad", "ok2"], requester=req)
    assert res.requested == 3 and res.ok == 2 and res.failed == 1
    assert not res.all_ok
    assert "成功 2 项，失败 1 项" in res.summary()
    assert calls[0][1] == "POST" and calls[0][2] == "/api/generate"

    empty = llm.unload_models("ollama", 11434, [], requester=req)
    assert empty.requested == 0 and empty.ok == 0 and empty.failed == 0
    assert "没有可卸载" in empty.summary()

    unknown = llm.unload_models("vllm", 8000, ["m"], requester=req)
    assert unknown.failed == 1 and "未知服务" in unknown.messages[0]

    bad_port = llm.unload_models("ollama", 0, ["m"], requester=req)
    assert bad_port.failed == 1 and "端口无效" in bad_port.messages[0]


def test_unload_never_raises_on_requester_exception():
    def boom(*args, **kwargs):
        raise RuntimeError("socket exploded")

    res = llm.unload_models("lmstudio", 1234, ["a"], requester=boom)
    assert res.failed == 1 and res.ok == 0
    assert "卸载失败" in res.summary()


def test_unload_error_field_in_200_body():
    def req(port, method, path, body=None, timeout=0.8):
        return 200, {"error": "model not found"}, ""

    res = llm.unload_models("ollama", 11434, ["ghost"], requester=req)
    assert res.failed == 1 and "model not found" in res.messages[0]


# ----------------------------------------------------------------------
# scan_llm
# ----------------------------------------------------------------------
def _ok_state(provider: str, port: int, timeout: float) -> ProviderState:
    st = ProviderState(provider, llm.PROVIDER_NAMES[provider], port=port, reachable=True)
    if provider == "ollama":
        st.models = [LoadedModel(provider, "qwen3:8b", size_bytes=4 * 2**30, vram_bytes=3 * 2**30)]
    return st


def test_scan_master_disabled_skips_all_requests():
    seen: List[Any] = []
    snap = llm.scan_llm(
        {"enabled": False},
        fetcher=lambda p, port, t: seen.append(p) or _ok_state(p, port, t),
        gpu_reader=lambda: seen.append("gpu") or None,
    )
    assert not snap.enabled and seen == []
    assert [p.provider for p in snap.providers] == list(llm.PROVIDER_ORDER)
    assert all(not p.enabled for p in snap.providers)
    assert snap.total_models == 0
    assert "已关闭" in llm.describe_snapshot(snap)


def test_scan_respects_provider_toggles_ports_and_gpu_flag():
    seen: List[Any] = []

    def fetcher(provider: str, port: int, timeout: float) -> ProviderState:
        seen.append((provider, port, timeout))
        return _ok_state(provider, port, timeout)

    section = {
        "enabled": True,
        "ollama_enabled": True,
        "ollama_port": 11500,
        "lmstudio_enabled": False,
        "lmstudio_port": 1234,
        "comfyui_enabled": True,
        "comfyui_port": 9999,
        "show_gpu": False,
        "timeout_sec": 0.5,
    }
    gpu_called: List[bool] = []
    snap = llm.scan_llm(
        section, fetcher=fetcher, gpu_reader=lambda: gpu_called.append(True) or None
    )
    assert seen == [("ollama", 11500, 0.5), ("comfyui", 9999, 0.5)]
    assert not gpu_called and snap.gpu is None
    states = {p.provider: p for p in snap.providers}
    assert states["lmstudio"].enabled is False and "关闭" in states["lmstudio"].note
    assert snap.total_models == 1
    assert snap.total_size_bytes == 4 * 2**30
    assert snap.total_vram_bytes == 3 * 2**30
    text = llm.describe_snapshot(snap)
    assert "已加载 1 个模型" in text and "其中显存 3.0 GB" in text


def test_scan_single_failure_does_not_break_others():
    def fetcher(provider: str, port: int, timeout: float) -> ProviderState:
        if provider == "ollama":
            raise RuntimeError("boom")
        return _ok_state(provider, port, timeout)

    snap = llm.scan_llm(
        {"enabled": True, "show_gpu": True, "timeout_sec": 99},
        fetcher=fetcher,
        gpu_reader=lambda: GpuInfo("RTX 4060", 2048, 8188),
    )
    states = {p.provider: p for p in snap.providers}
    assert not states["ollama"].reachable and "探测失败" in states["ollama"].error
    assert states["comfyui"].reachable
    assert snap.gpu == GpuInfo("RTX 4060", 2048, 8188)


def test_scan_gpu_reader_exception_is_swallowed():
    snap = llm.scan_llm(
        {"enabled": True, "show_gpu": True},
        fetcher=_ok_state,
        gpu_reader=lambda: (_ for _ in ()).throw(RuntimeError("gpu")),
    )
    assert snap.gpu is None


def test_scan_all_offline_messages():
    def offline(provider: str, port: int, timeout: float) -> ProviderState:
        return ProviderState(provider, llm.PROVIDER_NAMES[provider], port=port, error="未运行")

    snap = llm.scan_llm({"enabled": True, "show_gpu": False}, fetcher=offline)
    text = llm.describe_snapshot(snap)
    assert "未检测到本地模型服务" in text and "Ollama" in text
    assert snap.reachable_count == 0


# ----------------------------------------------------------------------
# GPU
# ----------------------------------------------------------------------
def test_query_gpu_parses_single_and_multi(monkeypatch):
    monkeypatch.setattr(llm, "_find_nvidia_smi", lambda: "nvidia-smi")
    monkeypatch.setattr(
        llm.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=0, stdout="NVIDIA GeForce RTX 4060, 2048, 8188\n"
        ),
    )
    gpu = llm.query_gpu()
    assert gpu == GpuInfo("NVIDIA GeForce RTX 4060", 2048, 8188)
    assert "2.0 / 8.0 GB" in llm.format_gpu(gpu)

    monkeypatch.setattr(
        llm.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=0, stdout="GPU A, 100, 1024\nGPU B, 300, 2048\n"
        ),
    )
    gpu2 = llm.query_gpu()
    assert gpu2 is not None and gpu2.name == "GPU A 等 2 张" and gpu2.used_mb == 400


def test_query_gpu_absent_or_bad_output_returns_none(monkeypatch):
    monkeypatch.setattr(llm, "_find_nvidia_smi", lambda: None)
    assert llm.query_gpu() is None

    monkeypatch.setattr(llm, "_find_nvidia_smi", lambda: "nvidia-smi")
    monkeypatch.setattr(
        llm.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="")
    )
    assert llm.query_gpu() is None

    monkeypatch.setattr(
        llm.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="garbage\n")
    )
    assert llm.query_gpu() is None

    def boom(*a, **k):
        raise TimeoutError("slow")

    monkeypatch.setattr(llm.subprocess, "run", boom)
    assert llm.query_gpu() is None


# ----------------------------------------------------------------------
# 展示辅助
# ----------------------------------------------------------------------
def test_format_helpers():
    assert llm.fmt_size(0) == "0 B"
    assert llm.fmt_size(512) == "512 B"
    assert llm.fmt_size(2048) == "2 KB"
    assert llm.fmt_size(5 * 2**20) == "5 MB"
    assert llm.fmt_size(6 * 2**30) == "6.0 GB"
    assert llm.format_gpu(None) == ""
    small = GpuInfo("iGPU", 256, 512)
    assert llm.format_gpu(small) == "iGPU · 显存已用 256 / 512 MB"


def test_describe_snapshot_empty_states():
    assert "尚未扫描" in llm.describe_snapshot(None)
    online = LlmSnapshot(
        enabled=True,
        providers=[ProviderState("ollama", "Ollama", port=11434, reachable=True)],
    )
    assert "Ollama 在线，当前未加载模型" in llm.describe_snapshot(online)


def test_unload_result_summary_states():
    assert "已卸载 / 释放 1 项" in UnloadResult("comfyui", 1, 1, 0).summary()
    failed = UnloadResult("ollama", 1, 0, 1, ["未运行或端口未开放"])
    assert "卸载失败" in failed.summary() and "未运行" in failed.summary()
    partial = UnloadResult("ollama", 2, 1, 1, ["HTTP 500"])
    assert "成功 1 项，失败 1 项" in partial.summary()


def test_default_ports_constant_matches_roadmap():
    assert DEFAULT_PORTS == {"ollama": 11434, "lmstudio": 1234, "comfyui": 8188}
