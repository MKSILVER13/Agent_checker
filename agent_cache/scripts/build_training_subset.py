"""Select customers reproducibly and preserve their entire chronological history."""
from __future__ import annotations

import csv
import json
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COUNTS = {"more_than_3": 3000, "1": 1500, "2": 1150, "3": 350}
SEED = 42


def main() -> None:
    source = ROOT / "data" / "processed"
    target = ROOT / "data" / "training_subset"
    if not (source / "customer_profiles.csv").exists() or not (source / "loan_appointment_events.csv").exists():
        raise FileNotFoundError("Optional large intermediates are absent. Run scripts/build_home_credit_sample.py first; see README.md for the original source location.")
    target.mkdir(parents=True, exist_ok=True)
    with (source / "customer_profiles.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        profile_columns = reader.fieldnames
        profiles = list(reader)
    rng = random.Random(SEED)
    selected: set[str] = set()
    for group, count in COUNTS.items():
        eligible = sorted(p["customer_id"] for p in profiles if p["loan_count_group"] == group)
        selected.update(rng.sample(eligible, count))
    with (target / "customer_profiles.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=profile_columns)
        writer.writeheader()
        writer.writerows(p for p in profiles if p["customer_id"] in selected)

    counts: Counter[str] = Counter()
    first_date = None
    last_date = None
    previous_date = None
    with (source / "loan_appointment_events.csv").open(encoding="utf-8", newline="") as incoming:
        reader = csv.DictReader(incoming)
        with (target / "loan_appointment_events.csv").open("w", encoding="utf-8", newline="") as outgoing:
            writer = csv.DictWriter(outgoing, fieldnames=reader.fieldnames)
            writer.writeheader()
            for row in reader:
                if row["customer_id"] not in selected:
                    continue
                day = row["event_date"]
                if previous_date is not None and day < previous_date:
                    raise ValueError("Source event dates are not ordered")
                previous_date = day
                first_date = first_date or day
                last_date = day
                writer.writerow(row)
                counts[row["event_type"]] += 1
    manifest = {
        "seed": SEED,
        "customers": len(selected),
        "customer_groups": COUNTS,
        "event_counts": dict(counts),
        "total_events": sum(counts.values()),
        "first_event_date": first_date,
        "last_event_date": last_date,
        "selection": "Random customers within the existing loan-count strata; all matching event rows retained.",
        "limitations": [
            "The parent cohort and its strata were selected using complete histories; this is a curated benchmark population.",
            "Dates share a synthetic application anchor; events are proxies for record requests, not observed phone calls.",
            "Profiles are retained for reference; application-time attributes are excluded from historical prediction features.",
        ],
    }
    (target / "subset_summary.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
