"""Single-worker Uvicorn launcher for Algo X-Ray."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.settings import load_settings


def _is_railway_env() -> bool:
    return any(
        os.environ.get(k)
        for k in (
            "RAILWAY_ENVIRONMENT",
            "RAILWAY_ENVIRONMENT_NAME",
            "RAILWAY_PROJECT_ID",
            "RAILWAY_SERVICE_ID",
            "RAILWAY_PUBLIC_DOMAIN",
        )
    )


def resolve_bind_config(default_host: str, default_port: int) -> tuple[str, int]:
    """Bind 0.0.0.0:$PORT on Railway while preserving localhost defaults locally."""
    if not _is_railway_env():
        return default_host, default_port

    if not os.environ.get("XRAY_PUBLIC_ORIGIN") and os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
        domain = os.environ["RAILWAY_PUBLIC_DOMAIN"].strip().rstrip("/")
        if domain:
            os.environ["XRAY_PUBLIC_ORIGIN"] = f"https://{domain}"

    raw_port = os.environ.get("PORT", "").strip()
    port = default_port
    if raw_port.isdigit():
        parsed = int(raw_port)
        if 1 <= parsed <= 65535:
            port = parsed
    return "0.0.0.0", port


def main() -> int:
    settings = load_settings()
    host, port = resolve_bind_config(settings.xray_host, settings.xray_port)
    print(f"Starting Algo X-Ray on http://{host}:{port} (workers=1, reload=False)")
    uvicorn.run(
        "backend.app:app",
        host=host,
        port=port,
        workers=1,
        reload=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
