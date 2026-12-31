"""Produce the standalone comparison chart, CSV, Markdown and sortable HTML."""
from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from statistics import fmean, median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cache_model.report_io import read_json


def render(report, directory):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    results = report["results"]
    raw = read_json(directory / "raw_runs.json.gz")
    for key, value in results.items():
        means = [run["caller"]["mean_ms"] for run in raw[key]]
        value["caller_median_trial_mean_ms"] = median(means)
        value["caller_trial_mean_range_ms"] = [min(means), max(means)]
        value["mean_queue_and_wakeup_ms"] = fmean(run["mean_queue_and_wakeup_ms"] for run in raw[key])
        value["mean_background_build_elapsed_ms"] = fmean(
            sum(job["ready_ms"] - job["submitted_ms"] for job in run["jobs"])
            for run in raw[key]
        )
        concurrent = [run["caller_during_build"] for run in raw[key] if run["caller_during_build"] is not None]
        value["caller_during_build"] = {
            "mean_ms": fmean(v["mean_ms"] for v in concurrent),
            "p95_ms": fmean(v["p95_ms"] for v in concurrent),
        } if concurrent else None
    # Derived elapsed totals include IPC, unlike worker-only stage durations.
    (directory / "benchmark.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    rows = []
    labels = [config["label"] for config in report["configs"]]
    rate = report.get("request_rate_per_second")
    load_label = f"{rate:g} scheduled requests/second, fixed across methods and cache sizes" if rate else f"{report['day_ms']:g} ms per synthetic day"
    for case in report["cases"]:
        for label in labels:
            value = results[case["name"] + ":" + label]
            config = value["config"]
            base_label = config["method"] if config["recall"] else label
            baseline = results[case["name"] + ":" + base_label]
            improvement = 100 * (baseline["caller"]["mean_ms"] - value["caller"]["mean_ms"]) / baseline["caller"]["mean_ms"]
            rows.append({
                "case": case["name"], "method": label, "customers": case["customers"], "capacity": case["capacity"],
                "requests": value["requests"], "caller_mean_ms": value["caller"]["mean_ms"],
                "caller_p50_ms": value["caller"]["p50_ms"], "caller_p95_ms": value["caller"]["p95_ms"],
                "caller_p99_ms": value["caller"]["p99_ms"], "service_mean_ms": value["service"]["mean_ms"],
                "queue_and_wakeup_mean_ms": value["mean_queue_and_wakeup_ms"],
                "caller_median_trial_mean_ms": value["caller_median_trial_mean_ms"],
                "caller_min_trial_mean_ms": value["caller_trial_mean_range_ms"][0],
                "caller_max_trial_mean_ms": value["caller_trial_mean_range_ms"][1],
                "hit_rate_percent": 100 * value["mean_hit_rate"], "caller_mean_reduction_vs_base_percent": improvement,
                "foreground_file_reads": value["mean_foreground_reads"], "background_file_reads": value["mean_background_reads"],
                "background_cpu_ms": value["mean_background_cpu_ms"],
                "background_build_elapsed_ms": value["mean_background_build_elapsed_ms"],
                "background_worker_wall_ms": value["background_stages_ms"].get("worker_wall_ms", 0),
                "background_startup_cpu_ms": value["mean_background_startup_cpu_ms"],
                "foreground_initialization_ms": value["mean_foreground_initialization_ms"],
                "swap_p95_ms": value["mean_swap_p95_ms"], "late_builds": value["mean_late_ready_builds"],
                "calls_during_build": value["mean_calls_during_build"],
                "caller_mean_during_build_ms": value["caller_during_build"]["mean_ms"] if value["caller_during_build"] else None,
                "swaps": value["mean_swaps"], "logical_peak_record_slots": value["max_logical_active_staging_slots"],
            })
    with (directory / "grand_comparison.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)

    colors = ["#64748b" if not c["recall"] else "#d97706" if c["horizon"] == 7 else "#059669" for c in report["configs"]]
    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})
    figure, axes = plt.subplots(len(report["cases"]), 4, figsize=(23, 4.7 * len(report["cases"]) + 1), squeeze=False)
    columns = [("caller_mean_ms", "Mean caller latency · lower is better", "milliseconds"),
               ("caller_p95_ms", "p95 caller latency · lower is better", "milliseconds"),
               ("hit_rate_percent", "Record cache hit rate · higher is better", "percent"),
               ("background_build_elapsed_ms", "Background build elapsed · separate", "wall milliseconds / replay incl. IPC")]
    for r, case in enumerate(report["cases"]):
        selected = [row for row in rows if row["case"] == case["name"]]
        for c, (metric, title, unit) in enumerate(columns):
            ax = axes[r, c]
            values = [row[metric] for row in selected]
            bars = ax.bar(range(len(labels)), values, color=colors, width=0.75)
            ax.set_xticks(range(len(labels)), labels, rotation=60, ha="right", fontsize=7)
            ax.set_title(f"{case['customers']:,} customers · K={case['capacity']}\n{title}", fontsize=10)
            ax.set_ylabel(unit)
            ax.grid(axis="y", alpha=0.2); ax.set_axisbelow(True)
            if metric == "hit_rate_percent":
                ax.set_ylim(0, 100)
            positive = [v for v in values if v > 0]
            if metric in ("caller_mean_ms", "caller_p95_ms") and positive and max(positive) / min(positive) > 8:
                ax.set_yscale("log")
                ax.set_ylim(min(positive) * 0.65, max(positive) * 2)
                ax.set_ylabel(unit + " (log scale)")
            ax.bar_label(bars, labels=[f"{v:.1f}" for v in values], padding=2, fontsize=6)
            ax.margins(y=0.16)
    figure.suptitle("Replacement methods with and without Active Recall\nActual concurrent local replay: caller latency includes queueing and contention; refresh work is not added to latency", fontsize=17, y=0.995)
    figure.text(0.5, 0.005,
                f"Grey = baseline  |  Amber = AR7 (H=7, refresh every 7 days)  |  Green = AR14 (H=14, refresh every 14 days)\n"
                f"{report['repeats']} repeats · {load_label} · warm filesystem · AR uses extra staging/model/feature memory · proxy loan requests",
                ha="center", fontsize=9)
    figure.tight_layout(rect=(0, 0.04, 1, 0.95))
    figure.savefig(directory / "grand_comparison.png", dpi=170)
    figure.savefig(directory / "grand_comparison.svg")
    plt.close(figure)

    # Show every trial rather than hiding shared-host spikes in one average.
    variation, panels = plt.subplots(len(report["cases"]), 1, figsize=(13, 4 * len(report["cases"])), squeeze=False)
    for index, case in enumerate(report["cases"]):
        ax = panels[index, 0]
        for position, label in enumerate(labels):
            means = [run["caller"]["mean_ms"] for run in raw[case["name"] + ":" + label]]
            ax.plot([position] * len(means), means, "o", color=colors[position], alpha=0.7)
            ax.plot([position - 0.22, position + 0.22], [median(means)] * 2, color="#111827", linewidth=2)
        ax.set_xticks(range(len(labels)), labels, rotation=45, ha="right")
        ax.set_yscale("log")
        ax.set_ylabel("Trial mean caller latency (ms, log)")
        ax.set_title(f"{case['customers']:,} customers · K={case['capacity']} · dots = trials; black line = median trial mean")
        ax.grid(axis="y", alpha=0.2)
    variation.tight_layout()
    variation.savefig(directory / "trial_variability.png", dpi=160)
    plt.close(variation)

    lines = ["# Background Active Recall comparison", "", "Caller latency and background resource costs are separate. These are newly measured concurrent results; previous calculations are archived.", "", f"{report['repeats']} paced replays per configuration; {load_label}; refresh lead = {report['refresh_lead_ms']} ms. AR7 uses H=7 with seven-day refresh; AR14 uses H=14 with fourteen-day refresh. Both model parameters and the chosen configurations are fixed for this exploratory comparison.", "", "![Grand comparison](grand_comparison.png)"]
    for case in report["cases"]:
        lines += ["", f"## {case['customers']:,} customers, {case['capacity']} active cache slots", "", "| Method | Caller mean ms | Median trial mean ms | Trial-mean range ms | p95 ms | p99 ms | Hit rate | BG elapsed ms | BG measured CPU ms | BG reads | Swap p95 ms | Late builds |", "| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in rows:
            if row["case"] == case["name"]:
                lines.append(f"| {row['method']} | {row['caller_mean_ms']:.3f} | {row['caller_median_trial_mean_ms']:.3f} | {row['caller_min_trial_mean_ms']:.3f}–{row['caller_max_trial_mean_ms']:.3f} | {row['caller_p95_ms']:.3f} | {row['caller_p99_ms']:.3f} | {row['hit_rate_percent']:.1f}% | {row['background_build_elapsed_ms']:.1f} | {row['background_cpu_ms']:.1f} | {row['background_file_reads']:.1f} | {row['swap_p95_ms']:.4f} | {row['late_builds']:.1f} |")
    lines += ["", "## Reading these results", "", "Caller latency runs from scheduled arrival to retrieved record, so it includes request backlog, OS wakeup delays, file reads, lock waits and real contention. Service latency starts when get() is entered and is available separately in the CSV. Actual swap critical sections are included only through their effect on concurrent calls; the full background build duration is never added to a caller response.", "", "Background elapsed totals sum submission-to-ready build intervals, including IPC/queueing. Measured CPU covers worker function and publisher thread; executor transport-thread serialization/deserialization CPU is not separately instrumented. Its elapsed time and effect on callers are still measured. Initial prebuilt snapshots count as background work; historical reconstruction and foreground cache warming are separate CSV fields. There is no checkpoint write per refresh: the live feature state can be reconstructed from the authoritative journal after restart.", "", "The 35-day trace is compressed to seconds. File loads take physical time, so builds can miss a compressed deadline; the old cache keeps serving and late readiness is reported. Change --day-ms and --lead-ms to test a different load/lead-time regime. Results average per-run means/percentiles; raw runs retain variability and concurrent-build call subsets. Latency chart panels use a labeled log scale when needed to show widely separated values.", "", "A larger hit rate need not improve p95 if background I/O or CPU causes contention. AR also requires extra memory for staging, incremental features and the model/process. Reported logical record slots do not measure full physical RAM or serialization copies.", "", "Methodology:", ""]
    lines += [f"- {item}" for item in report["methodology"]]
    lines += ["", "Run variability: median trial mean is the median of the separate trial averages, not the p50 of individual requests. The ordinary mean and all raw trials remain reported. Baseline spikes also occur on this shared host; a few repetitions do not establish statistical significance or isolate all background contention from unrelated scheduling/I/O variation.", "", "![Every trial and median trial mean](trial_variability.png)"]
    lines += ["", "Load and implementation limits: arrivals are open-loop and every request is eventually served. If retrieval plus update work exceeds the arrival interval, the queue grows; a very large caller mean can therefore reflect sustained backlog rather than equally slow individual file reads. Service time and queue/wakeup time remain separate in raw trials. Foreground LFU eviction scans the resident entries, O(K) per eviction; only historical LFU warmup uses a heap. These timings compare the current implementations, not the best possible implementation of each replacement policy."]
    (directory / "benchmark.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    headers = list(rows[0])
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    table_rows = []
    for row in rows:
        cells = "".join(f"<td>{value:.4f}</td>" if isinstance(value, float) else f"<td>{html.escape(str(value))}</td>" for value in row.values())
        table_rows.append(f"<tr data-case='{html.escape(row['case'])}'>{cells}</tr>")
    options = "".join(f"<option>{html.escape(c['name'])}</option>" for c in report["cases"])
    page = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Background Active Recall comparisons</title>
<style>body{font:15px system-ui;margin:28px;color:#152334;background:#f5f7fa}h1{font-size:28px}img{width:100%;background:white;border-radius:12px}section{overflow:auto;background:white;padding:12px;border-radius:10px;margin-top:20px}table{border-collapse:collapse;font-size:12px}td,th{padding:9px;border-bottom:1px solid #ddd;white-space:nowrap;text-align:right}th{cursor:pointer;background:#eef2f7;position:sticky;top:0}td:nth-child(1),td:nth-child(2){text-align:left}select{padding:8px}p{max-width:1100px;line-height:1.5}</style>
<h1>Replacement methods + Active Recall</h1><p>Measured caller latency with a separate-process builder and version-safe cache publication. Background work is reported separately. AR7 changes H and cadence to 7 days; AR14 changes both to 14 days. These local synthetic arrivals are not real phone timings. Equal active capacity permits extra AR staging and feature/model memory.</p>
<img src="grand_comparison.png" alt="Caller latency, p95, hit rate and background elapsed-time comparison">
<details><summary>Show every trial and its timing variability</summary><p>Dots are individual trial means; black lines mark their median. The axis is logarithmic. Large baseline spikes also occur; three trials do not establish a statistically reliable latency improvement.</p><img src="trial_variability.png" alt="Individual trial mean latencies and their median"></details>
<p><label>Workload: <select id="filter"><option value="">All workloads</option>OPTIONS</select></label> · Click a column header to sort. Full methodology: <a href="benchmark.md">report</a> · <a href="grand_comparison.csv">CSV</a> · <a href="benchmark.json">JSON</a></p>
<section><table><thead><tr>HEAD</tr></thead><tbody>ROWS</tbody></table></section>
<script>const body=document.querySelector('tbody');document.querySelector('#filter').onchange=e=>{for(const r of body.rows)r.hidden=!!e.target.value&&r.dataset.case!==e.target.value};document.querySelectorAll('th').forEach((h,i)=>h.onclick=()=>{const asc=h.dataset.asc!=='1';h.dataset.asc=asc?'1':'0';const rows=[...body.rows];rows.sort((a,b)=>{let x=a.cells[i].textContent,y=b.cells[i].textContent;let v=x!==''&&y!==''&&!isNaN(x)&&!isNaN(y)?Number(x)-Number(y):x.localeCompare(y);return asc?v:-v});rows.forEach(r=>body.append(r))});</script></html>"""
    page = page.replace("OPTIONS", options).replace("HEAD", head).replace("ROWS", "".join(table_rows))
    (directory / "comparison.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    directory = Path(__file__).resolve().parents[1] / "reports" / "background_recall"
    render(json.loads((directory / "benchmark.json").read_text(encoding="utf-8")), directory)
