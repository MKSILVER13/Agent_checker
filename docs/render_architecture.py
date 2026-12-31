"""Render the README's cache architecture; the supplied voice workflow PNG is untouched.

Run from the repository root with agent_cache's Python environment.
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from matplotlib.path import Path as PlotPath

OUT = Path(__file__).resolve().parent / "assets"
INK, MUTED, LINE = "#14243b", "#5e718a", "#8a9bb0"
PALETTE = {
    "blue": ("#eef6ff", "#7aa8df", "#1a4b82"),
    "green": ("#eefaf5", "#78bca4", "#175f48"),
    "purple": ("#f2efff", "#a394e2", "#5b4298"),
    "amber": ("#fff8e9", "#dbb66c", "#8a5c17"),
    "slate": ("#f4f7fb", "#bac8d9", "#405671"),
}


def canvas(title, subtitle):
    fig, ax = plt.subplots(figsize=(14, 9.2))
    fig.patch.set_facecolor("white")
    ax.set(xlim=(0, 14), ylim=(0, 9.2))
    ax.axis("off")
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)
    ax.text(0.6, 8.72, title, fontsize=23, weight="bold", color=INK, va="center")
    ax.text(0.6, 8.27, subtitle, fontsize=11.2, color=MUTED, va="center")
    return fig, ax


def panel(ax, x, y, w, h, number, title, tone):
    fill, edge, text = PALETTE[tone]
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.16",
                               facecolor=fill, edgecolor=edge, linewidth=0.9, zorder=0))
    ax.text(x + 0.25, y + h - 0.35, number, fontsize=10, weight="bold", color=text, va="center")
    ax.text(x + 0.78, y + h - 0.35, title, fontsize=11, weight="bold", color=text, va="center")


def card(ax, x, y, w, h, title, detail="", tone="slate", size=12):
    fill, edge, text = PALETTE[tone]
    ax.add_patch(FancyBboxPatch((x, y - 0.04), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                               facecolor="#dfe6ee", edgecolor="none", alpha=0.35, zorder=1))
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12",
                               facecolor="white", edgecolor=edge, linewidth=1.3, zorder=2))
    ax.plot([x + 0.05, x + 0.05], [y + 0.15, y + h - 0.15], color=edge, linewidth=3, zorder=3)
    ax.text(x + w / 2, y + h * (0.65 if detail else 0.5), title, color=text,
            fontsize=size, weight="bold", ha="center", va="center", linespacing=1.25, zorder=4)
    if detail:
        ax.text(x + w / 2, y + h * 0.29, detail, color=MUTED, fontsize=9.7,
                ha="center", va="center", linespacing=1.25, zorder=4)


def route(ax, points, color=LINE, both=False, dashed=False, width=1.6):
    path = PlotPath(points, [PlotPath.MOVETO] + [PlotPath.LINETO] * (len(points) - 1))
    arrow = FancyArrowPatch(path=path, arrowstyle="<->" if both else "-|>", mutation_scale=12,
                            color=color, linewidth=width, linestyle="--" if dashed else "-", zorder=1.5)
    ax.add_patch(arrow)


def note(ax, x, y, text, size=9.4, color=MUTED):
    ax.text(x, y, text, fontsize=size, color=color, ha="center", va="center",
            bbox={"facecolor": "white", "edgecolor": "none", "pad": 2}, zorder=5)


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    for suffix in ("png", "svg"):
        fig.savefig(OUT / f"{name}.{suffix}", dpi=160, facecolor="white")
    plt.close(fig)


def cache():
    fig, ax = canvas("Active Recall · concurrent cache architecture",
                     "Requests keep using the active cache while a worker prepares and validates the next snapshot.")
    panel(ax, 0.6, 5.35, 12.8, 2.4, "01", "FOREGROUND  /  caller thread", "blue")
    card(ax, 1.0, 6.25, 2.4, 0.78, "Proxy request", "Scheduled record lookup", "slate", 12)
    card(ax, 4.1, 6.25, 2.4, 0.78, "Active cache", "FIFO / LRU / LFU", "blue", 12)
    card(ax, 10.25, 6.25, 2.4, 0.78, "Return record", "Retrieval response boundary", "slate", 11.8)
    card(ax, 7.15, 5.62, 2.4, 0.66, "Customer JSON", "Read + admit on miss", "blue", 11.2)
    route(ax, [(3.44, 6.64), (4.06, 6.64)])
    route(ax, [(6.54, 6.64), (10.21, 6.64)])
    note(ax, 8.37, 6.87, "HIT · memory lookup")
    route(ax, [(5.3, 6.2), (5.3, 5.95), (7.1, 5.95)])
    note(ax, 5.82, 5.75, "MISS", 9)
    route(ax, [(9.6, 5.95), (11.45, 5.95), (11.45, 6.2)])

    panel(ax, 0.6, 1.75, 8.0, 2.85, "02", "BACKGROUND  /  separate worker process", "green")
    labels = [("Committed\nprefix", "green"), ("History\nfeatures", "green"),
              ("Demand\nmodel", "purple"), ("Top-K\nheap", "green"), ("Staging\nrecords", "blue")]
    xs = [0.95, 2.5, 4.05, 5.6, 7.15]
    for x, (label, tone) in zip(xs, labels):
        card(ax, x, 2.94, 1.1, 0.86, label, tone=tone, size=10.7)
    for x, right in zip(xs, xs[1:]):
        route(ax, [(x + 1.14, 3.37), (right - 0.04, 3.37)])
    ax.text(4.6, 2.51, "Incremental updates  ·  read-only forecasts  ·  H = 7 / 14 days",
            fontsize=9.5, color=MUTED, ha="center", va="center")
    ax.text(4.6, 2.13, "Only committed history is visible to the builder.",
            fontsize=9.5, color=PALETTE["green"][2], ha="center", va="center")

    panel(ax, 9.0, 1.75, 4.4, 2.85, "03", "PUBLICATION  /  measured lock", "amber")
    card(ax, 9.4, 3.31, 3.6, 0.5, "Catch up intervening writes", tone="amber", size=10.5)
    card(ax, 9.4, 2.61, 3.6, 0.5, "Validate record versions", tone="amber", size=10.5)
    card(ax, 9.4, 1.91, 3.6, 0.5, "Swap active reference", tone="purple", size=10.5)
    route(ax, [(8.3, 3.37), (8.85, 3.37), (8.85, 3.56), (9.35, 3.56)])
    route(ax, [(11.2, 3.26), (11.2, 3.16)])
    route(ax, [(11.2, 2.56), (11.2, 2.46)])
    note(ax, 11.2, 1.48, "Reject invalid snapshot; retain current cache.", 9.0)

    route(ax, [(13.04, 2.16), (13.7, 2.16), (13.7, 7.98), (5.3, 7.98), (5.3, 7.08)],
          color=PALETTE["purple"][1], width=1.8)
    note(ax, 10.65, 7.99, "Publish a ready, version-checked snapshot", color=PALETTE["purple"][2])
    ax.text(7, 4.95, "Foreground commits follow retrieval; a build captures the committed prefix available at submission.",
            fontsize=9.7, color=MUTED, ha="center", va="center")
    ax.text(0.65, 0.82, "LATENCY", fontsize=10, weight="bold", color=INK, va="center")
    ax.text(2, 0.82, "Caller timing includes retrieval, queueing and actual contention.", fontsize=10.2, color=MUTED, va="center")
    ax.text(0.65, 0.43, "RESOURCES", fontsize=10, weight="bold", color=INK, va="center")
    ax.text(2, 0.43, "Background CPU, I/O, staging memory and publication costs are reported separately.", fontsize=10.2, color=MUTED, va="center")
    save(fig, "cache-architecture")


if __name__ == "__main__":
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.fonttype": "path"})
    cache()
