"""Versioned active/staging caches and a separate-process Active Recall builder."""
from __future__ import annotations

import csv
import os
import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path
from time import perf_counter, process_time

os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")

from cache_model.incremental import IncrementalFeatureStore
from cache_model.record_cache import CustomerFiles, select_top

def load_events(directory):
    with (Path(directory) / "loan_appointment_events.csv").open(encoding="utf-8", newline="") as handle:
        result = []
        for event in csv.DictReader(handle):
            for name in ("previous_loans", "tenure_months", "delay_days"):
                event[name] = int(event[name]) if event.get(name) else None
            for name in ("current_loan_amount", "transaction_amount"):
                event[name] = float(event[name]) if event.get(name) else None
            result.append(event)
        return result


def victim(entries, frequencies, method):
    if method == "LFU":
        return min(entries, key=lambda cid: frequencies[cid])
    return next(iter(entries))


class SwappableCache:
    def __init__(self, backend, capacity, method, initial_offset=0, recall=False):
        if capacity < 1 or method not in ("FIFO", "LRU", "LFU", "NONE"):
            raise ValueError("Invalid capacity or replacement method")
        self.backend = backend
        self.capacity = capacity
        self.method = method
        self.recall = recall
        self.lock = threading.RLock()
        self.active = OrderedDict()
        self.frequencies = {}
        self.offset = initial_offset
        self.initial_offset = initial_offset
        self.journal = []
        self.last_day = None
        self.hits = 0
        self.misses = 0
        self.foreground_reads = 0
        self.swaps = []

    def warm(self, past_events, today):
        """Replay base-policy metadata using only pre-test requests."""
        if self.method == "NONE":
            return
        ids, frequencies = OrderedDict(), {}
        for event in past_events:
            cid = event["customer_id"]
            if cid in ids:
                frequencies[cid] += 1
                if self.method in ("LRU", "LFU"):
                    ids.move_to_end(cid)
            else:
                if len(ids) == self.capacity:
                    removed = victim(ids, frequencies, self.method)
                    del ids[removed]
                    del frequencies[removed]
                ids[cid] = None
                frequencies[cid] = 1
        self.active = OrderedDict((cid, (self.backend.versions[cid], self.backend.read(cid, today))) for cid in ids)
        self.frequencies = frequencies

    def get(self, cid, today):
        with self.lock:
            entry = self.active.get(cid)
            version = self.backend.versions.get(cid, 0)
            if entry is not None and entry[0] == version:
                self.hits += 1
                self.frequencies[cid] += 1
                if self.method in ("LRU", "LFU"):
                    self.active.move_to_end(cid)
                return entry[1]
            self.misses += 1
        # File I/O is outside the cache lock. Publication remains possible here.
        record = self.backend.read(cid, today)
        self.foreground_reads += 1
        if self.method == "NONE":
            return record
        with self.lock:
            if cid not in self.active and len(self.active) == self.capacity:
                removed = victim(self.active, self.frequencies, self.method)
                del self.active[removed]; del self.frequencies[removed]
            self.active[cid] = (version, record)
            self.frequencies[cid] = 1
            if self.method in ("LRU", "LFU"):
                self.active.move_to_end(cid)
        return record

    def commit(self, event):
        with self.lock:
            cid = event["customer_id"]
            old_version = self.backend.versions.get(cid, 0)
            self.backend.versions[cid] = old_version + 1
            entry = self.active.get(cid)
            if entry is not None:
                if entry[0] != old_version:
                    del self.active[cid]; del self.frequencies[cid]
                else:
                    entry[1]["history"].append(event)
                    self.active[cid] = (old_version + 1, entry[1])
            if self.recall:
                self.journal.append(event)
            self.offset += 1
            self.last_day = event["event_date"]

    def capture(self, scheduled_date):
        with self.lock:
            return self.offset, max(scheduled_date, self.last_day or scheduled_date)

    def publish(self, result):
        """Catch up staging through all committed writes, then publish one reference.

        The lock covers O(K + relevant deltas) reconciliation and pointer swap,
        not scoring/file loading. This critical section is measured, never zeroed.
        """
        staged = result["entries"]
        waiting = perf_counter()
        with self.lock:
            acquired = perf_counter()
            delta_count = 0
            start = result["snapshot_offset"] - self.initial_offset
            if start < 0 or start > len(self.journal):
                raise ValueError("Staging snapshot offset is outside the committed journal")
            for event in self.journal[start:]:
                cid = event["customer_id"]
                if cid in staged:
                    version, record = staged[cid]
                    record["history"].append(event)
                    staged[cid] = (version + 1, record)
                    delta_count += 1
            for cid, (version, record) in staged.items():
                if version != self.backend.versions.get(cid, 0) or len(record["history"]) != version:
                    raise ValueError("Staging cache is stale: publication rejected")
            # Preserve base-policy metadata for retained entries; deterministic
            # order and count=1 for prefetched entries whose first access is future.
            order = [cid for cid in self.active if cid in staged]
            order.extend(sorted(set(staged) - set(order)))
            ready = OrderedDict((cid, staged[cid]) for cid in order)
            frequencies = {cid: self.frequencies.get(cid, 1) for cid in ready}
            old = self.active
            self.active = ready
            self.frequencies = frequencies
            released = perf_counter()
            info = {"lock_wait_ms": (acquired - waiting) * 1000,
                    "critical_section_ms": (released - acquired) * 1000,
                    "catchup_events": delta_count, "records": len(ready),
                    "logical_active_plus_staging_slots": len(old) + len(ready)}
            self.swaps.append(info)
        # Free the old snapshot after leaving the lock; in-flight references live.
        del old
        return info


