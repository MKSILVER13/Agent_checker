"""Score one customer at a given date using the saved model and shared features."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.features import FEATURE_NAMES, build_features


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("customer_id")
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    pilot = ROOT / "data" / "pilot"
    index = json.loads((pilot / "customer_index.json").read_text(encoding="utf-8"))
    if args.customer_id not in index:
        parser.error("Customer ID is not in the 1,000-customer pilot")
    bundle = joblib.load(ROOT / "models" / "priority" / "h7.joblib")
    if bundle["feature_names"] != FEATURE_NAMES:
        raise ValueError("Saved model feature schema does not match preprocessing code")
    record = json.loads((pilot / index[args.customer_id]["path"]).read_text(encoding="utf-8"))
    features = build_features(record, args.as_of)
    if features is None:
        parser.error("Customer needs at least 30 days of observed history")
    vector = np.asarray([[features[name] for name in FEATURE_NAMES]])
    with threadpool_limits(limits=1):
        priority = float(bundle["model"].predict(vector)[0])
    print(json.dumps({
        "customer_id": args.customer_id, "as_of": args.as_of.isoformat(),
        "relative_priority": priority, "horizon_days": bundle["horizon_days"],
        "features": {name: None if np.isnan(value) else value for name, value in features.items()},
        "note": "Normalized demand priority for background selection; future events excluded. Caller latency and background resource costs are evaluated separately. Dates within the training period do not constitute held-out predictions.",
    }, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
