import copy
import csv
import json
import math
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.features import FEATURE_NAMES, build_features, record_as_of


def event(day, kind="loan_debited", delay=2):
    return {"event_date": day, "event_type": kind, "delay_days": delay}


class PointInTimeTests(unittest.TestCase):
    def setUp(self):
        self.record = {
            "customer_id": "example",
            "profile": {"customer_id": "example", "application_date_anchor": "2025-09-01", "declared_income": "90000"},
            "history": [event("2025-01-01", "loan_borrowed", None), event("2025-02-01"), event("2025-03-01", delay=4)],
        }

    def test_future_events_and_profile_changes_cannot_change_features(self):
        cutoff = date(2025, 3, 1)
        before = build_features(self.record, cutoff)
        changed = copy.deepcopy(self.record)
        changed["profile"]["declared_income"] = "999999999"
        changed["history"].append(event("2025-03-02", delay=900))
        self.assertEqual(before, build_features(changed, cutoff))
        self.assertEqual(set(before), set(FEATURE_NAMES))

    def test_day_windows_and_payment_gaps(self):
        values = build_features(self.record, date(2025, 3, 1))
        self.assertEqual(values["events_last_7_days"], 1)
        self.assertEqual(values["events_last_30_days"], 2)
        self.assertEqual(values["mean_payment_gap_days"], 28)
        self.assertEqual(values["mean_delay_days"], 3)
        self.assertEqual(values["days_since_last_event"], 0)

    def test_insufficient_history_and_missing_payment_statistics(self):
        self.assertIsNone(build_features(self.record, date(2025, 1, 15)))
        values = build_features(self.record, date(2025, 2, 1))
        self.assertTrue(math.isnan(values["mean_payment_gap_days"]))
        self.assertEqual(values["has_payment_gap_history"], 0)

    def test_historical_cache_does_not_expose_future_profile_or_events(self):
        cached = record_as_of(self.record, date(2025, 2, 1))
        self.assertEqual(cached["profile"], {"customer_id": "example"})
        self.assertEqual(len(cached["history"]), 2)

    @unittest.skipUnless((ROOT / "data/features/pilot_snapshots.csv").exists() and
                         (ROOT / "data/pilot/customer_index.json").exists(), "Local pilot/features are absent")
    def test_real_snapshot_labels_and_features_match_date_filtered_records(self):
        pilot = ROOT / "data" / "pilot"
        index = json.loads((pilot / "customer_index.json").read_text(encoding="utf-8"))
        with (ROOT / "data" / "features" / "pilot_snapshots.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        # Distributed examples include each split and customer/date changes.
        for row in rows[::max(1, len(rows) // 30)]:
            record = json.loads((pilot / index[row["customer_id"]]["path"]).read_text(encoding="utf-8"))
            expected_count = sum(row["snapshot_date"] < e["event_date"] <= row["horizon_end"] for e in record["history"])
            self.assertEqual(int(row["future_event_count"]), expected_count)
            self.assertEqual(int(row["requested_next_7_days"]), int(expected_count > 0))
            truncated = {**record, "history": [e for e in record["history"] if e["event_date"] <= row["snapshot_date"]]}
            values = build_features(truncated, date.fromisoformat(row["snapshot_date"]))
            for name in FEATURE_NAMES:
                if row[name] == "":
                    self.assertTrue(math.isnan(values[name]))
                else:
                    self.assertAlmostEqual(values[name], float(row[name]))
        for earlier, later in (("train", "validation"), ("validation", "test")):
            self.assertLessEqual(max(r["horizon_end"] for r in rows if r["split"] == earlier), min(r["snapshot_date"] for r in rows if r["split"] == later))


if __name__ == "__main__":
    unittest.main()
