"""Single-worker Uvicorn launcher for Algo X-Ray."""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.settings import load_settings


def main() -> int:
    settings = load_settings()
    print(f"Starting Algo X-Ray on http://{settings.xray_host}:{settings.xray_port} (workers=1, reload=False)")
    uvicorn.run(
        "backend.app:app",
        host=settings.xray_host,
        port=settings.xray_port,
        workers=1,
        reload=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
