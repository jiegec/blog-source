#!/usr/bin/env python3
"""Draw P-D style quotient-digit selection diagrams for SRT division."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D

OUT_DIR = Path(__file__).resolve().parent

RED = "#d62728"


def draw_radix2_z_ranges():
    """Draw the valid actual-z ranges and selection thresholds for radix-2 SRT.

    Axis coordinates are measured in units of 2^mBits.
    """
    b = np.linspace(1.0, 2.0, 301)
    fig, ax = plt.subplots(figsize=(9.4, 5.8), dpi=180, layout="constrained")

    # Actual z = 2s_j lies in [-2B, 2B).
    ax.fill_between(b, 2 * b, 4.15, color="0.90", zorder=0)
    ax.fill_between(b, -4.15, -2 * b, color="0.90", zorder=0)

    # Partition z into disjoint bands according to which digits are valid.
    ax.fill_between(b, -2 * b, -b, color="#a6cee3", alpha=0.70, zorder=1)
    ax.fill_between(b, -b, 0, color="#b2df8a", alpha=0.70, zorder=1)
    ax.fill_between(b, 0, b, color="#fee08b", alpha=0.70, zorder=1)
    ax.fill_between(b, b, 2 * b, color="#fdae6b", alpha=0.70, zorder=1)
    for y in (-2 * b, -b, b, 2 * b):
        ax.plot(b, y, color="0.25", linewidth=1.3, zorder=2)

    # Comparison thresholds on \hat z, shown on the same vertical scale.
    for y in (0, -1):
        ax.axhline(y, color="white", linewidth=4.0, zorder=5)
        ax.axhline(
            y,
            color=RED,
            linewidth=2.2,
            linestyle=(0, (5, 3)),
            zorder=6,
        )

    ax.text(
        1.05, 3.45, "Infeasible\n($z\\geq 2B$)", fontsize=9,
        color="0.35", ha="left", va="center",
    )
    ax.text(
        1.05, -3.45, "Infeasible\n($z\\leq -2B$)", fontsize=9,
        color="0.35", ha="left", va="center",
    )

    for y, label in [
        (-2.05, r"only $q_i=-1$"),
        (-0.62, r"$q_i=-1$ or $0$"),
        (0.62, r"$q_i=0$ or $+1$"),
        (2.05, r"only $q_i=+1$"),
    ]:
        ax.text(
            1.26, y, label, fontsize=10, ha="left", va="center",
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.75},
            zorder=6,
        )
    for y, label in [
        (2.45, "Choose +1"),
        (-0.50, "Choose 0"),
        (-2.45, "Choose -1"),
    ]:
        ax.text(
            1.84, y, label, fontsize=11, fontweight="bold",
            ha="center", va="center", color="#7f0000",
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.85},
            zorder=7,
        )

    w = r"2^{mBits}"
    ax.set_xlim(0.985, 2.01)
    ax.set_ylim(-4.15, 4.15)
    ax.set_xticks([1.0, 1.5, 2.0])
    ax.set_xticklabels([
        rf"$1\times{w}$",
        rf"$\frac{{3}}{{2}}\times{w}$",
        rf"$2\times{w}$",
    ])
    yticks = list(range(-4, 5))
    ax.set_yticks(yticks)
    ax.set_yticklabels([
        r"$0$" if y == 0 else rf"${y}\times{w}$" for y in yticks
    ], fontsize=8.5)
    ax.set_xlabel(r"$B$")
    ax.set_ylabel(r"$z=2s_j$")
    ax.grid(color="0.90", linewidth=0.6, linestyle="--", zorder=0)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title(
        r"Radix-2 SRT: valid quotient digits vs. $B$",
        fontsize=12,
    )

    handles = [
        Line2D(
            [0], [0], color=RED, linewidth=1.8,
            linestyle=(0, (5, 3)),
            label=rf"thresholds on $\hat z$: $0$, $-1\times{w}$",
        ),
    ]
    fig.legend(
        handles=handles,
        loc="outside lower center",
        ncol=1,
        fontsize=9,
        frameon=True,
        handlelength=1.8,
        columnspacing=1.1,
    )
    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-pd-radix2.png")
    plt.close(fig)


if __name__ == "__main__":
    draw_radix2_z_ranges()
