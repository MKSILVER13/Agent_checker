import csv
import json
import math
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.features import FEATURE_NAMES, build_features
from cache_model.incremental import IncrementalFeatureStore
from cache_model.record_cache import CustomerFiles, select_top


def event(cid, day, payment=True, delay=2):
    return {"customer_id": cid, "event_date": day, "event_type": "loan_debited" if payment else "loan_borrowed", "delay_days": delay if payment else None}


class IncrementalTests(unittest.TestCase):
    def test_expiry_without_new_events_and_same_day_payments(self):
        events = [event("a", "2025-01-01", False), event("a", "2025-02-01"), event("a", "2025-02-01", delay=5), event("a", "2025-03-01")]
        store = IncrementalFeatureStore()
        for item in events:
            store.apply(item)
        for today in (date(2025, 3, 1), date(2025, 3, 8), date(2025, 6, 1)):
            ids, values = store.vectors(today)
            expected = build_features({"history": events}, today)
            self.assertEqual(ids, ["a"])
            np.testing.assert_allclose(values[0], [expected[name] for name in FEATURE_NAMES], equal_nan=True, rtol=1e-11, atol=1e-11)

    def test_checkpoint_continuation_and_backward_time_rejection(self):
        store = IncrementalFeatureStore()
        for item in (event("a", "2025-01-01", False), event("a", "2025-02-01")):
            store.apply(item)
        with tempfile.TemporaryDirectory() as folder:
            checkpoint = Path(folder) / "state.json"
            store.save(checkpoint)
            restored = IncrementalFeatureStore.load(checkpoint)
            for candidate in (store, restored):
                candidate.apply(event("a", "2025-03-01"))
            self.assertEqual(store.events_applied, restored.events_applied)
            np.testing.assert_allclose(store.vectors(date(2025, 3, 1))[1], restored.vectors(date(2025, 3, 1))[1], equal_nan=True)
        with self.assertRaises(ValueError):
            store.apply(event("a", "2025-02-28"))

    @unittest.skipUnless((ROOT / "data/features/pilot_snapshots.csv").exists() and
                         (ROOT / "data/pilot/customer_index.json").exists(), "Local pilot/features are absent")
    def test_all_pilot_snapshots_match_existing_offline_features(self):
        # Independent saved batch features are the oracle for 25,919 feature rows.
        pilot = ROOT / "data" / "pilot"
        with (pilot / "loan_appointment_events.csv").open(encoding="utf-8", newline="") as handle:
            events = list(csv.DictReader(handle))
        for item in events:
            item["delay_days"] = int(item["delay_days"]) if item["delay_days"] else None
        with (ROOT / "data" / "features" / "pilot_snapshots.csv").open(encoding="utf-8", newline="") as handle:
            snapshots = list(csv.DictReader(handle))
        grouped = {}
        for row in snapshots:
            grouped.setdefault(row["snapshot_date"], {})[row["customer_id"]] = row
        store = IncrementalFeatureStore()
        cursor = 0
        for today, expected in grouped.items():
            while cursor < len(events) and events[cursor]["event_date"] <= today:
                store.apply(events[cursor]); cursor += 1
            ids, vectors = store.vectors(date.fromisoformat(today))
            forecast_ids, forecast_values = store.forecast_vectors(date.fromisoformat(today))
            self.assertEqual(ids, forecast_ids)
            np.testing.assert_allclose(vectors, forecast_values, equal_nan=True, rtol=1e-10, atol=1e-10)
            self.assertEqual(set(ids), set(expected))
            for cid, actual in zip(ids, vectors):
                target = [float(expected[cid][name]) if expected[cid][name] else math.nan for name in FEATURE_NAMES]
                np.testing.assert_allclose(actual, target, equal_nan=True, rtol=1e-10, atol=1e-10)


class RecordStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.events = [event("a", "2025-01-01", False), event("a", "2025-02-01"), event("a", "2025-03-01")]
        index = {}
        for cid in ("a", "b", "c"):
            history = [{**e, "customer_id": cid} for e in self.events]
            record = {"customer_id": cid, "profile": {"customer_id": cid, "application_date_anchor": "2025-09-01"}, "history": history}
            filename = f"{cid}.json"
            (self.root / filename).write_text(json.dumps(record), encoding="utf-8")
            index[cid] = {"path": filename}
        (self.root / "customer_index.json").write_text(json.dumps(index), encoding="utf-8")
        self.backend = CustomerFiles(self.root, {"a": 1, "b": 1, "c": 1})

    def tearDown(self):
        self.temp.cleanup()

    def test_only_committed_history_is_returned(self):
        first = self.backend.read("a", date(2025, 1, 1))
        self.assertEqual(len(first["history"]), 1)
        self.backend.versions["a"] = 2
        second = self.backend.read("a", date(2025, 2, 1))
        self.assertEqual(len(second["history"]), 2)

    def test_future_records_are_rejected(self):
        today = date(2025, 1, 1)
        self.backend.versions["b"] = 3
        with self.assertRaises(ValueError):
            self.backend.read("b", today)

    def test_heap_matches_exact_sort_with_ties(self):
        ids = ["a", "b", "c", "d"]
        scores = [0.5, 0.9, 0.9, -1]
        self.assertEqual(select_top(scores, ids, 2), ["c", "b"])

    def test_optional_read_profiling_preserves_record_semantics(self):
        today = date(2025, 2, 1)
        expected = self.backend.read("a", today)
        self.backend.profile_reads = True
        actual = self.backend.read("a", today)
        self.assertEqual(expected, actual)
        timing = self.backend.read_timings[0]
        stages = ("open_read_utf8_decode_ms", "json_parse_ms", "committed_prefix_profile_and_validation_ms")
        self.assertAlmostEqual(sum(timing[key] for key in stages), timing["backend_total_ms"])
        self.assertTrue(all(timing[key] >= 0 for key in stages))


if __name__ == "__main__":
    unittest.main()
