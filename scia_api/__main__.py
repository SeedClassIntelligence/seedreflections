"""Production entrypoint for the SeedReflections Unified Control Plane.

Honors SEED_REFLECTIONS_HOST, SEED_REFLECTIONS_PORT, and
SEED_REFLECTIONS_TRUST_PROXY so Docker, Compose, and systemd run the same
unified FastAPI runtime with clean signal handling.
"""
from __future__ import annotations

import os
import uvicorn


def build_uvicorn_kwargs() -> dict:
    host = os.environ.get("SEED_REFLECTIONS_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.environ.get("SEED_REFLECTIONS_PORT", "8476"))
    trust_proxy = os.environ.get("SEED_REFLECTIONS_TRUST_PROXY", "0").strip() == "1"
    return {
        "app": "scia_api.app:app",
        "host": host,
        "port": port,
        "proxy_headers": trust_proxy,
        "forwarded_allow_ips": "*" if trust_proxy else "127.0.0.1",
    }


def main() -> None:
    uvicorn.run(**build_uvicorn_kwargs())


if __name__ == "__main__":
    main()
