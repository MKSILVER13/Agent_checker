"""Build weekly, point-in-time feature rows and future-event labels."""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.features import FEATURE_NAMES, build_features


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot-dir", type=Path, default=ROOT / "data" / "pilot")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "features")
    args = parser.parse_args()
    index = json.loads((args.pilot_dir / "customer_index.json").read_text(encoding="utf-8"))
    records = {
        cid: json.loads((args.pilot_dir / item["path"]).read_text(encoding="utf-8"))
        for cid, item in sorted(index.items())
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    end = date(2025, 9, 1)
    horizon = 7
    counts: Counter[str] = Counter()
    positives: Counter[str] = Counter()
    windows = []
    output = args.output_dir / "pilot_snapshots.csv"
    metadata_columns = ["customer_id", "snapshot_date", "horizon_end", "split", "requested_next_7_days", "future_event_count"]
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=metadata_columns + FEATURE_NAMES)
        writer.writeheader()
        for week in range(26):
            snapshot = end - timedelta(days=(26 - week) * horizon)
            horizon_end = snapshot + timedelta(days=horizon)
            split = "train" if week < 16 else "validation" if week < 21 else "test"
            windows.append({"snapshot_date": snapshot.isoformat(), "horizon_end": horizon_end.isoformat(), "split": split})
            for customer_id, record in records.items():
                features = build_features(record, snapshot)
                if features is None:
                    continue
                future_count = sum(snapshot.isoformat() < e["event_date"] <= horizon_end.isoformat() for e in record["history"])
                label = int(future_count > 0)
                writer.writerow({
                    "customer_id": customer_id, "snapshot_date": snapshot.isoformat(),
                    "horizon_end": horizon_end.isoformat(), "split": split,
                    "requested_next_7_days": label, "future_event_count": future_count,
                    **{key: "" if math.isnan(value) else value for key, value in features.items()},
                })
                counts[split] += 1
                positives[split] += label
    manifest = {
        "source_customers": len(records), "horizon_days": horizon, "observation_end": end.isoformat(),
        "feature_names": FEATURE_NAMES, "feature_count": len(FEATURE_NAMES),
        "rows_by_split": dict(counts), "positive_rows_by_split": dict(positives),
        "total_rows": sum(counts.values()), "windows": windows,
        "feature_window": "Only events <= snapshot_date; rolling w-day windows are (t-w,t].",
        "target_window": "Events in (snapshot_date,horizon_end]; entire label window must be observed.",
        "eligibility": "Customer first observed at least 30 days before snapshot.",
        "excluded_inputs": ["customer_id", "profile", "future_event_count", "requested_next_7_days", "calendar dates", "full-history loan counts", "outstanding balance"],
        "limits": ["Synthetic shared date anchor and proxy requests.", "Inferred borrow dates and curated full-history cohort remain limitations of the source benchmark."],
    }
    (args.output_dir / "preprocessing_summary.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in manifest.items() if key != "windows"}, indent=2))


if __name__ == "__main__":
    main()
