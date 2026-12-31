from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sqlite3
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any


DEFAULT_HOME_CREDIT_DIR = Path(r"E:\Docs\personal\starter-kit\data\home-credit")
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[1] / "data" / "processed"
GROUP_SIZES = {"more_than_3": 30_000, "1": 15_000, "2": 11_500, "3": 3_500}
SEED = 42
APPLICATION_DATE_ANCHOR = date(2025, 9, 1)
INVALID_DAY_OFFSET = 365243


def valid_day_offset(value: str | None) -> bool:
    try:
        parsed = float(value or "")
        return math.isfinite(parsed) and int(parsed) != INVALID_DAY_OFFSET
    except (ValueError, OverflowError):
        return False


def shifted_date(day_offset: str | int | float) -> date:
    return APPLICATION_DATE_ANCHOR + timedelta(days=int(float(day_offset)))


def previous_month(value: date) -> date:
    year, month = value.year, value.month - 1
    if month == 0:
        year, month = year - 1, 12
    days_in_month = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(value.day, days_in_month))


def load_applications(directory: Path) -> dict[str, dict[str, str]]:
    applications: dict[str, dict[str, str]] = {}
    required = {"SK_ID_CURR", "OCCUPATION_TYPE", "AMT_INCOME_TOTAL", "AMT_CREDIT"}
    for filename in ("application_train.csv", "application_test.csv"):
        path = directory / filename
        if not path.exists():
            raise FileNotFoundError(f"Required source table is missing: {path}")
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{filename} is missing columns: {sorted(missing)}")
            for row in reader:
                applications[row["SK_ID_CURR"]] = {
                    "occupation_type": row.get("OCCUPATION_TYPE") or "Unknown",
                    "declared_income": row.get("AMT_INCOME_TOTAL") or "",
                    "loan_amount": row.get("AMT_CREDIT") or "",
                }
    return applications


