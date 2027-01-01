"""Regenerate docs/figures/*.svg from local benchmark outputs.

Usage: python scripts/figures.py [--reports reports]
Needs matplotlib. The reports directory is local and ignored by Git.
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, ORANGE, AQUA, GRAY = "#257de0", "#f47230", "#00b894", "#b8b8b8"
SIZES = (100, 1000, 5000, 10000, 25000)
INPUTS = [f"bench-{n}.json" for n in SIZES] + [
    "room-90210-600-1500.json",
    "acoustics-1350.json",
    "model16/comparison.csv",
    "model17/off.summary",
    "model17/on.summary",
    "model17/bad.summary",
]


def load(root, name):
    return json.loads((root / name).read_text())


def style(ax, title, xlabel=None, ylabel=None):
    ax.set_title(title, loc="left", fontsize=10)
    ax.set_xlabel(xlabel or "")
    ax.set_ylabel(ylabel or "")
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.8)
    ax.set_axisbelow(True)


def save(fig, out, name):
    fig.tight_layout()
    fig.savefig(out / name, metadata={"Date": None})
    plt.close(fig)


def bars(ax, labels, series, fmt="{:.0f}"):
    width = 0.8 / len(series)
    for i, (name, color, values) in enumerate(series):
        x = [j - 0.4 + width * (i + 0.5) for j in range(len(labels))]
        rects = ax.bar(x, values, width * 0.92, color=color, label=name)
        ax.bar_label(rects, [fmt.format(v) for v in values], fontsize=7, padding=1)
    ax.set_xticks(range(len(labels)), labels)


def accuracy(root, out):
    cases = load(root, "bench-25000.json")["cases"]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4), sharey=True)
    for ax, noise, title in zip(axes, ("clean", "noisy"), ("Clean", "10 dB Gaussian noise")):
        series = []
        for prefix, name, color in (("", "Rarest landmarks", GRAY), ("spread_", "Spread", BLUE)):
            rows = [cases[f"{prefix}{s}s_{noise}"] for s in (3, 5, 10)]
            series.append((name, color, [100 * r["correct_at"]["6"] / r["n"] for r in rows]))
        bars(ax, ["3 s", "5 s", "10 s"], series)
        style(ax, title, "Query length")
        ax.set_ylim(0, 125)
    axes[0].set_ylabel("Correct, % (6-vote floor)")
    axes[0].legend(frameon=False, fontsize=8, ncols=2, loc="upper left")
    save(fig, out, "accuracy.svg")


def scale(root, out):
    runs = [load(root, f"bench-{n}.json") for n in SIZES]
    x = [r["tracks"] for r in runs]
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.2))
    for label, key, color in (("median", "median_ms", BLUE), ("p95", "p95_ms", ORANGE)):
        axes[0].plot(x, [r["cases"]["5s_noisy"][key] for r in runs], "o-", color=color, label=label)
    axes[0].legend(frameon=False, fontsize=8)
    style(axes[0], "Match time, 5 s noisy (ms)", "Indexed recordings")
    axes[1].plot(x, [r["build"]["seconds"] for r in runs], "o-", color=BLUE)
    style(axes[1], "In-memory index build (s)", "Indexed recordings")
    axes[2].plot(x, [r["build"]["rss_mb"] for r in runs], "o-", color=BLUE)
    style(axes[2], "RSS after build (MB)", "Indexed recordings")
    for ax in axes:
        ax.set_ylim(bottom=0)
        ax.set_xticks([0, 10000, 25000], ["0", "10k", "25k"])
    save(fig, out, "scale.svg")


def rejection(root, out):
    cases = load(root, "room-90210-600-1500.json")["cases"]
    votes = [6, 7, 8, 10, 12, 14, 16, 20, 24]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    for case, label, color in (
        ("clean", "clean", BLUE),
        ("echo_10dB", "echo + 10 dB noise", ORANGE),
        ("echo_noise_drift", "echo + noise + drift", AQUA),
    ):
        rows = [cases[case]["dual"][str(v)] for v in votes]
        axes[0].plot(
            votes, [100 * r["correct"] / r["known"] for r in rows], "o-", color=color, label=label
        )
        axes[1].plot(
            votes,
            [100 * r["false_matches"] / r["unknown"] for r in rows],
            "o-",
            color=color,
            label=label,
        )
    style(axes[0], "Known recordings identified, %", "Minimum aligned votes")
    style(axes[1], "Held-out recordings falsely matched, %", "Minimum aligned votes")
    axes[0].set_ylim(0, 105)
    axes[1].set_ylim(bottom=0)
    for ax in axes:
        ax.axvline(12, color=GRAY, linestyle=":", linewidth=1)
        ax.set_xticks([6, 8, 10, 12, 16, 20, 24])
    axes[0].legend(frameon=False, fontsize=8, loc="lower left")
    save(fig, out, "rejection.svg")


def acoustics(root, out):
    cases = load(root, "acoustics-1350.json")["cases"]
    names = {
        "clean": "Clean",
        "echo": "Echo",
        "echo_10dB": "Echo\n+noise",
        "echo_noise_drift": "+drift",
        "clipping": "Clipping",
        "mp3": "MP3",
        "speed": "Speed",
        "pitch": "Pitch",
    }
    fig, ax = plt.subplots(figsize=(9, 3.4))
    series = [
        (label, color, [100 * cases[c][key]["correct"] / cases[c]["known"] for c in names])
        for key, label, color in (("fixed", "Fixed", GRAY), ("adaptive", "Adaptive", BLUE))
    ]
    bars(ax, list(names.values()), series)
    style(ax, "Correct track, % of 200 known five-second clips (held-out validation split)")
    ax.set_ylim(0, 118)
    ax.legend(frameon=False, fontsize=8, ncols=2, loc="upper right")
    save(fig, out, "acoustics.svg")


def outcomes(values):
    first = sum(v == "Rank 1" for v in values)
    lower = sum(v in ("Rank 2", "Rank 3") for v in values)
    return first, lower, values.count("Wrong list"), values.count("No suggestion")


def singing(root, out):
    with open(root / "model16/comparison.csv", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["Singing screen"] == "True"]
    columns = (
        ("Previous version", "Previous"),
        ("Updated retrieval only", "New word\nrules"),
        ("Singing model alone", "Singing\nmodel alone"),
        ("Combined local version", "Combined\nlocal"),
    )
    first = [outcomes([r[c] for r in rows]) for c, _ in columns]
    vocal = []
    for name in ("off", "on", "bad"):
        text = (root / f"model17/{name}.summary").read_text()
        m = re.search(r"^singing (\d+) top1 (\d+) top3 (\d+) wrong (\d+) empty (\d+)", text, re.M)
        if not m:
            sys.exit(f"Could not parse {root / f'model17/{name}.summary'}")
        _, top1, top3, wrong, empty = map(int, m.groups())
        vocal.append((top1, top3 - top1, wrong, empty))
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), gridspec_kw={"width_ratios": [4, 3]})
    for ax, labels, data, title in (
        (axes[0], [x for _, x in columns], first, f"{len(rows)} singing-screened windows"),
        (
            axes[1],
            ["Baseline", "Vocal\nseparation", "Bracket\nsuppression"],
            vocal,
            "Separate test, 18 windows",
        ),
    ):
        series = [
            (name, color, [d[i] for d in data])
            for i, name, color in (
                (0, "Correct first", BLUE),
                (2, "Wrong list", ORANGE),
                (3, "No suggestion", GRAY),
            )
        ]
        bars(ax, labels, series)
        style(ax, title, ylabel="Windows")
        ax.tick_params(axis="x", labelsize=8)
    axes[0].set_ylim(0, 26)
    axes[1].set_ylim(0, 16)
    axes[0].legend(frameon=False, fontsize=8, ncols=3, loc="upper left")
    save(fig, out, "singing.svg")


def main():
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, default=repo / "reports")
    parser.add_argument("--output", type=Path, default=repo / "docs/figures")
    args = parser.parse_args()
    missing = [n for n in INPUTS if not (args.reports / n).is_file()]
    if missing:
        sys.exit(
            f"Missing benchmark outputs under {args.reports}: {', '.join(missing)}\n"
            "See benchmarks/README.md and benchmarks/singing/ to produce them."
        )
    plt.rcParams.update(
        {
            "svg.fonttype": "none",
            "svg.hashsalt": "earprint",
            "font.family": "sans-serif",
            "font.size": 9,
        }
    )
    args.output.mkdir(parents=True, exist_ok=True)
    for figure in (accuracy, scale, rejection, acoustics, singing):
        figure(args.reports, args.output)
    print(f"Wrote 5 figures to {args.output}")


if __name__ == "__main__":
    main()
