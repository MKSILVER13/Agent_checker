import copy
import csv
import json
import sys
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.background_refresh import SwappableCache, worker_initialize, worker_reset, worker_build
from scripts.benchmark_background import RefreshController


def event(cid, day, number):
    return {"customer_id": cid, "event_date": day, "event_id": str(number),
            "event_type": "loan_debited", "delay_days": 2}


class FakeBackend:
    def __init__(self):
        self.versions = {"a": 1, "b": 1, "c": 1}
        self.reads = 0

    def read(self, cid, today):
        self.reads += 1
        return {"customer_id": cid, "profile": {}, "history": [{"customer_id": cid}] * self.versions[cid]}


class BackgroundCacheTests(unittest.TestCase):
    def test_stopped_controller_does_not_submit_or_publish_more_work(self):
        cache = SwappableCache(FakeBackend(), 1, "LRU", recall=True)
        class NeverSubmit:
            def submit(self, *args):
                raise AssertionError("Stopped controller submitted work")
        controller = RefreshController(cache, NeverSubmit(), None, 7, 7, 0.01, 0.002)
        controller.stop.set()
        controller._run(0)
        self.assertFalse(cache.swaps)
        self.assertFalse(controller.errors)

    def test_base_methods_admit_misses_and_use_correct_victim(self):
        for method, expected in (("FIFO", {"b", "c"}), ("LRU", {"a", "c"}), ("LFU", {"a", "c"})):
            backend = FakeBackend()
            cache = SwappableCache(backend, 2, method)
            for cid in ("a", "b", "a", "c"):
                cache.get(cid, date(2025, 1, 1))
            self.assertEqual(set(cache.active), expected)
            self.assertEqual(cache.hits, 1)
            self.assertEqual(cache.foreground_reads, 3)

    def test_staging_catches_writes_before_publication(self):
        backend = FakeBackend()
        cache = SwappableCache(backend, 2, "LRU", initial_offset=1, recall=True)
        cache.get("a", date(2025, 1, 1))
        staged = {"a": copy.deepcopy(cache.active["a"])}
        cache.commit(event("a", "2025-01-02", 2))
        swap = cache.publish({"snapshot_offset": 1, "entries": staged})
        self.assertEqual(swap["catchup_events"], 1)
        record = cache.get("a", date(2025, 1, 2))
        self.assertEqual(len(record["history"]), 2)
        self.assertEqual(cache.active["a"][0], backend.versions["a"])

    def test_old_cache_serves_while_builder_is_blocked(self):
        cache = SwappableCache(FakeBackend(), 1, "LRU", recall=True)
        cache.get("a", date(2025, 1, 1))
        gate, entered = threading.Event(), threading.Event()
        def builder():
            entered.set()
            gate.wait(2)
        thread = threading.Thread(target=builder)
        thread.start(); entered.wait(1)
        try:
            self.assertEqual(cache.get("a", date(2025, 1, 1))["customer_id"], "a")
            self.assertFalse(gate.is_set())
            self.assertTrue(thread.is_alive())
        finally:
            gate.set(); thread.join()

    def test_failed_validation_preserves_old_active_cache(self):
        backend = FakeBackend()
        cache = SwappableCache(backend, 1, "LRU", recall=True)
        cache.get("a", date(2025, 1, 1))
        old = cache.active
        staged = {"b": (0, {"customer_id": "b", "history": []})}
        with self.assertRaises(ValueError):
            cache.publish({"snapshot_offset": 0, "entries": staged})
        self.assertIs(cache.active, old)
        self.assertEqual(set(cache.active), {"a"})

    def test_worker_uses_only_committed_prefix_and_keeps_live_clock(self):
        worker_initialize(ROOT / "models" / "priority")
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            events = [event("a", "2025-01-01", 1), event("a", "2025-02-01", 2), event("a", "2025-03-01", 3)]
            (directory / "a.json").write_text(json.dumps({"customer_id": "a", "profile": {"application_date_anchor": "2025-09-01"}, "history": events}))
            (directory / "customer_index.json").write_text(json.dumps({"a": {"path": "a.json"}}))
            with (directory / "loan_appointment_events.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(events[0])); writer.writeheader(); writer.writerows(events)
            worker_reset(str(directory), 1)
            first = worker_build(1, "2025-02-05", 1, 7)
            self.assertEqual(first["entries"]["a"][0], 1)
            self.assertEqual(len(first["entries"]["a"][1]["history"]), 1)
            # New committed event predates the previous forecast date: the live
            # feature store must not have been advanced by snapshot forecasting.
            second = worker_build(2, "2025-02-10", 1, 7)
            self.assertEqual(second["entries"]["a"][0], 2)
            self.assertEqual(len(second["entries"]["a"][1]["history"]), 2)
            worker_reset(str(directory), 1)
            reset_result = worker_build(1, "2025-02-10", 1, 7)
            self.assertEqual(reset_result["entries"]["a"][0], 1)


if __name__ == "__main__":
    unittest.main()
