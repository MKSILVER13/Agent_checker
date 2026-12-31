"""Versioned customer-file reads and bounded record caches for chronological replay."""
from __future__ import annotations

import heapq
import json
from datetime import date
from pathlib import Path
from time import perf_counter


def select_top(scores, ids, capacity):
    heap = []
    for score, cid in zip(scores, ids):
        item = (float(score), cid)
        if len(heap) < capacity:
            heapq.heappush(heap, item)
        elif item > heap[0]:
            heapq.heapreplace(heap, item)
    return [cid for _, cid in sorted(heap, reverse=True)]


class CustomerFiles:
    """Replay adapter: disk JSON is immutable; only committed event prefixes are visible.

    This does not store complete records in memory. Per-customer versions represent
    the external transaction journal's committed event counts.
    """

    def __init__(self, directory: Path, versions=None, profile_reads=False):
        self.directory = directory
        self.index = json.loads((directory / "customer_index.json").read_text(encoding="utf-8"))
        self.versions = dict(versions or {})
        self.reads = 0
        self.profile_reads = profile_reads
        self.read_timings = []

    def read(self, cid: str, today: date) -> dict:
        start = perf_counter() if self.profile_reads else 0
        raw = (self.directory / self.index[cid]["path"]).read_text(encoding="utf-8")
        after_read = perf_counter() if self.profile_reads else 0
        record = json.loads(raw)
        after_parse = perf_counter() if self.profile_reads else 0
        version = self.versions.get(cid, 0)
        history = record["history"][:version]
        if len(history) != version or any(e["event_date"] > today.isoformat() for e in history):
            raise ValueError("Replay version exposes an uncommitted/future event")
        profile = record["profile"]
        if today.isoformat() < profile["application_date_anchor"]:
            profile = {"customer_id": cid}
        self.reads += 1
        if self.profile_reads:
            after_transform = perf_counter()
            self.read_timings.append({
                "open_read_utf8_decode_ms": (after_read - start) * 1000,
                "json_parse_ms": (after_parse - after_read) * 1000,
                "committed_prefix_profile_and_validation_ms": (after_transform - after_parse) * 1000,
                "backend_total_ms": (after_transform - start) * 1000,
            })
        return {"customer_id": cid, "profile": profile, "history": history}
