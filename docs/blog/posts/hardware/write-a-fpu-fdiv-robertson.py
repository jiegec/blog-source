#!/usr/bin/env python3
"""Draw Robertson diagrams for restoring, non-restoring, and SRT division.

The horizontal axis is 2 * s_j and the vertical axis is s_{j+1}.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

OUT_DIR = Path(__file__).resolve().parent

BLUE = "#1f77b4"
ORANGE = "#d95f02"
GREEN = "#2ca02c"
B = 1.0
RADIX4_COLORS = {
    -3: "#08306b",
    -2: "#2171b5",
    -1: "#4292c6",
    0: GREEN,
    1: "#fd8d3c",
    2: "#d94801",
    3: "#a63603",
}


def setup_axes(ax, x_label=r"$2s_j$"):
    ax.axhline(0, color="0.45", linewidth=0.9, zorder=0)
    ax.axvline(0, color="0.45", linewidth=0.9, zorder=0)
    ax.set_xlabel(x_label)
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


def draw_srt_radix4(max_digit,
                    filename="write-a-fpu-fdiv-robertson-srt-radix4.png"):
    """Draw the valid residual ranges for radix-4 SRT division.

    This only shows which quotient digits keep the next residual in range;
    it intentionally leaves out the quotient-digit selection rule.
    """
    radix = 4
    # The convergence bound is aB / (r - 1) for digits in [-a, a].
    bound = max_digit * B / (radix - 1)
    x_limit = radix * bound
    digits = list(range(-max_digit, max_digit + 1))

    fig, ax = plt.subplots(figsize=(9.0, 4.6), dpi=180, layout="constrained")
    setup_axes(ax, x_label=r"$4s_j$")

    # Shade the ranges in which two adjacent quotient digits are both valid.
    for i, q in enumerate(range(-max_digit, max_digit)):
        overlap_lo = (q + 1) * B - bound
        overlap_hi = q * B + bound
        ax.axvspan(
            overlap_lo,
            overlap_hi,
            color="0.82",
            alpha=0.6,
            zorder=0,
            label="overlap" if i == 0 else None,
        )

    for q in digits:
        lo = max(-x_limit, q * B - bound)
        hi = min(x_limit, q * B + bound)
        color = RADIX4_COLORS[q]
        sign = f"{q:+d}" if q else "0"
        ax.plot(
            [lo, hi],
            [lo - q * B, hi - q * B],
            color=color,
            linewidth=2.5,
            label=rf"$q_i={sign}$",
        )
        # Valid residual ranges are left-closed and right-open.
        ax.plot([lo], [lo - q * B], marker="o", markersize=6, color=color)
        ax.plot(
            [hi],
            [hi - q * B],
            marker="o",
            markersize=6,
            markerfacecolor="white",
            markeredgecolor=color,
            markeredgewidth=1.5,
        )

    margin = 0.07 * B
    ax.set_xlim(-x_limit - margin, x_limit + margin)
    ax.set_ylim(-bound - margin, bound + margin)
    if max_digit == 2:
        xticks = [
            -8 / 3, -5 / 3, -4 / 3, -2 / 3, -1 / 3, 0,
            1 / 3, 2 / 3, 4 / 3, 5 / 3, 8 / 3,
        ]
        xticklabels = [
            r"$-\frac{8B}{3}$", r"$-\frac{5B}{3}$", r"$-\frac{4B}{3}$",
            r"$-\frac{2B}{3}$", r"$-\frac{B}{3}$", r"$0$",
            r"$\frac{B}{3}$", r"$\frac{2B}{3}$", r"$\frac{4B}{3}$",
            r"$\frac{5B}{3}$", r"$\frac{8B}{3}$",
        ]
        yticks = [-2 / 3, 0, 2 / 3]
        yticklabels = [r"$-\frac{2B}{3}$", r"$0$", r"$\frac{2B}{3}$"]
    else:
        xticks = list(range(-4, 5))
        xticklabels = [
            "$-4B$", "$-3B$", "$-2B$", "$-B$", "$0$",
            "$B$", "$2B$", "$3B$", "$4B$",
        ]
        yticks = [-1, 0, 1]
        yticklabels = ["$-B$", "$0$", "$B$"]

    ax.set_xticks(xticks)
    ax.set_xticklabels(xticklabels, fontsize=8.5)
    ax.set_yticks(yticks)
    ax.set_yticklabels(yticklabels)
    digit_list = ",".join(str(q) for q in digits)
    ax.set_title(
        r"Radix-4 SRT division: " + rf"$q_i\in\{{{digit_list}\}}$",
        fontsize=12,
    )
    fig.legend(
        loc="outside lower center",
        ncol=len(digits) + 1,
        fontsize=9,
        frameon=True,
        handlelength=1.8,
        columnspacing=0.9,
    )

    fig.savefig(OUT_DIR / filename)
    plt.close(fig)


def draw_srt_radix4_overlay(
    filename="write-a-fpu-fdiv-robertson-srt-radix4-q2-overlay.png",
):
    """Overlay the five-digit radix-4 SRT choices on the full seven-digit set."""
    full_bound = B
    full_limit = 4 * B
    subset_bound = 2 * B / 3
    subset_limit = 4 * subset_bound
    subset_digits = list(range(-2, 3))

    fig, (ax, interval_ax) = plt.subplots(
        2,
        1,
        figsize=(9.0, 5.8),
        dpi=180,
        layout="constrained",
        sharex=True,
        gridspec_kw={"height_ratios": [4.0, 1.15]},
    )
    setup_axes(ax, x_label="")

    # Full {-3, ..., 3} set, kept in the background for comparison.
    for q in range(-3, 4):
        lo = max(-full_limit, q * B - full_bound)
        hi = min(full_limit, q * B + full_bound)
        ax.plot(
            [lo, hi],
            [lo - q * B, hi - q * B],
            color="0.78",
            linewidth=2.1,
            zorder=1,
            label=r"full set: $\{-3,\ldots,3\}$" if q == -3 else None,
        )

    # The smaller subset must stay inside this reduced residual range.
    ax.add_patch(
        Rectangle(
            (-subset_limit, -subset_bound),
            2 * subset_limit,
            2 * subset_bound,
            facecolor="#fee8a8",
            edgecolor="0.35",
            linestyle="--",
            linewidth=1.2,
            alpha=0.55,
            zorder=0.5,
            label="narrowed range",
        )
    )

    # Overlay the {-2, ..., 2} subset.
    for q in subset_digits:
        lo = max(-subset_limit, q * B - subset_bound)
        hi = min(subset_limit, q * B + subset_bound)
        color = RADIX4_COLORS[q]
        sign = f"{q:+d}" if q else "0"
        ax.plot(
            [lo, hi],
            [lo - q * B, hi - q * B],
            color=color,
            linewidth=2.6,
            zorder=3,
            label=rf"$q_i={sign}$",
        )
        ax.plot(
            [lo],
            [lo - q * B],
            marker="o",
            markersize=6,
            color=color,
            zorder=4,
        )
        ax.plot(
            [hi],
            [hi - q * B],
            marker="o",
            markersize=6,
            markerfacecolor="white",
            markeredgecolor=color,
            markeredgewidth=1.5,
            zorder=4,
        )

    margin = 0.07 * B
    ax.set_xlim(-full_limit - margin, full_limit + margin)
    ax.set_ylim(-full_bound - margin, full_bound + margin)
    ax.set_yticks([-1, -2 / 3, 0, 2 / 3, 1])
    ax.set_yticklabels([
        "$-B$", r"$-\frac{2B}{3}$", "$0$", r"$\frac{2B}{3}$", "$B$",
    ])
    ax.tick_params(labelbottom=False)
    ax.set_title(
        r"Radix-4 SRT division: subset $q_i\in\{-2,\ldots,2\}$ over full set",
        fontsize=12,
    )

    # Show each subset digit's allowed interval of 4s_j below the main plot.
    for y, q in zip(range(len(subset_digits) - 1, -1, -1), subset_digits):
        lo = q * B - subset_bound
        hi = q * B + subset_bound
        color = RADIX4_COLORS[q]
        interval_ax.barh(
            y,
            hi - lo,
            left=lo,
            height=0.52,
            color=color,
            alpha=0.9,
            zorder=2,
        )
        interval_ax.plot(
            [lo],
            [y],
            marker="o",
            markersize=5,
            color=color,
            zorder=3,
        )
        interval_ax.plot(
            [hi],
            [y],
            marker="o",
            markersize=5,
            markerfacecolor="white",
            markeredgecolor=color,
            markeredgewidth=1.2,
            zorder=3,
        )

    interval_ax.set_ylim(-0.55, len(subset_digits) - 0.45)
    interval_ax.set_yticks(list(range(len(subset_digits) - 1, -1, -1)))
    interval_ax.set_yticklabels([
        rf"$q_i={q:+d}$" if q else r"$q_i=0$" for q in subset_digits
    ])
    xticks = [
        -8 / 3, -5 / 3, -4 / 3, -2 / 3, -1 / 3, 0,
        1 / 3, 2 / 3, 4 / 3, 5 / 3, 8 / 3,
    ]
    interval_ax.set_xticks(xticks)
    interval_ax.set_xticklabels([
        r"$-\frac{8B}{3}$", r"$-\frac{5B}{3}$", r"$-\frac{4B}{3}$",
        r"$-\frac{2B}{3}$", r"$-\frac{B}{3}$", r"$0$",
        r"$\frac{B}{3}$", r"$\frac{2B}{3}$", r"$\frac{4B}{3}$",
        r"$\frac{5B}{3}$", r"$\frac{8B}{3}$",
    ], fontsize=8.5)
    interval_ax.set_xlabel(r"$4s_j$")
    interval_ax.set_title(
        r"Allowed $4s_j$ ranges for $s_{j+1}\in[-2B/3,2B/3)$",
        fontsize=10,
        loc="left",
        pad=3,
    )
    interval_ax.grid(
        axis="x", color="0.88", linewidth=0.7, linestyle="--", zorder=0
    )
    interval_ax.set_axisbelow(True)
    interval_ax.spines["top"].set_visible(False)
    interval_ax.spines["right"].set_visible(False)
    interval_ax.spines["left"].set_visible(False)
    interval_ax.tick_params(axis="y", length=0)
    fig.legend(
        loc="outside lower center",
        ncol=len(subset_digits) + 2,
        fontsize=9,
        frameon=True,
        handlelength=1.8,
        columnspacing=0.9,
    )

    fig.savefig(OUT_DIR / filename)
    plt.close(fig)


if __name__ == "__main__":
    draw_restoring()
    draw_non_restoring()
    draw_srt()
    draw_srt(False, "write-a-fpu-fdiv-robertson-srt-overlap.png")
    draw_srt_radix4(
        3, "write-a-fpu-fdiv-robertson-srt-radix4-q3.png"
    )
    draw_srt_radix4_overlay()
