"""Measure real concurrent caller latency separately from Active Recall work."""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import threading
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from statistics import fmean
from time import perf_counter, sleep, thread_time
import sys

os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.background_refresh import SwappableCache, load_events, worker_build, worker_initialize, worker_reset
from cache_model.record_cache import CustomerFiles
from cache_model.report_io import write_json

START = date(2025, 7, 28)
END = date(2025, 9, 1)


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * q / 100
    lower = int(index)
    return ordered[lower] + (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]) * (index - lower)


def latency_summary(values):
    return {"mean_ms": fmean(values), "p50_ms": percentile(values, 50),
            "p95_ms": percentile(values, 95), "p99_ms": percentile(values, 99), "max_ms": max(values)}


def wait_until(target, stop=None):
    while True:
        remaining = target - perf_counter()
        if remaining <= 0:
            return True
        if stop is not None:
            if stop.wait(min(remaining, 0.005)):
                return False
        else:
            sleep(min(remaining, 0.005))


class RefreshController:
    def __init__(self, cache, pool, first_job, horizon, cadence, day_seconds, lead_seconds):
        self.cache, self.pool = cache, pool
        self.first_job = first_job
        self.horizon, self.cadence = horizon, cadence
        self.day_seconds, self.lead_seconds = day_seconds, lead_seconds
        self.stop = threading.Event()
        self.jobs = []
        self.errors = []
        self.thread = None

    def start(self, base):
        self.thread = threading.Thread(target=self._run, args=(base,), name="cache-publication", daemon=False)
        self.thread.start()

    def _run(self, base):
        initial = self.first_job
        self.first_job = None
        for number, day_offset in enumerate(range(0, (END - START).days, self.cadence)):
            if self.stop.is_set():
                break
            deadline = base + (day_offset + 0.5) * self.day_seconds
            scheduled_date = (START + timedelta(days=day_offset)).isoformat()
            try:
                if number == 0:
                    result = initial["result"]
                    submitted, ready = initial["submitted"], initial["ready"]
                    initial = None
                    publisher_cpu_start = thread_time()
                else:
                    if not wait_until(deadline - self.lead_seconds, self.stop):
                        break
                    publisher_cpu_start = thread_time()
                    offset, as_of = self.cache.capture(scheduled_date)
                    submitted = perf_counter()
                    future = self.pool.submit(worker_build, offset, as_of, self.cache.capacity, self.horizon)
                    # Waiting happens in the publisher thread, never in get().
                    result = future.result()
                    ready = perf_counter()
                if self.stop.is_set() or not wait_until(deadline, self.stop):
                    # A completed build is still counted even after the trace ends.
                    self.jobs.append({"submitted": submitted, "ready": ready, "metrics": result["metrics"],
                                      "background_file_reads": result["background_file_reads"], "published": False,
                                      "late_ms": max(0.0, (ready - deadline) * 1000)})
                    break
                swap = self.cache.publish(result)
                published = perf_counter()
                self.jobs.append({"submitted": submitted, "ready": ready, "published_at": published,
                                  "metrics": result["metrics"], "background_file_reads": result["background_file_reads"],
                                  "published": True, "swap": swap,
                                  "late_ms": max(0.0, (ready - deadline) * 1000),
                                  "turnaround_ms": (ready - submitted) * 1000,
                                  "publisher_cpu_ms": (thread_time() - publisher_cpu_start) * 1000})
                del result
            except BaseException as error:
                self.errors.append(repr(error))
                break

    def finish(self):
        self.stop.set()
        self.thread.join()
        if self.errors:
            raise RuntimeError("Background refresh failed: " + "; ".join(self.errors))


def request_schedule(requests, day_seconds):
    by_day = defaultdict(list)
    for event in requests:
        by_day[event["event_date"]].append(event)
    result = []
    for day, events in sorted(by_day.items()):
        day_offset = (date.fromisoformat(day) - START).days
        for i, event in enumerate(events):
            # Dates contain no real time of day: a declared synthetic open-loop schedule.
            offset = (day_offset + (i + 1) / (len(events) + 1)) * day_seconds
            result.append((offset, event))
    return result


