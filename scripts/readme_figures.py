"""Draw the result figures of README.md from ``assets/readme/results.json``.

    python scripts/readme_figures.py

Every number in the figures is a measured value (``docs/readme-figures.md`` says where
each one comes from). A plot of measured values is drawn by this script and never by an
image model, because a generated picture cannot be trusted to place a point.
Needs matplotlib, which is not a dependency of the app.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "readme"

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#FFFFFF",
        "ink": "#1F2328",
        "muted": "#656D76",
        "grid": "#E6E8EB",
        "blue": "#2F6FDE",
        "green": "#2E9E6B",
        "orange": "#E8833A",
        "purple": "#8B63C7",
        "cheaper_face": "#BFE5D2",
        "bar_fill": "#C9DAF8",
        "suffix": "",
    },
    "dark": {
        "bg": "#0D1117",
        "ink": "#E6EDF3",
        "muted": "#8B949E",
        "grid": "#30363D",
        "blue": "#58A6FF",
        "green": "#3FB950",
        "orange": "#F0883E",
        "purple": "#BC8CFF",
        "cheaper_face": "#1B4721",
        "bar_fill": "#1F3A5F",
        "suffix": "-dark",
    },
}


def _style(plt: Any, theme: dict[str, str]) -> None:
    plt.rcParams.update(
        {
            "font.family": ["Arial", "DejaVu Sans"],
            "font.size": 13,
            "axes.facecolor": theme["bg"],
            "figure.facecolor": theme["bg"],
            "axes.edgecolor": theme["ink"],
            "axes.labelcolor": theme["ink"],
            "axes.linewidth": 1.0,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "xtick.color": theme["ink"],
            "ytick.color": theme["ink"],
            "text.color": theme["ink"],
            "savefig.facecolor": theme["bg"],
        }
    )


def _panel_title(ax: Any, letter: str, title: str) -> None:
    ax.set_title(f"{letter}   {title}", loc="left", fontsize=14.5, fontweight="bold", pad=14)


def _learning_curves(ax: Any, data: dict[str, Any], theme: dict[str, str]) -> None:
    run_colors = {
        "shipped": theme["blue"],
        "limit": theme["green"],
        "floor": theme["orange"],
        "minscore": theme["purple"],
    }
    shipped = data["benchmark"]["shipped_score"]
    ax.axhline(shipped, color=theme["muted"], linewidth=1.2, linestyle=(0, (5, 4)), zorder=1)
    ax.text(
        3.5,
        shipped - 0.007,
        "the assistant as it ships",
        color=theme["muted"],
        fontsize=11.5,
        ha="center",
        va="top",
    )
    for run in data["runs"]:
        color = run_colors[run["key"]]
        rounds = list(range(len(run["score"])))
        ax.plot(
            rounds,
            run["score"],
            color=color,
            linewidth=2.6 if run["key"] == "shipped" else 2.0,
            marker="o",
            markersize=6.5,
            markerfacecolor=theme["bg"],
            markeredgewidth=2.0,
            label=run["label"],
            zorder=3,
        )
        nudge = {"shipped": 0.011, "limit": -0.011}.get(run["key"], 0.0)
        ax.text(
            6.14,
            run["score"][-1] + nudge,
            f"{run['score'][-1]:.3f}",
            color=color,
            fontsize=12,
            fontweight="bold",
            va="center",
        )
    ax.set_xlim(-0.25, 6.9)
    ax.set_ylim(0.56, 0.98)
    ax.set_xticks(range(7))
    ax.set_xlabel("Learning round")
    ax.set_ylabel("Recall accuracy, sealed tasks")
    ax.grid(axis="y", color=theme["grid"], linewidth=1.0)
    ax.set_axisbelow(True)
    ax.legend(
        loc="lower right",
        frameon=False,
        fontsize=11.5,
        handlelength=1.6,
        bbox_to_anchor=(0.985, 0.0),
    )
    _panel_title(ax, "a", "Offline seed benchmark: fault recovery and prompt reduction")


def _claimed_and_measured(ax: Any, data: dict[str, Any], theme: dict[str, str]) -> None:
    ax.axhline(0, color=theme["ink"], linewidth=1.0, zorder=1)
    ax.plot(
        [0, 0.14], [0, 0.14], color=theme["muted"], linewidth=1.2, linestyle=(0, (5, 4)), zorder=1
    )
    ax.text(
        0.128,
        0.139,
        "claimed = measured",
        color=theme["muted"],
        fontsize=11,
        ha="right",
        va="bottom",
        rotation=31,
    )
    kinds = {
        "declined": ("declined", theme["muted"], theme["bg"]),
        "cheaper": ("admitted: as good and cheaper", theme["green"], theme["cheaper_face"]),
        "better": ("admitted: better", theme["green"], theme["green"]),
    }
    counts = dict.fromkeys(kinds, 0)
    for item in data["proposals"]:
        if not item["admitted"]:
            kind = "declined"
        else:
            kind = "better" if item["low"] > 0 else "cheaper"
        counts[kind] += 1
        _, edge, face = kinds[kind]
        ax.errorbar(
            item["practice_gain"],
            item["measured"],
            yerr=[[item["measured"] - item["low"]], [item["high"] - item["measured"]]],
            fmt="o",
            markersize=8.5 if item["admitted"] else 6.5,
            color=edge,
            markerfacecolor=face,
            markeredgewidth=1.8,
            ecolor=edge,
            elinewidth=1.6 if item["admitted"] else 1.0,
            alpha=1.0 if item["admitted"] else 0.75,
            capsize=0,
            zorder=4 if item["admitted"] else 2,
        )
    handles = [
        ax.plot(
            [],
            [],
            "o",
            color=edge,
            markerfacecolor=face,
            markeredgewidth=1.8,
            markersize=8,
            label=f"{label} ({counts[kind]})",
        )[0]
        for kind, (label, edge, face) in kinds.items()
    ]
    ax.legend(
        handles=handles[::-1], loc="upper left", frameon=False, fontsize=11.5, handletextpad=0.3
    )
    ax.set_xlim(-0.006, 0.14)
    ax.set_ylim(-0.125, 0.31)
    ax.set_xlabel("Gain the learner saw on its practice tasks")
    ax.set_ylabel("Gain on tasks it never saw, with range")
    ax.grid(axis="y", color=theme["grid"], linewidth=1.0)
    ax.set_axisbelow(True)
    _panel_title(ax, "b", "A judge decides what stays")


def learning_figure(plt: Any, data: dict[str, Any], theme: dict[str, str]) -> Path:
    fig, (left, right) = plt.subplots(1, 2, figsize=(13.2, 5.4), gridspec_kw={"wspace": 0.27})
    _learning_curves(left, data, theme)
    _claimed_and_measured(right, data, theme)
    out = ASSETS / f"results-learning{theme['suffix']}.png"
    fig.savefig(out, dpi=160, bbox_inches="tight", pad_inches=0.3)
    plt.close(fig)
    return out


def shipping_figure(plt: Any, data: dict[str, Any], theme: dict[str, str]) -> Path:
    pulls = data["pull_requests"]
    weeks = [(datetime.date.fromisoformat(w["week"]), w["merged"]) for w in pulls["weeks"]]
    start = datetime.date(2026, 9, 21)
    shown = [(day, count) for day, count in weeks if day >= start]
    labels = [f"{day.day} {day.strftime('%b')}" for day, _ in shown]
    fig, ax = plt.subplots(figsize=(13.2, 4.2))
    xs = range(len(shown))
    bars = ax.bar(
        xs,
        [count for _, count in shown],
        color=theme["bar_fill"],
        edgecolor=theme["blue"],
        linewidth=1.2,
        width=0.68,
        zorder=2,
    )
    bars[-1].set(facecolor=theme["bg"], hatch="///")
    ax.text(
        len(shown) - 1,
        shown[-1][1] + 44,
        "week not over",
        ha="center",
        va="bottom",
        fontsize=10.5,
        color=theme["muted"],
    )
    for x, (_, count) in zip(xs, shown, strict=True):
        ax.text(
            x, count + 9, str(count), ha="center", va="bottom", fontsize=11.5, color=theme["ink"]
        )
    ax.set_xticks(list(xs))
    ax.set_xticklabels(labels)
    ax.set_xlabel("Week starting")
    ax.set_ylabel("Pull requests merged in the week")
    ax.set_ylim(0, 540)
    ax.grid(axis="y", color=theme["grid"], linewidth=1.0)
    ax.set_axisbelow(True)
    ax.set_title(
        f"{pulls['total']:,} pull requests merged into Dodaios, {pulls['by_the_maintainer']:,} of "
        "them by one person directing coding agents",
        loc="left",
        fontsize=14.5,
        fontweight="bold",
        pad=14,
    )
    out = ASSETS / f"results-shipping{theme['suffix']}.png"
    fig.savefig(out, dpi=160, bbox_inches="tight", pad_inches=0.3)
    plt.close(fig)
    return out


def main() -> int:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    data = json.loads((ASSETS / "results.json").read_text(encoding="utf-8"))
    for theme in THEMES.values():
        _style(plt, theme)
        for path in (learning_figure(plt, data, theme), shipping_figure(plt, data, theme)):
            print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
