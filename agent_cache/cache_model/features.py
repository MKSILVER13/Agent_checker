from __future__ import annotations

import math
from datetime import date
from statistics import fmean, pstdev
from typing import Any

FEATURE_NAMES = [
    "days_since_last_event", "events_last_7_days", "events_last_30_days",
    "events_last_90_days", "borrowings_last_90_days", "payments_last_90_days",
    "history_length_days", "mean_payment_gap_days", "std_payment_gap_days",
    "mean_delay_days", "std_delay_days", "last_event_was_payment",
    "days_until_expected_payment", "has_payment_gap_history",
]


def observed_events(record: dict[str, Any], as_of: date) -> list[dict[str, Any]]:
    """No history after the inclusive day boundary is exposed to predictors."""
    cutoff = as_of.isoformat()
    return [event for event in record["history"] if event["event_date"] <= cutoff]


def build_features(record: dict[str, Any], as_of: date) -> dict[str, float] | None:
    history = observed_events(record, as_of)
    if not history:
        return None
    dated = [(date.fromisoformat(e["event_date"]), e) for e in history]
    dated.sort(key=lambda pair: pair[0])
    age = (as_of - dated[0][0]).days
    if age < 30:
        return None
    days_ago = [(as_of - day).days for day, _ in dated]
    recent = [event for day, event in dated if 0 <= (as_of - day).days < 90]
    payments = [(day, event) for day, event in dated if event["event_type"] == "loan_debited"]
    payment_dates = sorted({day for day, _ in payments})
    gaps = [(right - left).days for left, right in zip(payment_dates, payment_dates[1:])]
    delays = [float(event["delay_days"]) for _, event in payments if event.get("delay_days") is not None]
    missing = math.nan
    mean_gap = fmean(gaps) if gaps else missing
    values = [
        float(days_ago[-1]),
        float(sum(0 <= days < 7 for days in days_ago)),
        float(sum(0 <= days < 30 for days in days_ago)),
        float(len(recent)),
        float(sum(event["event_type"] == "loan_borrowed" for event in recent)),
        float(sum(event["event_type"] == "loan_debited" for event in recent)),
        float(age), mean_gap, pstdev(gaps) if gaps else missing,
        fmean(delays) if delays else missing, pstdev(delays) if delays else missing,
        float(dated[-1][1]["event_type"] == "loan_debited"),
        mean_gap - (as_of - payment_dates[-1]).days if gaps else missing,
        float(bool(gaps)),
    ]
    return dict(zip(FEATURE_NAMES, values))


def record_as_of(record: dict[str, Any], as_of: date) -> dict[str, Any]:
    """Construct a historical cache value without future history/profile attributes."""
    profile = record["profile"]
    available = as_of.isoformat() >= profile.get("application_date_anchor", "9999-12-31")
    return {
        "customer_id": record["customer_id"],
        "profile": profile if available else {"customer_id": record["customer_id"]},
        "history": observed_events(record, as_of),
    }
