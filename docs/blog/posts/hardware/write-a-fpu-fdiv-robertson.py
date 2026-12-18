#!/usr/bin/env python3
"""Draw Robertson diagrams for restoring, non-restoring, and SRT division.

The horizontal axis is 2 * s_j and the vertical axis is s_{j+1}.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT_DIR = Path(__file__).resolve().parent

BLUE = "#1f77b4"
ORANGE = "#d95f02"
GREEN = "#2ca02c"
B = 1.0


def setup_axes(ax):
    ax.axhline(0, color="0.45", linewidth=0.9, zorder=0)
    ax.axvline(0, color="0.45", linewidth=0.9, zorder=0)
    ax.set_xlabel(r"$2s_j$")
    ax.set_ylabel(r"$s_{j+1}$")
    ax.grid(color="0.88", linewidth=0.7, linestyle="--", zorder=0)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def draw_restoring():
    fig, ax = plt.subplots(figsize=(8.0, 4.3), dpi=180)
    setup_axes(ax)

    # 2s_j < B: q_j = 0, s_{j+1} = 2s_j
    ax.plot([0, B], [0, B], color=BLUE, linewidth=2.5, label=r"$q_j=0$")
    ax.plot([0], [0], marker="o", markersize=6, color=BLUE)
    # 2s_j >= B: q_j = 1, s_{j+1} = 2s_j - B
    ax.plot([B, 2 * B], [0, B], color=ORANGE, linewidth=2.5, label=r"$q_j=1$")

    # The function jumps at 2s_j = B.
    ax.plot([B], [B], marker="o", markersize=6, markerfacecolor="white",
            markeredgecolor=BLUE, markeredgewidth=1.5)
    ax.plot([B], [0], marker="o", markersize=6, color=ORANGE)
    ax.plot([2 * B], [B], marker="o", markersize=6, markerfacecolor="white",
            markeredgecolor=ORANGE, markeredgewidth=1.5)

    ax.set_xlim(-0.05 * B, 2.05 * B)
    ax.set_ylim(-0.06 * B, 1.08 * B)
    ax.set_xticks([0, B, 2 * B])
    ax.set_xticklabels(["$0$", "$B$", "$2B$"])
    ax.set_yticks([0, B])
    ax.set_yticklabels(["$0$", "$B$"])
    ax.set_title("Restoring division", fontsize=12)
    ax.legend(loc="upper left", framealpha=0.95)

    fig.tight_layout()
    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-robertson-restoring.png")
    plt.close(fig)


def draw_non_restoring():
    fig, ax = plt.subplots(figsize=(8.0, 4.3), dpi=180)
    setup_axes(ax)

    # s_j < 0: q_j = -1, s_{j+1} = 2s_j + B
    ax.plot([-2 * B, 0], [-B, B], color=BLUE, linewidth=2.5, label=r"$q_j=-1$")
    # s_j >= 0: q_j = +1, s_{j+1} = 2s_j - B
    ax.plot([0, 2 * B], [-B, B], color=ORANGE, linewidth=2.5, label=r"$q_j=+1$")

    # The function jumps at s_j = 0.
    ax.plot([0], [B], marker="o", markersize=6, markerfacecolor="white",
            markeredgecolor=BLUE, markeredgewidth=1.5)
    ax.plot([0], [-B], marker="o", markersize=6, color=ORANGE)
    ax.plot([2 * B], [B], marker="o", markersize=6, markerfacecolor="white",
            markeredgecolor=ORANGE, markeredgewidth=1.5)
    ax.plot([-2 * B], [-B], marker="o", markersize=6, color=BLUE)

    ax.set_xlim(-2.05 * B, 2.05 * B)
    ax.set_ylim(-1.08 * B, 1.08 * B)
    ax.set_xticks([-2 * B, -B, 0, B, 2 * B])
    ax.set_xticklabels(["$-2B$", "$-B$", "$0$", "$B$", "$2B$"])
    ax.set_yticks([-B, 0, B])
    ax.set_yticklabels(["$-B$", "$0$", "$B$"])
    ax.set_title("Non-restoring division", fontsize=12)
    ax.legend(loc="upper left", framealpha=0.95)

    fig.tight_layout()
    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-robertson-non-restoring.png")
    plt.close(fig)


def draw_srt_selection(ax, b, threshold):
    """Draw the quotient-digit intervals for the estimate z_hat."""
    xmin = -2.05 * b
    xmax = 2.05 * b
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(0, 1)

    spans = [
        (xmin, -threshold, BLUE, r"$\hat z<-2^{mBits}$", r"$q_j=-1$"),
        (-threshold, 0, GREEN, r"$-2^{mBits}\leq\hat z<0$", r"$q_j=0$"),
        (0, xmax, ORANGE, r"$\hat z\geq0$", r"$q_j=+1$"),
    ]
    for left, right, color, interval, label in spans:
        ax.axvspan(left, right, color=color, alpha=0.14, linewidth=0)
        mid = (left + right) / 2
        ax.text(mid, 0.70, interval, ha="center", va="center", fontsize=8)
        ax.text(mid, 0.27, label, ha="center", va="center", fontsize=10,
                color=color, fontweight="bold")

    ax.axvline(-threshold, color="0.35", linestyle=":", linewidth=1.2)
    ax.axvline(0, color="0.35", linestyle=":", linewidth=1.2)
    ax.set_xticks([-2 * b, -threshold, 0, 2 * b])
    ax.set_xticklabels(["$-2B$", "$-2^{mBits}$", "$0$", "$2B$"])
    ax.set_yticks([])
    ax.set_xlabel(r"$\hat z$", labelpad=2)
    ax.set_title(r"Quotient digit selection by $\hat z$", fontsize=10, loc="left", pad=4)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)


def draw_srt(show_threshold=True,
             filename="write-a-fpu-fdiv-robertson-srt.png"):
    # A representative normalized divisor: 2^mBits <= B < 2^(mBits + 1).
    # Use 2^mBits as the unit, so B is between 1 and 2.
    b = 1.5
    threshold = 1.0
    if show_threshold:
        fig = plt.figure(figsize=(8.0, 5.0), dpi=180, layout="constrained")
        gs = fig.add_gridspec(2, 1, height_ratios=[4.3, 0.75], hspace=0.18)
        ax = fig.add_subplot(gs[0])
        selection_ax = fig.add_subplot(gs[1])
    else:
        fig, ax = plt.subplots(figsize=(8.0, 4.3), dpi=180)
        selection_ax = None
    setup_axes(ax)

    # In these ranges both adjacent quotient digits are valid.
    ax.axvspan(-b, 0, color="0.82", alpha=0.6, zorder=0, label="overlap")
    ax.axvspan(0, b, color="0.82", alpha=0.6, zorder=0)

    if show_threshold:
        # Possible thresholds for a simple digit-selection rule.
        ax.axvline(-threshold, color="0.35", linestyle=":", linewidth=1.2)
        ax.axvline(threshold, color="0.35", linestyle=":", linewidth=1.2)

    # q_j = -1: s_{j+1} = 2s_j + B, valid for -2B <= 2s_j < 0
    ax.plot([-2 * b, 0], [-b, b], color=BLUE, linewidth=2.5,
            label=r"$q_j=-1$")
    # q_j = 0: s_{j+1} = 2s_j, valid for -B <= 2s_j < B
    ax.plot([-b, b], [-b, b], color=GREEN, linewidth=2.5, label=r"$q_j=0$")
    # q_j = +1: s_{j+1} = 2s_j - B, valid for 0 <= 2s_j < 2B
    ax.plot([0, 2 * b], [-b, b], color=ORANGE, linewidth=2.5,
            label=r"$q_j=+1$")

    # The valid ranges are left-closed and right-open.
    for x, y, color in [
        (-2 * b, -b, BLUE),
        (-b, -b, GREEN),
        (0, -b, ORANGE),
    ]:
        ax.plot([x], [y], marker="o", markersize=6, color=color)

    for x, y, color in [
        (0, b, BLUE),
        (b, b, GREEN),
        (2 * b, b, ORANGE),
    ]:
        ax.plot([x], [y], marker="o", markersize=6, markerfacecolor="white",
                markeredgecolor=color, markeredgewidth=1.5)

    ax.set_xlim(-2.05 * b, 2.05 * b)
    ax.set_ylim(-1.08 * b, 1.08 * b)
    if show_threshold:
        ax.set_xticks([-2 * b, -b, -threshold, 0, threshold, b, 2 * b])
        ax.set_xticklabels([
            "$-2B$",
            "$-B$",
            "$-2^{mBits}$",
            "$0$",
            "$2^{mBits}$",
            "$B$",
            "$2B$",
        ])
    else:
        ax.set_xticks([-2 * b, -b, 0, b, 2 * b])
        ax.set_xticklabels(["$-2B$", "$-B$", "$0$", "$B$", "$2B$"])
    ax.set_yticks([-b, 0, b])
    ax.set_yticklabels(["$-B$", "$0$", "$B$"])
    ax.set_title("Radix-2 SRT division", fontsize=12)
    ax.legend(loc="upper left", framealpha=0.95)

    if show_threshold:
        draw_srt_selection(selection_ax, b, threshold)

    if not show_threshold:
        fig.tight_layout()
    fig.savefig(OUT_DIR / filename)
    plt.close(fig)


if __name__ == "__main__":
    draw_restoring()
    draw_non_restoring()
    draw_srt()
    draw_srt(False, "write-a-fpu-fdiv-robertson-srt-overlap.png")