def run_trial(case, config, events, directory, pool, day_seconds, lead_seconds):
    initial_count = sum(e["event_date"] <= START.isoformat() for e in events)
    past = events[:initial_count]
    requests = [e for e in events if START.isoformat() < e["event_date"] <= END.isoformat()]
    schedule = request_schedule(requests, day_seconds)
    started = perf_counter()
    versions = Counter(e["customer_id"] for e in past)
    backend = CustomerFiles(directory, versions)
    cache = SwappableCache(backend, case["capacity"], config["method"], initial_count, recall=config["recall"])
    cache.warm(past, START)
    foreground_initialization_ms = (perf_counter() - started) * 1000
    controller = None
    reset = {"wall_ms": 0, "cpu_ms": 0}
    worker_roundtrip_ms = 0
    if config["recall"]:
        begin = perf_counter()
        reset = pool.submit(worker_reset, str(directory), initial_count).result()
        worker_roundtrip_ms = (perf_counter() - begin) * 1000
        submitted = perf_counter()
        first = pool.submit(worker_build, initial_count, START.isoformat(), case["capacity"], config["horizon"])
        result = first.result()
        initial = {"result": result, "submitted": submitted, "ready": perf_counter()}
        controller = RefreshController(cache, pool, initial, config["horizon"], config["cadence"], day_seconds, lead_seconds)
        del result, initial, first
    base = perf_counter() + 0.015
    if controller:
        controller.start(base)
    records = []
    commit_ms = 0.0
    for offset, event in schedule:
        arrival = base + offset
        wait_until(arrival)
        service_start = perf_counter()
        hits = cache.hits
        record = cache.get(event["customer_id"], date.fromisoformat(event["event_date"]))
        completed = perf_counter()
        # Caller response boundary is record retrieval, before the transaction write.
        assert len(record["history"]) == backend.versions.get(event["customer_id"], 0)
        commit_start = perf_counter()
        cache.commit(event)
        commit_ms += (perf_counter() - commit_start) * 1000
        records.append({"event_id": event["event_id"], "customer_id": event["customer_id"],
                        "arrival_wall": arrival, "service_wall": service_start,
                        "caller_latency_ms": (completed - arrival) * 1000,
                        "service_latency_ms": (completed - service_start) * 1000,
                        "queue_and_wakeup_ms": max(0.0, (service_start - arrival) * 1000),
                        "hit": int(cache.hits > hits)})
    foreground_end = perf_counter()
    if controller:
        controller.finish()
    jobs = controller.jobs if controller else []
    during = [r["caller_latency_ms"] for r in records if any(j["submitted"] <= r["arrival_wall"] <= j["ready"] for j in jobs)]
    stages = defaultdict(float)
    for job in jobs:
        for key, value in job["metrics"].items():
            stages[key] += value
    # Convert absolute monotonic timestamps to run-relative values before saving.
    for r in records:
        r["arrival_ms"] = (r.pop("arrival_wall") - base) * 1000
        r["service_start_ms"] = (r.pop("service_wall") - base) * 1000
    for j in jobs:
        for key in ("submitted", "ready", "published_at"):
            if key in j:
                j[key + "_ms"] = (j.pop(key) - base) * 1000
    assert cache.hits + cache.misses == len(requests)
    assert cache.foreground_reads == cache.misses
    swaps = [j["swap"]["critical_section_ms"] for j in jobs if j.get("published")]
    bg_cpu = stages.get("worker_cpu_ms", 0) + sum(j.get("publisher_cpu_ms", 0) for j in jobs)
    return {"case": case, "config": config, "requests": len(requests), "hits": cache.hits, "misses": cache.misses,
            "hit_rate": cache.hits / len(requests), "foreground_reads": cache.foreground_reads,
            "caller": latency_summary([r["caller_latency_ms"] for r in records]),
            "service": latency_summary([r["service_latency_ms"] for r in records]),
            "mean_queue_and_wakeup_ms": fmean(r["queue_and_wakeup_ms"] for r in records),
            "caller_during_build": latency_summary(during) if during else None,
            "calls_during_build": len(during), "foreground_commit_ms": commit_ms,
            "foreground_initialization_ms": foreground_initialization_ms,
            "background_startup": reset, "worker_reset_roundtrip_ms": worker_roundtrip_ms,
            "background_cpu_ms": bg_cpu, "background_stages_ms": dict(stages),
            "background_reads": sum(j["background_file_reads"] for j in jobs),
            "refreshes_built": len(jobs), "swaps": len(swaps),
            "late_ready_builds": sum(j["late_ms"] > 0 for j in jobs),
            "swap_p95_ms": percentile(swaps, 95) or 0,
            "max_logical_active_staging_slots": max([len(cache.active)] + [s["logical_active_plus_staging_slots"] for s in cache.swaps]),
            "foreground_replay_ms": (foreground_end - base) * 1000,
            "jobs": jobs, "request_trace": records}