def load_payment_loan_ids(
    installments_path: Path, customer_ids: set[str]
) -> tuple[dict[str, set[str]], dict[str, int]]:
    """Count distinct loans with actual installment records for each source customer."""
    loans: dict[str, set[str]] = {}
    earliest_payment_offset: dict[str, int] = {}
    with installments_path.open("r", encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            customer_id = row.get("SK_ID_CURR", "")
            previous_id = row.get("SK_ID_PREV", "")
            if customer_id in customer_ids and previous_id:
                loans.setdefault(customer_id, set()).add(previous_id)
                payment_offset = row.get("DAYS_ENTRY_PAYMENT", "")
                if valid_day_offset(payment_offset):
                    offset = int(float(payment_offset))
                    old_offset = earliest_payment_offset.get(previous_id)
                    if old_offset is None or offset < old_offset:
                        earliest_payment_offset[previous_id] = offset
    return loans, earliest_payment_offset


def select_customers(
    applications: dict[str, dict[str, str]], payment_loans: dict[str, set[str]]
) -> list[tuple[str, str, int]]:
    buckets: dict[str, list[str]] = {key: [] for key in GROUP_SIZES}
    for source_id in applications:
        count = len(payment_loans.get(source_id, set()))
        bucket = "more_than_3" if count > 3 else str(count)
        if bucket in buckets:
            buckets[bucket].append(source_id)

    rng = random.Random(SEED)
    selected: list[tuple[str, str, int]] = []
    for bucket, required in GROUP_SIZES.items():
        eligible = sorted(buckets[bucket], key=int)
        if len(eligible) < required:
            raise ValueError(
                f"Need {required:,} customers in group {bucket}; found {len(eligible):,}."
            )
        for source_id in sorted(rng.sample(eligible, required), key=int):
            selected.append((source_id, bucket, len(payment_loans[source_id])))
    return selected


def borrow_date_from_row(row: dict[str, str]) -> tuple[date, str] | None:
    drawing = row.get("DAYS_FIRST_DRAWING", "")
    if valid_day_offset(drawing):
        return shifted_date(drawing), "first_drawing"
    first_due = row.get("DAYS_FIRST_DUE", "")
    if valid_day_offset(first_due):
        return previous_month(shifted_date(first_due)), "first_due_minus_one_month"
    decision = row.get("DAYS_DECISION", "")
    if valid_day_offset(decision):
        return shifted_date(decision), "decision_date_fallback"
    return None


def filter_to_usable_payment_loans(
    previous_path: Path,
    payment_loans: dict[str, set[str]],
    earliest_payment_offset: dict[str, int],
) -> dict[str, set[str]]:
    """Keep installment-backed loans with a usable principal and borrowing date."""
    usable: dict[str, set[str]] = {}
    with previous_path.open("r", encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            customer_id = row.get("SK_ID_CURR", "")
            previous_id = row.get("SK_ID_PREV", "")
            if previous_id not in payment_loans.get(customer_id, set()):
                continue
            try:
                principal = float(row.get("AMT_CREDIT") or 0)
            except ValueError:
                continue
            if principal <= 0:
                continue
            if borrow_date_from_row(row) is None and previous_id not in earliest_payment_offset:
                continue
            usable.setdefault(customer_id, set()).add(previous_id)
    return usable


def load_selected_loan_details(
    previous_path: Path,
    selected_source_ids: set[str],
    payment_loans: dict[str, set[str]],
    earliest_payment_offset: dict[str, int],
) -> tuple[dict[str, dict[str, Any]], Counter[str]]:
    loans: dict[str, dict[str, Any]] = {}
    date_sources: Counter[str] = Counter()
    with previous_path.open("r", encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            source_customer_id = row.get("SK_ID_CURR", "")
            previous_id = row.get("SK_ID_PREV", "")
            if (
                source_customer_id not in selected_source_ids
                or previous_id not in payment_loans.get(source_customer_id, set())
            ):
                continue
            try:
                principal = float(row.get("AMT_CREDIT") or 0)
            except ValueError:
                continue
            if principal <= 0:
                continue
            borrow_date_info = borrow_date_from_row(row)
            first_payment_offset = earliest_payment_offset.get(previous_id)
            if first_payment_offset is not None:
                inferred_payment_borrow = (
                    previous_month(shifted_date(first_payment_offset)),
                    "first_payment_minus_one_month",
                )
                if borrow_date_info is None or borrow_date_info[0] >= shifted_date(first_payment_offset):
                    borrow_date_info = inferred_payment_borrow
            if borrow_date_info is None:
                continue
            try:
                tenure: int | str = int(float(row.get("CNT_PAYMENT") or 0))
            except (ValueError, OverflowError):
                tenure = ""
            borrow_date, date_source = borrow_date_info
            date_sources[date_source] += 1
            loans[previous_id] = {
                "source_customer_id": source_customer_id,
                "source_previous_id": previous_id,
                "borrow_date": borrow_date.isoformat(),
                "principal": principal,
                "tenure_months": tenure,
            }
    return loans, date_sources


def build_event_file(
    installments_path: Path,
    loans: dict[str, dict[str, Any]],
    source_to_customer: dict[str, str],
    output_path: Path,
) -> dict[str, int]:
    db_path = output_path.with_suffix(".build.sqlite")
    db_path.unlink(missing_ok=True)
    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE events (customer_id TEXT, source_previous_id TEXT, event_date TEXT, "
        "event_order INTEGER, transaction_amount REAL, delay_days INTEGER, tenure_months INTEGER)"
    )
    connection.executemany(
        "INSERT INTO events VALUES (?, ?, ?, 0, ?, NULL, ?)",
        [
            (
                source_to_customer[loan["source_customer_id"]],
                previous_id,
                loan["borrow_date"],
                loan["principal"],
                loan["tenure_months"] if isinstance(loan["tenure_months"], int) else None,
            )
            for previous_id, loan in loans.items()
        ],
    )
    connection.commit()

    matched_payment_rows = 0
    skipped_payment_rows = 0
    with installments_path.open("r", encoding="utf-8-sig", newline="") as source:
        batch: list[tuple[Any, ...]] = []
        for row in csv.DictReader(source):
            previous_id = row.get("SK_ID_PREV", "")
            loan = loans.get(previous_id)
            if loan is None:
                continue
            if not valid_day_offset(row.get("DAYS_ENTRY_PAYMENT", "")):
                skipped_payment_rows += 1
                continue
            try:
                payment_amount = float(row.get("AMT_PAYMENT") or 0)
                actual_offset = int(float(row["DAYS_ENTRY_PAYMENT"]))
            except (ValueError, OverflowError, KeyError):
                skipped_payment_rows += 1
                continue
            if payment_amount <= 0:
                skipped_payment_rows += 1
                continue
            due_offset = row.get("DAYS_INSTALMENT", "")
            delay: int | None = None
            if valid_day_offset(due_offset):
                delay = actual_offset - int(float(due_offset))
            batch.append(
                (
                    source_to_customer[loan["source_customer_id"]],
                    previous_id,
                    shifted_date(actual_offset).isoformat(),
                    1,
                    payment_amount,
                    delay,
                    loan["tenure_months"] if isinstance(loan["tenure_months"], int) else None,
                )
            )
            matched_payment_rows += 1
            if len(batch) >= 50_000:
                connection.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)", batch)
                connection.commit()
                batch.clear()
        if batch:
            connection.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)", batch)
            connection.commit()

    connection.execute(
        "CREATE INDEX events_date_order ON events(event_date, customer_id, event_order, source_previous_id)"
    )
    borrowed_events = connection.execute(
        "SELECT COUNT(*) FROM events WHERE event_order = 0"
    ).fetchone()[0]
    debited_events = connection.execute(
        "SELECT COUNT(*) FROM events WHERE event_order = 1"
    ).fetchone()[0]

    borrowed_count: Counter[str] = Counter()
    current_amount: Counter[str] = Counter()
    balance_by_loan: dict[str, float] = {}
    loan_alias: dict[str, str] = {}
    loan_sequence: Counter[str] = Counter()
    capped_payments = 0
    payment_before_borrow = 0
    event_number = 0
    with output_path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(
            target,
            fieldnames=[
                "event_id",
                "customer_id",
                "event_date",
                "event_type",
                "previous_loans",
                "current_loan_amount",
                "tenure_months",
                "loan_id",
                "transaction_amount",
                "delay_days",
            ],
        )
        writer.writeheader()
        cursor = connection.execute(
            "SELECT customer_id, source_previous_id, event_date, event_order, "
            "transaction_amount, delay_days, tenure_months FROM events "
            "ORDER BY event_date, customer_id, event_order, source_previous_id, rowid"
        )
        for customer_id, previous_id, event_date, event_order, amount, delay_days, tenure in cursor:
            if event_order == 0:
                previous_loans = borrowed_count[customer_id]
                borrowed_count[customer_id] += 1
                balance_by_loan[previous_id] = amount
                current_amount[customer_id] += amount
                loan_sequence[customer_id] += 1
                loan_alias[previous_id] = f"{customer_id}_loan_{loan_sequence[customer_id]:04d}"
                event_type = "loan_borrowed"
            else:
                previous_loans = borrowed_count[customer_id]
                remaining = balance_by_loan.get(previous_id)
                if remaining is None:
                    payment_before_borrow += 1
                    continue
                applied_payment = min(amount, remaining)
                if applied_payment < amount:
                    capped_payments += 1
                balance_by_loan[previous_id] = remaining - applied_payment
                current_amount[customer_id] -= applied_payment
                event_type = "loan_debited"

            event_number += 1
            writer.writerow(
                {
                    "event_id": f"event_{event_number:09d}",
                    "customer_id": customer_id,
                    "event_date": event_date,
                    "event_type": event_type,
                    "previous_loans": previous_loans,
                    "current_loan_amount": f"{max(current_amount[customer_id], 0.0):.2f}",
                    "tenure_months": "" if tenure is None else tenure,
                    "loan_id": loan_alias.get(previous_id, ""),
                    "transaction_amount": f"{amount:.2f}",
                    "delay_days": "" if delay_days is None else delay_days,
                }
            )
    connection.close()
    db_path.unlink(missing_ok=True)
    return {
        "loan_borrowed_events": borrowed_events,
        "loan_debited_events": debited_events - payment_before_borrow,
        "matched_actual_payment_rows": matched_payment_rows,
        "skipped_payment_rows": skipped_payment_rows,
        "payment_rows_before_borrow_event": payment_before_borrow,
        "payments_capped_at_remaining_principal": capped_payments,
        "written_event_rows": event_number,
    }


def write_profiles(
    selected: list[tuple[str, str, int]],
    applications: dict[str, dict[str, str]],
    output_path: Path,
) -> tuple[dict[str, str], Counter[str]]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    source_to_customer: dict[str, str] = {}
    group_counts: Counter[str] = Counter()
    with output_path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(
            target,
            fieldnames=[
                "customer_id",
                "occupation_type",
                "declared_income",
                "loan_amount",
                "prior_loan_count",
                "loan_count_group",
                "application_date_anchor",
            ],
        )
        writer.writeheader()
        for index, (source_id, bucket, count) in enumerate(selected, start=1):
            customer_id = f"customer_{index:06d}"
            source_to_customer[source_id] = customer_id
            group_counts[bucket] += 1
            writer.writerow(
                {
                    "customer_id": customer_id,
                    **applications[source_id],
                    "prior_loan_count": count,
                    "loan_count_group": bucket,
                    "application_date_anchor": APPLICATION_DATE_ANCHOR.isoformat(),
                }
            )
    return source_to_customer, group_counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a seeded Home Credit cohort and actual installment event stream."
    )
    parser.add_argument("--home-credit-dir", type=Path, default=DEFAULT_HOME_CREDIT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    applications = load_applications(args.home_credit_dir)
    installments_path = args.home_credit_dir / "installments_payments.csv"
    previous_path = args.home_credit_dir / "previous_application.csv"
    payment_loans, earliest_payment_offset = load_payment_loan_ids(
        installments_path, set(applications)
    )
    usable_payment_loans = filter_to_usable_payment_loans(
        previous_path, payment_loans, earliest_payment_offset
    )
    selected = select_customers(applications, usable_payment_loans)
    selected_source_ids = {item[0] for item in selected}
    selected_payment_loans = {
        source_id: usable_payment_loans[source_id]
        for source_id in selected_source_ids
    }
    expected_previous_ids = set().union(*selected_payment_loans.values())

    # Read loan principal, term, and borrowing date for the selected loans. The borrow date
    # uses first drawing when present, otherwise first due minus one month, then decision date.
    loans, date_sources = load_selected_loan_details(
        previous_path,
        selected_source_ids,
        selected_payment_loans,
        earliest_payment_offset,
    )
    missing_previous_details = expected_previous_ids - loans.keys()
    if missing_previous_details:
        raise ValueError(
            f"{len(missing_previous_details):,} installment-backed loans lack usable previous-application details."
        )

    output_dir = args.output_dir
    profiles_path = output_dir / "customer_profiles.csv"
    events_path = output_dir / "loan_appointment_events.csv"
    source_to_customer, group_counts = write_profiles(selected, applications, profiles_path)
    for loan in loans.values():
        loan["customer_id"] = source_to_customer[loan["source_customer_id"]]
    diagnostics = build_event_file(installments_path, loans, source_to_customer, events_path)

    summary = {
        "source": "Home Credit Default Risk Kaggle competition tables",
        "source_url": "https://www.kaggle.com/c/home-credit-default-risk/data",
        "sampling_seed": SEED,
        "selected_customers": len(selected),
        "selected_groups_by_unique_installment_backed_loans": dict(group_counts),
        "application_date_anchor": APPLICATION_DATE_ANCHOR.isoformat(),
        "date_note": "Home Credit supplies day offsets relative to the current application, not absolute application dates. The anchor translates offsets to sortable calendar dates while preserving relative intervals.",
        "borrow_date_fallback_counts": dict(date_sources),
        "delay_note": "delay_days = actual payment day offset minus scheduled installment day offset; positive means late.",
        "current_loan_amount_note": "Cumulative outstanding principal after each event; actual payments reduce their associated loan balance, capped at remaining principal.",
        "source_customer_ids_exported": False,
        "diagnostics": diagnostics,
        "outputs": [profiles_path.name, events_path.name],
    }
    (output_dir / "dataset_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
