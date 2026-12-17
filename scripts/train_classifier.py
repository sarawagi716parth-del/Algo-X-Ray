"""Train and benchmark the observational scikit-learn GBDT exposure classifier on 90d Delta history."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.delta.history import HistoryCacheStore
from backend.engine.ml_classifier import train_and_evaluate_classifier
from backend.settings import load_settings


def main() -> int:
    settings = load_settings()
    store = HistoryCacheStore(settings.cache_dir)
    h_btc, h_eth, _, _ = store.load_hourly_context()
    if len(h_btc) < 72 or len(h_eth) < 72:
        print("Insufficient cached hourly bars. Run scripts/warm_history.py first.")
        return 1

    model_dir = settings.cache_dir / "models"
    report = train_and_evaluate_classifier(h_btc, h_eth, model_dir)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