def aggregate(runs):
    first = runs[0]
    # True asynchronous readiness can change cache membership/hits across trials.
    result = {"case": first["case"], "config": first["config"], "requests": first["requests"], "repeats": len(runs)}
    for key in ("hits", "misses", "hit_rate", "background_cpu_ms", "background_reads", "foreground_reads",
                "foreground_initialization_ms", "worker_reset_roundtrip_ms", "refreshes_built", "swaps", "late_ready_builds", "calls_during_build", "foreground_commit_ms"):
        result["mean_" + key] = fmean(r[key] for r in runs)
    for scope in ("caller", "service"):
        result[scope] = {key: fmean(r[scope][key] for r in runs) for key in first[scope]}
    result["caller_mean_run_range_ms"] = [min(r["caller"]["mean_ms"] for r in runs), max(r["caller"]["mean_ms"] for r in runs)]
    result["mean_background_startup_cpu_ms"] = fmean(r["background_startup"]["cpu_ms"] for r in runs)
    result["mean_swap_p95_ms"] = fmean(r["swap_p95_ms"] for r in runs)
    result["max_logical_active_staging_slots"] = max(r["max_logical_active_staging_slots"] for r in runs)
    result["background_stages_ms"] = {key: fmean(r["background_stages_ms"].get(key, 0) for r in runs) for key in first["background_stages_ms"]}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--day-ms", type=float, default=100, help="Synthetic wall-clock milliseconds per calendar day")
    parser.add_argument("--lead-ms", type=float, default=250, help="Physical milliseconds of preparation lead before publication")
    parser.add_argument("--case", choices=("all", "1000_k100", "4000_k100", "4000_k400"), default="all")
    args = parser.parse_args()
    if args.repeats < 1 or args.day_ms <= 0 or (args.lead_ms is not None and args.lead_ms < 0):
        parser.error("Repeat count and day duration must be positive")
    cases = [{"name": "1000_k100", "customers": 1000, "capacity": 100, "folder": "customer_holdout"},
             {"name": "4000_k100", "customers": 4000, "capacity": 100, "folder": "customer_holdout_4000"},
             {"name": "4000_k400", "customers": 4000, "capacity": 400, "folder": "customer_holdout_4000"}]
    if args.case != "all":
        cases = [c for c in cases if c["name"] == args.case]
    configs = [{"label": "No cache", "method": "NONE", "recall": False}]
    for method in ("FIFO", "LRU", "LFU"):
        configs.append({"label": method, "method": method, "recall": False})
        for horizon in (7, 14):
            configs.append({"label": f"{method}+AR{horizon}", "method": method, "recall": True,
                            "horizon": horizon, "cadence": horizon})
    report_dir = ROOT / "reports" / "background_recall"
    report_dir.mkdir(parents=True, exist_ok=True)
    all_runs = defaultdict(list)
    lead_ms = args.lead_ms if args.lead_ms is not None else args.day_ms * 0.4
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=context, initializer=worker_initialize,
                             initargs=(str(ROOT / "models" / "priority"),)) as pool:
        for case in cases:
            directory = ROOT / "data" / case["folder"]
            print(f"Preparing {case['name']}: opening event fixture", flush=True)
            events = load_events(directory)
            print(f"Fixture ready: {len(events):,} historical events", flush=True)
            # Warm all request files equally; each timed cache is warmed only
            # from pre-test history, never from evaluation requests.
            initial_count = sum(e["event_date"] <= START.isoformat() for e in events)
            print(f"Historical prefix: {initial_count:,}; preparing version metadata", flush=True)
            versions = Counter(e["customer_id"] for e in events[:initial_count])
            backend = CustomerFiles(directory, versions)
            evaluation = [e for e in events if START.isoformat() < e["event_date"] <= END.isoformat()]
            print(f"Evaluation requests: {len(evaluation):,}; warming customer files", flush=True)
            ids = {e["customer_id"] for e in evaluation}
            for number, cid in enumerate(sorted(ids), 1):
                backend.read(cid, START)
                if number % 1000 == 0:
                    print(f"Warmed {number:,}/{len(ids):,} customer files", flush=True)
            for repetition in range(args.repeats):
                offset = repetition % len(configs)
                order = configs[offset:] + configs[:offset]
                for config in order:
                    key = case["name"] + ":" + config["label"]
                    print(f"Starting {case['name']} run {repetition + 1}/{args.repeats} {config['label']}", flush=True)
                    trial = run_trial(case, config, events, directory, pool, args.day_ms / 1000, lead_ms / 1000)
                    all_runs[key].append(trial)
                    write_json(report_dir / "raw_runs.json.gz", dict(all_runs))
                    print(f"{case['name']} run {repetition + 1}/{args.repeats} {config['label']}: caller mean={trial['caller']['mean_ms']:.3f} ms p95={trial['caller']['p95_ms']:.3f} ms hit={trial['hit_rate']:.1%} bg_cpu={trial['background_cpu_ms']:.1f} ms swaps={trial['swaps']} late={trial['late_ready_builds']}", flush=True)
                # Partial outputs preserve completed work if a later trial fails.
                write_json(report_dir / "raw_runs.json.gz", dict(all_runs))
    results = {key: aggregate(value) for key, value in all_runs.items()}
    report = {"cases": cases, "configs": configs, "repeats": args.repeats, "day_ms": args.day_ms,
              "refresh_lead_ms": lead_ms, "start": START.isoformat(), "end": END.isoformat(), "results": results,
              "methodology": [
                  "Actual caller thread, separate spawned builder process, and publisher thread run concurrently. No refresh duration is added to caller latency.",
                  "Caller latency is scheduled arrival to record retrieval, including queue/wakeup time, lock waits, file I/O and actual contention. Service latency separately measures get() start to completion. Transaction updates occur after the response boundary and can affect later requests.",
                  "A declared synthetic within-day arrival schedule preserves source order because real call timestamps do not exist. Compressed-day pace is configurable; these are local retrieval microbenchmarks, not telephone round trips.",
                  "All methods warm the active cache using only pre-test requests. Initial AR construction occurs before request arrivals and is counted as background work; its publication still uses the measured swap path. Regular builds start before scheduled noon, and late-ready snapshots publish when ready while the old cache continues serving.",
                  "AR7 means H=7 days with seven-day refresh cadence; AR14 means H=14 with fourteen-day cadence. These are joint configurations, not an isolated horizon experiment. Top-K selection uses the frozen original models, no parameter tuning on evaluation customers.",
                  "Each base method admits real misses. AR periodically replaces its active membership with model-selected records; the base FIFO/LRU/LFU policy operates between swaps. LFU uses resident access counts, reset to one for newly admitted/prefetched entries; ties use oldest access order.",
                  "Builder consumes only the committed event prefix captured at submission. Feature maintenance and read-only forecast extraction, inference, bounded-heap selection, selected-file loads and worker CPU are background costs. Parent turnaround also includes IPC/queueing. Forecast extraction does not advance the ingestion clock. Background feature state is kept in memory and can be reconstructed from the source journal; no per-refresh checkpoint writes are performed.",
                  "Writes arriving during a build are replayed into staging under a measured publication lock, versions are validated, and active reference is swapped. Lock reconciliation is O(K + deltas), not literally zero. Failed validation leaves the old active cache intact.",
                  "Caller file reads and speculative background reads are reported separately. Background startup/history reconstruction and foreground warm initialization are separate from caller latency. Equal active capacity allows extra staging/feature/model/process memory; logical record-slot counts are not physical RAM measurements.",
                  "OS filesystem is warmed equally. Repeated timing runs rotate method order; readiness and hits can vary with scheduling. Percentile summaries average per-trial percentiles. No future-request labels are used by the runtime builder.",
                  "Source loan events are proxy requests with inferred dates and customer-grouped same-day rows. The cohorts and dates have been examined previously; this comparison is exploratory and not independent production evidence.",
              ]}
    (report_dir / "benchmark.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    from scripts.render_background_report import render
    render(report, report_dir)
    print(f"Saved {report_dir}/benchmark.md, grand_comparison.png and comparison.html", flush=True)


if __name__ == "__main__":
    main()
