"""Real HTTP backend client for SeedReflections Control Plane (`scia_api`).

Talks directly to a running local (`http://127.0.0.1:8476`) or hosted
(`https://seedreflections.com`) SeedReflections server using `httpx`.
Never mocks or simulates responses.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

DEFAULT_SERVER_URL = "http://127.0.0.1:8476"


class BackendError(RuntimeError):
    """Structured error raised when the SeedReflections server rejects or fails a call."""

    def __init__(self, message: str, *, status_code: int = 0, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": str(self),
            "status_code": self.status_code,
            "detail": self.payload,
        }


class SeedReflectionsBackend:
    """Thin, deterministic HTTP + SSE client over SeedReflections `/api/v2/*`."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float = 45.0,
        transport: httpx.BaseTransport | None = None,
    ):
        resolved_url = (
            base_url
            or os.environ.get("SEED_REFLECTIONS_URL")
            or DEFAULT_SERVER_URL
        ).strip().rstrip("/")
        self.base_url = resolved_url
        self.token = (
            token
            if token is not None
            else (os.environ.get("SEED_REFLECTIONS_TOKEN") or "").strip()
        )
        self.timeout = timeout
        self._transport = transport

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if extra:
            headers.update(extra)
        return headers

    def _client(self, timeout: float | None = None) -> httpx.Client:
        kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "timeout": timeout if timeout is not None else self.timeout,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _parse_response(self, resp: httpx.Response) -> dict[str, Any]:
        text = resp.text
        try:
            data = resp.json() if text else {}
        except ValueError:
            data = {"raw": text}
        if resp.status_code >= 400:
            msg = ""
            if isinstance(data, dict):
                msg = str(data.get("detail") or data.get("error") or "")
            if not msg:
                msg = f"HTTP {resp.status_code} from {resp.request.method} {resp.request.url.path}"
            raise BackendError(msg, status_code=resp.status_code, payload=data)
        return data if isinstance(data, dict) else {"data": data}

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        try:
            with self._client(timeout=timeout) as client:
                resp = client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    files=files,
                    headers=self._headers(),
                )
        except httpx.ConnectError:
            raise BackendError(
                f"Cannot reach SeedReflections server at {self.base_url}. "
                "Start it with `seedreflections server start` or point to your hosted URL with `seedreflections session use-server <url>`.",
                status_code=0,
            ) from None
        except httpx.TimeoutException:
            raise BackendError(
                f"Request timed out contacting {self.base_url}{path}.",
                status_code=0,
            ) from None
        return self._parse_response(resp)

    def get(self, path: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("GET", path, params=params)

    def post(
        self,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        return self.request("POST", path, json_body=json_body, files=files, timeout=timeout)

    def put(self, path: str, *, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("PUT", path, json_body=json_body)

    def delete(self, path: str) -> dict[str, Any]:
        return self.request("DELETE", path)

    def upload_file(self, path: str, file_path: str | Path, field_name: str = "file") -> dict[str, Any]:
        target = Path(file_path).expanduser().resolve()
        if not target.is_file():
            raise BackendError(f"File not found: {target}", status_code=0)
        raw = target.read_bytes()
        return self.post(path, files={field_name: (target.name, raw, "application/octet-stream")}, timeout=120.0)

    def stream_sse(
        self,
        path: str,
        json_body: dict[str, Any],
        *,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        timeout: float = 120.0,
    ) -> list[tuple[str, dict[str, Any]]]:
        """POST to an SSE streaming endpoint and parse all `(event_name, payload)` frames."""
        collected: list[tuple[str, dict[str, Any]]] = []
        try:
            with self._client(timeout=timeout) as client:
                with client.stream(
                    "POST",
                    path,
                    json=json_body,
                    headers=self._headers({"Accept": "text/event-stream"}),
                ) as resp:
                    if resp.status_code >= 400:
                        raw_err = resp.read().decode("utf-8", errors="replace")
                        try:
                            parsed = json.loads(raw_err)
                            msg = str(parsed.get("detail") or parsed.get("error") or raw_err)
                        except ValueError:
                            parsed = {"raw": raw_err}
                            msg = raw_err or f"HTTP {resp.status_code}"
                        raise BackendError(msg, status_code=resp.status_code, payload=parsed)

                    event_name = "message"
                    data_lines: list[str] = []

                    def flush_frame() -> None:
                        nonlocal event_name, data_lines
                        if not data_lines:
                            return
                        raw_data = "\n".join(data_lines)
                        try:
                            payload = json.loads(raw_data)
                            if not isinstance(payload, dict):
                                payload = {"value": payload}
                        except ValueError:
                            payload = {"raw": raw_data}
                        collected.append((event_name, payload))
                        if on_event:
                            on_event(event_name, payload)
                        event_name = "message"
                        data_lines = []

                    for line in resp.iter_lines():
                        if not line:
                            flush_frame()
                            continue
                        if line.startswith("event:"):
                            event_name = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].strip())
                    flush_frame()
        except BackendError:
            raise
        except httpx.ConnectError:
            raise BackendError(
                f"Cannot reach SeedReflections server at {self.base_url}. "
                "Start it with `seedreflections server start`.",
                status_code=0,
            ) from None
        except httpx.TimeoutException:
            raise BackendError(f"Stream timed out contacting {self.base_url}{path}.", status_code=0) from None
        return collected


def find_repo_root() -> Path | None:
    """Locate the SeedReflections repository root when running from a source checkout."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "scia_api" / "app.py").is_file() and (parent / "server.py").is_file():
            return parent
    cwd = Path.cwd().resolve()
    if (cwd / "scia_api" / "app.py").is_file():
        return cwd
    return None
