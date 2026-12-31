"""Render aggregate cache hit rates and absolute gains without replaying requests."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METHODS = ("FIFO", "LRU", "LFU")
VARIANTS = ("", "+AR7", "+AR14")
COLORS = ("#64748b", "#d97706", "#059669")


def load_results(directory):
    with (directory / "grand_comparison.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    cases = list(dict.fromkeys(row["case"] for row in rows))
    indexed = {(row["case"], row["method"]): row for row in rows}
    results = []
    for case in cases:
        for method in METHODS:
            baseline = float(indexed[case, method]["hit_rate_percent"])
            for variant in VARIANTS:
                row = indexed[case, method + variant]
                rate = float(row["hit_rate_percent"])
                if not 0 <= rate <= 100:
                    raise ValueError("Hit rates must be finite percentages in [0,100]")
                results.append({"case": case, "customers": int(row["customers"]),
                                "capacity": int(row["capacity"]), "method": method,
                                "variant": variant or "baseline", "hit_rate_percent": rate,
                                "gain_percentage_points": rate - baseline})
    return cases, results


def render(directory):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cases, rows = load_results(directory)
    metadata_path = directory / "benchmark.json"
    repeats = json.loads(metadata_path.read_text(encoding="utf-8")).get("repeats") if metadata_path.exists() else None
    trial_label = f"means of {repeats} trials" if repeats is not None else "aggregate trial means"
    figure, axes = plt.subplots(1, len(cases), figsize=(5 * len(cases), 4.8), squeeze=False)
    gains, gain_axes = plt.subplots(1, len(cases), figsize=(5 * len(cases), 4.8), squeeze=False, sharey=True)
    deltas = [row["gain_percentage_points"] for row in rows if row["variant"] != "baseline"]
    for panel in gain_axes[0]:
        panel.set_ylim(min(0, min(deltas)) - 2, max(0, max(deltas)) + 5)
    for index, case in enumerate(cases):
        selected = [row for row in rows if row["case"] == case]
        lookup = {(row["method"], row["variant"]): row for row in selected}
        title = f"{selected[0]['customers']:,} customers | {selected[0]['capacity']} cache slots"
        ax, delta_ax = axes[0, index], gain_axes[0, index]
        for variant_index, (variant, color) in enumerate(zip(VARIANTS, COLORS)):
            label = variant.removeprefix("+") or "Baseline"
            values = [lookup[method, variant or "baseline"]["hit_rate_percent"] for method in METHODS]
            bars = ax.bar([i + (variant_index - 1) * 0.25 for i in range(3)], values,
                          width=0.23, color=color, label=label)
            ax.bar_label(bars, fmt="%.1f", padding=3, fontsize=8)
            if variant:
                deltas = [lookup[method, variant]["gain_percentage_points"] for method in METHODS]
                delta_bars = delta_ax.bar([i + (variant_index - 1.5) * 0.32 for i in range(3)],
                                          deltas, width=0.30, color=color, label=label)
                delta_ax.bar_label(delta_bars, labels=[f"{value:+.1f}" for value in deltas], padding=3, fontsize=8)
        for panel in (ax, delta_ax):
            panel.set_title(title, fontsize=11)
            panel.set_xticks(range(3), METHODS)
            panel.grid(axis="y", alpha=0.18)
            panel.set_axisbelow(True)
            panel.spines[["top", "right"]].set_visible(False)
        ax.set_ylim(0, 100)
        ax.set_ylabel("Cache hits / requests (%)")
        delta_ax.axhline(0, color="#475569", linewidth=0.8)
        delta_ax.set_ylabel("Absolute hit-rate gain (percentage points)")
        delta_ax.margins(y=0.25)
    for plot, panel_set, title, filename in (
        (figure, axes, "Cache hit rates with background Active Recall", "cache_hit_rates"),
        (gains, gain_axes, "Hit-rate improvement over each replacement baseline", "cache_hit_improvement"),
    ):
        panel_set[0, -1].legend(frameon=False, fontsize=9)
        plot.suptitle(title, fontsize=15)
        plot.text(0.5, 0.015, f"Local proxy-request benchmark | {trial_label} | AR7/AR14 change both horizon and refresh cadence",
                  ha="center", fontsize=9)
        plot.tight_layout(rect=(0, 0.06, 1, 0.93))
        plot.savefig(directory / (filename + ".png"), dpi=160)
        plot.savefig(directory / (filename + ".svg"))
        plt.close(plot)
    with (directory / "cache_hit_summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", type=Path, default=ROOT / "reports/background_recall")
    render(parser.parse_args().report_dir)
