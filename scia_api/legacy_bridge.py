"""In-process ASGI bridge to SeedReflections' full platform handler (`server.py`).

Lets one single `uvicorn scia_api.app:app` process serve 100% of the existing
platform (front-page site, `/consumer`, `/admin`, SeedBridge, multi-format
Library Sources, Tools, Prompt Engine, Settings, Auth, Team, Billing, Backup)
alongside the Phase 1-5 FastAPI Control Plane without opening a second port or
duplicating 6,000 lines of proven legacy handlers.
"""
from __future__ import annotations

import asyncio
import email.parser
import io
import threading
from typing import Any

from fastapi import Request
from fastapi.responses import Response

import server as legacy_server

_LEGACY_MODE_LOCK = threading.Lock()


class _MemorySocket:
    """Minimal socket-like wrapper backed by BytesIO for BaseHTTPRequestHandler."""

    def __init__(self, raw_request: bytes):
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str = "r", buffering: int = -1, **kwargs: Any):
        if "w" in mode:
            return self._wfile
        return self._rfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def send(self, data: bytes) -> int:
        self._wfile.write(data)
        return len(data)

    def close(self) -> None:
        pass

    @property
    def response_bytes(self) -> bytes:
        return self._wfile.getvalue()


class _DummyHTTPServer:
    def __init__(self, port: int = 8476):
        self.server_name = "127.0.0.1"
        self.server_port = port
        self.server_address = ("127.0.0.1", port)


class _SilentLegacyHandler(legacy_server.SeedReflectionAPIHandler):
    """Suppress noisy per-request stderr logs when bridged under uvicorn."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _build_raw_http_request(
    method: str,
    target: str,
    headers: list[tuple[str, str]],
    body: bytes,
    *,
    mode: str,
) -> bytes:
    lines = [f"{method} {target} HTTP/1.1"]
    has_host = False
    has_content_length = False
    for name, value in headers:
        low = name.lower()
        if low in {"connection", "transfer-encoding"}:
            continue
        if low == "host":
            has_host = True
            # Translate FastAPI TestClient's synthetic 'testserver' host to a loopback host in local mode
            if mode == "local" and value.strip().lower() == "testserver":
                value = "127.0.0.1:8476"
        if low == "content-length":
            has_content_length = True
        lines.append(f"{name}: {value}")
    if not has_host:
        lines.append("Host: 127.0.0.1:8476")
    if body and not has_content_length:
        lines.append(f"Content-Length: {len(body)}")
    lines.append("Connection: close")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", errors="replace")
    return head + body


def _parse_raw_http_response(raw: bytes) -> tuple[int, list[tuple[str, str]], bytes]:
    if not raw:
        return 500, [("content-type", "application/json")], b'{"error":"Empty legacy bridge response"}'
    sep = b"\r\n\r\n"
    idx = raw.find(sep)
    if idx == -1:
        sep = b"\n\n"
        idx = raw.find(sep)
    if idx == -1:
        return 500, [("content-type", "text/plain")], raw
    head_bytes = raw[:idx]
    body = raw[idx + len(sep) :]
    head_lines = head_bytes.decode("latin-1", errors="replace").splitlines()
    if not head_lines:
        return 500, [], body
    status_parts = head_lines[0].split(" ", 2)
    try:
        status_code = int(status_parts[1])
    except (IndexError, ValueError):
        status_code = 200
    raw_headers = "\r\n".join(head_lines[1:])
    msg = email.parser.Parser().parsestr(raw_headers)
    parsed_headers: list[tuple[str, str]] = []
    for k, v in msg.items():
        lk = k.lower()
        if lk in {"server", "date", "connection", "transfer-encoding"}:
            continue
        parsed_headers.append((k, v))
    return status_code, parsed_headers, body


def _dispatch_sync(
    method: str,
    target: str,
    headers: list[tuple[str, str]],
    body: bytes,
    client_host: str,
    client_port: int,
    *,
    mode: str,
    public_origin: str,
    companion_enabled: bool,
) -> tuple[int, list[tuple[str, str]], bytes]:
    host_port = 8476
    for name, value in headers:
        if name.lower() == "host":
            raw_host = value.strip()
            if ":" in raw_host and not raw_host.endswith("]"):
                try:
                    host_port = int(raw_host.rsplit(":", 1)[1])
                except ValueError:
                    host_port = 8476
            break
    raw_req = _build_raw_http_request(method, target, headers, body, mode=mode)
    sock = _MemorySocket(raw_req)
    with _LEGACY_MODE_LOCK:
        prev_mode = legacy_server.DEPLOYMENT_MODE
        prev_origin = legacy_server.PUBLIC_ORIGIN
        prev_comp = legacy_server.COMPANION_API_ENABLED
        try:
            legacy_server.DEPLOYMENT_MODE = mode
            legacy_server.PUBLIC_ORIGIN = public_origin
            legacy_server.COMPANION_API_ENABLED = companion_enabled
            _SilentLegacyHandler(sock, (client_host, client_port), _DummyHTTPServer(host_port))
        finally:
            legacy_server.DEPLOYMENT_MODE = prev_mode
            legacy_server.PUBLIC_ORIGIN = prev_origin
            legacy_server.COMPANION_API_ENABLED = prev_comp
    return _parse_raw_http_response(sock.response_bytes)


async def proxy_to_legacy(
    request: Request,
    *,
    mode: str,
    public_origin: str,
    companion_enabled: bool,
) -> Response:
    """Execute a FastAPI Request against `server.SeedReflectionAPIHandler` in a worker thread."""
    body = await request.body()
    target = request.url.path
    if request.url.query:
        target = f"{target}?{request.url.query}"
    header_pairs = [(k, v) for k, v in request.headers.items()]
    client_host = request.client.host if request.client else "127.0.0.1"
    client_port = request.client.port if request.client else 0

    status_code, resp_headers, resp_body = await asyncio.to_thread(
        _dispatch_sync,
        request.method,
        target,
        header_pairs,
        body,
        client_host,
        client_port,
        mode=mode,
        public_origin=public_origin,
        companion_enabled=companion_enabled,
    )
    response = Response(content=resp_body, status_code=status_code)
    for key, val in resp_headers:
        if key.lower() == "content-length":
            continue
        response.headers.append(key, val)
    return response
