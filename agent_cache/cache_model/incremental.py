"""Point-in-time feature state updated by a chronological event stream."""
from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from cache_model.features import FEATURE_NAMES


@dataclass(slots=True)
class Moments:
    count: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def add(self, value: float) -> None:
        self.count += 1
        delta = value - self.mean
        self.mean += delta / self.count
        self.m2 += delta * (value - self.mean)

    def average(self) -> float:
        return self.mean if self.count else math.nan

    def std(self) -> float:
        return math.sqrt(max(0.0, self.m2 / self.count)) if self.count else math.nan


@dataclass(slots=True)
class CustomerState:
    first_day: int
    last_day: int
    version: int = 0
    last_payment_day: int | None = None
    last_was_payment: bool = False
    gaps: Moments = field(default_factory=Moments)
    delays: Moments = field(default_factory=Moments)
    recent_7: deque = field(default_factory=deque)
    recent_30: deque = field(default_factory=deque)
    recent_90: deque = field(default_factory=deque)
    borrowed_90: int = 0
    paid_90: int = 0

    def expire(self, today: int) -> None:
        for days, queue in ((7, self.recent_7), (30, self.recent_30)):
            while queue and queue[0] <= today - days:
                queue.popleft()
        while self.recent_90 and self.recent_90[0][0] <= today - 90:
            _, was_payment = self.recent_90.popleft()
            self.paid_90 -= int(was_payment)
            self.borrowed_90 -= int(not was_payment)


class IncrementalFeatureStore:
    """Contains summaries and <=90-day event metadata, never full customer records.

    Feed each committed event exactly once, in chronological order. Replay after a
    checkpoint must start after its journal offset; ingestion owns deduplication.
    """

    def __init__(self):
        self.states: dict[str, CustomerState] = {}
        self.clock: int | None = None
        self.events_applied = 0

    def apply(self, event: dict) -> None:
        day = date.fromisoformat(event["event_date"]).toordinal()
        if self.clock is not None and day < self.clock:
            raise ValueError("Late/out-of-order event: rebuild state from the event journal")
        self.clock = day
        cid = event["customer_id"]
        state = self.states.get(cid)
        if state is None:
            state = CustomerState(first_day=day, last_day=day)
            self.states[cid] = state
        state.expire(day)
        payment = event["event_type"] == "loan_debited"
        if payment:
            if state.last_payment_day is not None and day > state.last_payment_day:
                state.gaps.add(day - state.last_payment_day)
            state.last_payment_day = day
            if event.get("delay_days") is not None:
                state.delays.add(float(event["delay_days"]))
        state.last_day = day
        state.last_was_payment = payment
        state.version += 1
        state.recent_7.append(day)
        state.recent_30.append(day)
        state.recent_90.append((day, payment))
        state.paid_90 += int(payment)
        state.borrowed_90 += int(not payment)
        self.events_applied += 1

    def vectors(self, as_of: date) -> tuple[list[str], list[list[float]]]:
        day = as_of.toordinal()
        if self.clock is not None and day < self.clock:
            raise ValueError("Cannot query incremental state in the past")
        self.clock = day
        ids, vectors = [], []
        for cid, state in sorted(self.states.items()):
            state.expire(day)
            if day - state.first_day < 30:
                continue
            mean_gap = state.gaps.average()
            values = [
                float(day - state.last_day), float(len(state.recent_7)),
                float(len(state.recent_30)), float(len(state.recent_90)),
                float(state.borrowed_90), float(state.paid_90),
                float(day - state.first_day), mean_gap, state.gaps.std(),
                state.delays.average(), state.delays.std(), float(state.last_was_payment),
                mean_gap - (day - state.last_payment_day) if state.gaps.count else math.nan,
                float(bool(state.gaps.count)),
            ]
            ids.append(cid)
            vectors.append(values)
        return ids, vectors

    def forecast_vectors(self, as_of: date) -> tuple[list[str], list[list[float]]]:
        """Read future-time summaries without copying state or advancing its clock.

        Only known events contribute. The live stream can subsequently ingest
        events earlier than the forecast date without losing window metadata.
        """
        day = as_of.toordinal()
        if self.clock is not None and day < self.clock:
            raise ValueError("Forecast date predates committed state")
        ids, vectors = [], []
        for cid, state in sorted(self.states.items()):
            if day - state.first_day < 30:
                continue
            recent = [payment for event_day, payment in state.recent_90 if event_day > day - 90]
            paid = sum(recent)
            mean_gap = state.gaps.average()
            values = [
                float(day - state.last_day),
                float(sum(event_day > day - 7 for event_day in state.recent_7)),
                float(sum(event_day > day - 30 for event_day in state.recent_30)),
                float(len(recent)), float(len(recent) - paid), float(paid),
                float(day - state.first_day), mean_gap, state.gaps.std(),
                state.delays.average(), state.delays.std(), float(state.last_was_payment),
                mean_gap - (day - state.last_payment_day) if state.gaps.count else math.nan,
                float(bool(state.gaps.count)),
            ]
            ids.append(cid); vectors.append(values)
        return ids, vectors

    def save(self, path: Path) -> None:
        payload = {"schema": 1, "feature_names": FEATURE_NAMES, "clock": self.clock,
                   "events_applied": self.events_applied, "states": {}}
        for cid, state in self.states.items():
            payload["states"][cid] = {
                "first_day": state.first_day, "last_day": state.last_day,
                "version": state.version, "last_payment_day": state.last_payment_day,
                "last_was_payment": state.last_was_payment,
                "gaps": asdict(state.gaps), "delays": asdict(state.delays),
                "recent_7": list(state.recent_7), "recent_30": list(state.recent_30),
                "recent_90": list(state.recent_90),
                "borrowed_90": state.borrowed_90, "paid_90": state.paid_90,
            }
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        temporary.replace(path)

    @classmethod
    def load(cls, path: Path) -> "IncrementalFeatureStore":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["schema"] != 1 or payload["feature_names"] != FEATURE_NAMES:
            raise ValueError("Incompatible feature-store checkpoint")
        store = cls()
        store.clock = payload["clock"]
        store.events_applied = payload["events_applied"]
        for cid, values in payload["states"].items():
            values["gaps"] = Moments(**values["gaps"])
            values["delays"] = Moments(**values["delays"])
            for name in ("recent_7", "recent_30", "recent_90"):
                values[name] = deque(values[name])
            store.states[cid] = CustomerState(**values)
        return store
