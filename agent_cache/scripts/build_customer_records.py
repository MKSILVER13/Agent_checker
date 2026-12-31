"""Build a seeded customer cohort with individual profile/history JSON records."""
from __future__ import annotations

import csv
import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED = 42


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "pilot")
    parser.add_argument("--exclude-index", type=Path)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--customers", type=int, default=1000)
    parser.add_argument("--include-index", type=Path, help="Retain every customer from an earlier nested cohort")
    args = parser.parse_args()
    if args.customers < 1:
        parser.error("Customer count must be positive")
    weights = {"more_than_3": 30000, "1": 15000, "2": 11500, "3": 3500}
    group_sizes = {group: args.customers * weight // 60000 for group, weight in weights.items()}
    remainder_order = sorted(weights, key=lambda group: -(args.customers * weights[group] % 60000))
    for group in remainder_order[:args.customers - sum(group_sizes.values())]:
        group_sizes[group] += 1
    source = ROOT / "data" / "training_subset"
    target = args.output_dir
    records_dir = target / "customer_records"
    records_dir.mkdir(parents=True, exist_ok=True)
    with (source / "customer_profiles.csv").open(encoding="utf-8", newline="") as handle:
        profiles = list(csv.DictReader(handle))
    excluded = set(json.loads(args.exclude_index.read_text(encoding="utf-8"))) if args.exclude_index else set()
    included = set(json.loads(args.include_index.read_text(encoding="utf-8"))) if args.include_index else set()
    if included & excluded:
        raise ValueError("Included and excluded customer sets overlap")
    if not included <= {p["customer_id"] for p in profiles}:
        raise ValueError("Included customers are absent from the source subset")
    rng = random.Random(args.seed)
    selected: set[str] = set(included)
    for group, count in group_sizes.items():
        existing = sum(p["customer_id"] in included and p["loan_count_group"] == group for p in profiles)
        candidates = sorted(p["customer_id"] for p in profiles if p["loan_count_group"] == group and p["customer_id"] not in excluded | included)
        if existing > count or len(candidates) < count - existing:
            raise ValueError(f"Cannot construct group {group} with {count} customers and requested inclusion/exclusion")
        selected.update(rng.sample(candidates, count - existing))
    selected_profiles = {p["customer_id"]: p for p in profiles if p["customer_id"] in selected}
    counts: Counter[str] = Counter()
    histories = defaultdict(list)
    with (source / "loan_appointment_events.csv").open(encoding="utf-8", newline="") as incoming:
        reader = csv.DictReader(incoming)
        with (target / "loan_appointment_events.csv").open("w", encoding="utf-8", newline="") as outgoing:
            writer = csv.DictWriter(outgoing, fieldnames=reader.fieldnames)
            writer.writeheader()
            for row in reader:
                if row["customer_id"] not in selected_profiles:
                    continue
                writer.writerow(row)
                event = dict(row)
                for key in ("previous_loans", "tenure_months", "delay_days"):
                    event[key] = int(row[key]) if row[key] else None
                for key in ("current_loan_amount", "transaction_amount"):
                    event[key] = float(row[key]) if row[key] else None
                histories[row["customer_id"]].append(event)
                counts[row["event_type"]] += 1
    with (target / "customer_profiles.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(profiles[0]))
        writer.writeheader()
        writer.writerows(p for p in profiles if p["customer_id"] in selected)
    index = {}
    total_bytes = 0
    for customer_id, profile in sorted(selected_profiles.items()):
        history = histories[customer_id]
        record = {"customer_id": customer_id, "profile": profile, "history": history}
        path = records_dir / f"{customer_id}.json"
        path.write_text(json.dumps(record, separators=(",", ":")) + "\n", encoding="utf-8")
        size = path.stat().st_size
        total_bytes += size
        index[customer_id] = {"path": f"customer_records/{path.name}", "event_count": len(record["history"])}
    (target / "customer_index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    summary = {
        "seed": args.seed, "customers": len(selected_profiles), "customer_groups": group_sizes,
        "excluded_customers": len(excluded),
        "included_customers": len(included),
        "events": dict(counts), "total_events": sum(counts.values()),
        "record_files_bytes": total_bytes,
        "note": "Full histories retained for selected customers. Index metadata and future history must not be used as historical prediction features.",
    }
    (target / "pilot_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