_MODELS = {}
_DATASETS = {}
_LIVE = {}
_THREADS = None


def worker_initialize(model_directory):
    global _MODELS, _THREADS
    import joblib
    import numpy as np
    from threadpoolctl import threadpool_limits
    _THREADS = threadpool_limits(limits=1)
    _MODELS = {h: joblib.load(Path(model_directory) / f"h{h}.joblib")["model"] for h in (7, 14)}
    for model in _MODELS.values():
        model.predict(np.zeros((1, 14)))


def worker_reset(directory, initial_offset):
    global _LIVE
    started, cpu = perf_counter(), process_time()
    key = str(directory)
    if key not in _DATASETS:
        _DATASETS[key] = load_events(Path(directory))
    events = _DATASETS[key]
    backend = CustomerFiles(Path(directory))
    _LIVE = {}
    store = IncrementalFeatureStore()
    for event in events[:initial_offset]:
        store.apply(event)
        cid = event["customer_id"]
        backend.versions[cid] = backend.versions.get(cid, 0) + 1
    _LIVE = {"store": store, "backend": backend, "events": events, "offset": initial_offset}
    return {"wall_ms": (perf_counter() - started) * 1000,
            "cpu_ms": (process_time() - cpu) * 1000, "history_events": initial_offset}


def worker_build(snapshot_offset, as_of, capacity, horizon):
    import numpy as np
    begin, cpu = perf_counter(), process_time()
    if snapshot_offset < _LIVE["offset"]:
        raise ValueError("Background stream offset went backwards")
    metrics = {}
    phase = perf_counter()
    for event in _LIVE["events"][_LIVE["offset"]:snapshot_offset]:
        _LIVE["store"].apply(event)
        cid = event["customer_id"]
        _LIVE["backend"].versions[cid] = _LIVE["backend"].versions.get(cid, 0) + 1
    _LIVE["offset"] = snapshot_offset
    metrics["feature_maintenance_ms"] = (perf_counter() - phase) * 1000
    phase = perf_counter()
    # Forecast only from the committed prefix. This read-only operation avoids
    # copying the entire feature store and does not advance its ingestion clock.
    ids, vectors = _LIVE["store"].forecast_vectors(date.fromisoformat(as_of))
    X = np.asarray(vectors, dtype=float)
    metrics["feature_snapshot_ms"] = (perf_counter() - phase) * 1000
    phase = perf_counter()
    scores = _MODELS[horizon].predict(X)
    metrics["inference_ms"] = (perf_counter() - phase) * 1000
    phase = perf_counter()
    selected = select_top(scores, ids, min(capacity, len(ids)))
    metrics["heap_selection_ms"] = (perf_counter() - phase) * 1000
    phase = perf_counter()
    backend = _LIVE["backend"]
    entries = {cid: (backend.versions[cid], backend.read(cid, date.fromisoformat(as_of))) for cid in selected}
    metrics["staging_load_ms"] = (perf_counter() - phase) * 1000
    metrics["worker_wall_ms"] = (perf_counter() - begin) * 1000
    metrics["worker_cpu_ms"] = (process_time() - cpu) * 1000
    return {"snapshot_offset": snapshot_offset, "as_of": as_of, "entries": entries,
            "metrics": metrics, "background_file_reads": len(entries),
            "customers_scored": len(ids), "horizon_days": horizon}
