"""Prewarm validated public historical data from Delta Exchange India."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.delta.client import DeltaReadOnlyClient
from backend.delta.history import warm_all_history
from backend.settings import load_settings


async def _run() -> int:
    settings = load_settings()
    client = DeltaReadOnlyClient()
    summary = await warm_all_history(client, settings.cache_dir, days=90)
    print("History warmup complete:")
    for k, v in summary.items():
        print(f"  {k}: {v}")
    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
