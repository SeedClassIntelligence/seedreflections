"""Fail-closed release readiness & live origin verification gate for SeedReflections.

Closes CTO finding R1 by probing not only /api/v2/readiness, but also real HTTP
security headers (HSTS on HTTPS, X-Frame-Options, nosniff, Referrer-Policy) and
hosted unauthenticated 401 enforcement on protected archive routes.
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from typing import Any, Callable


def _default_fetch(url: str, timeout: float = 15.0) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "SeedReflections-ReleaseCheck/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, headers, resp.read()
    except urllib.error.HTTPError as exc:
        headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else ())}
        return exc.code, headers, exc.read()


def run_release_checks(
    origin: str,
    *,
    timeout: float = 15.0,
    fetch_fn: Callable[[str, float], tuple[int, dict[str, str], bytes]] | None = None,
) -> dict[str, Any]:
    base = origin.rstrip("/")
    fetch = fetch_fn or _default_fetch
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    # 1. Readiness endpoint
    readiness_payload: dict[str, Any] = {}
    readiness_headers: dict[str, str] = {}
    try:
        status, readiness_headers, raw = fetch(f"{base}/api/v2/readiness", timeout)
        readiness_payload = json.loads(raw.decode("utf-8"))
        add("readiness_endpoint", status == 200 and bool(readiness_payload.get("ready")), f"HTTP {status}, ready={readiness_payload.get('ready')}")
        for inner in readiness_payload.get("checks") or []:
            checks.append(inner)
    except Exception as exc:
        add("readiness_endpoint", False, f"Unreachable or invalid JSON: {exc}")

    # 2. Security headers on origin
    xfo = readiness_headers.get("x-frame-options", "")
    xcto = readiness_headers.get("x-content-type-options", "")
    refpol = readiness_headers.get("referrer-policy", "")
    hsts = readiness_headers.get("strict-transport-security", "")
    add("security_headers", xfo.upper() == "DENY" and xcto.lower() == "nosniff" and bool(refpol),
        f"XFO={xfo or 'missing'}, XCTO={xcto or 'missing'}, Referrer-Policy={refpol or 'missing'}")
    if base.startswith("https://"):
        add("https_hsts", "max-age=" in hsts.lower(), hsts or "Strict-Transport-Security header missing on HTTPS origin")

    # 3. Hosted authentication boundary check (unauthenticated /conversations must return 401)
    mode = str(readiness_payload.get("mode") or ("hosted" if base.startswith("https://") else "local")).lower()
    if mode != "local":
        try:
            conv_status, _, _ = fetch(f"{base}/api/v2/conversations", timeout)
            add("hosted_auth_boundary", conv_status == 401, f"Unauthenticated /api/v2/conversations returned HTTP {conv_status}")
        except Exception as exc:
            add("hosted_auth_boundary", False, f"Auth probe failed: {exc}")

    return {
        "origin": base,
        "mode": mode,
        "ready": all(item.get("passed") for item in checks) and bool(checks),
        "checks": checks,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fail-closed release gate for SeedReflections")
    parser.add_argument("--origin", required=True, help="Target origin, e.g. https://seedreflections.com")
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args(argv)
    result = run_release_checks(args.origin, timeout=args.timeout)
    print(json.dumps(result, indent=2))
    return 0 if result.get("ready") else 1


if __name__ == "__main__":
    raise SystemExit(main())
