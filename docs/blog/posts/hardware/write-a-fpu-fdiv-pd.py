#!/usr/bin/env python3
"""Draw P-D style quotient-digit selection diagrams for SRT division."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT_DIR = Path(__file__).resolve().parent


def draw_radix2_z_ranges():
    """Draw valid actual-z ranges and the estimate-to-digit mapping.

    Axis coordinates are measured in units of 2^mBits.
    """
    b = np.linspace(1.0, 2.0, 301)
    fig, ax = plt.subplots(figsize=(10.0, 5.8), dpi=180, layout="constrained")
    ax_choose = ax.twinx()

    # Actual z = 2s_j lies in [-2B, 2B).
    ax.fill_between(b, 2 * b, 5.15, color="0.90", zorder=0)
    ax.fill_between(b, -5.15, -2 * b, color="0.90", zorder=0)

    # Partition z into disjoint bands according to which digits are valid.
    ax.fill_between(b, -2 * b, -b, color="#a6cee3", alpha=0.70, zorder=1)
    ax.fill_between(b, -b, 0, color="#b2df8a", alpha=0.70, zorder=1)
    ax.fill_between(b, 0, b, color="#fee08b", alpha=0.70, zorder=1)
    ax.fill_between(b, b, 2 * b, color="#fdae6b", alpha=0.70, zorder=1)
    for y in (-2 * b, -b, b, 2 * b):
        ax.plot(b, y, color="0.25", linewidth=1.3, zorder=2)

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

    w = r"2^{mBits}"
    ax.set_xlim(0.985, 2.01)
    ax.set_ylim(-5.15, 5.15)
    ax.set_xticks([1.0, 1.5, 2.0])
    ax.set_xticklabels([
        rf"$1\times{w}$",
        rf"$\frac{{3}}{{2}}\times{w}$",
        rf"$2\times{w}$",
    ])
    yticks = list(range(-5, 6))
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

    # Right-hand lookup axis: every possible value of \hat z and its digit.
    values = list(range(3, -6, -1))
    labels = []
    for value in values:
        if value == 0:
            value_label = "$0$"
        else:
            value_label = rf"${value}\times{w}$"
        if value == -1:
            digit = "$0$"
        elif value < 0:
            digit = "$-1$"
        else:
            digit = "$+1$"
        labels.append(rf"{value_label} $\to$ {digit}")
    ax_choose.set_yticks(values)
    ax_choose.set_yticklabels(labels, fontsize=9.5)
    ax_choose.set_ylim(ax.get_ylim())
    ax_choose.set_ylabel(r"$\hat z\ \to\ \mathrm{Choose}$", fontsize=10)
    ax_choose.spines["top"].set_visible(False)
    ax_choose.spines["left"].set_visible(False)
    ax_choose.tick_params(axis="y", length=3, pad=5)

    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-pd-radix2.png")
    plt.close(fig)


if __name__ == "__main__":
    draw_radix2_z_ranges()
