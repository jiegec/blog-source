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


def draw_radix4_z_ranges():
    """Draw radix-4 valid digits and the 6-bit rounded-midpoint selector."""
    # Coordinates use the LSB unit 2^mBits for the plot.  For radix-4 we
    # define W = 2^(mBits-1) = 0.5 * 2^mBits; z-hat is a multiple of W.
    b = np.linspace(1.0, 2.0, 301)       # B / 2^mBits
    fig, (ax_valid, ax_choose) = plt.subplots(
        1, 2, figsize=(16.8, 6.8), dpi=180,
        layout="constrained", sharey=False,
    )

    # Left: actual z = 4s_j lies in [-4B, 4B), in units of 2^mBits.
    ax_valid.fill_between(b, 4 * b, 8.15, color="0.90", zorder=0)
    ax_valid.fill_between(b, -10.15, -4 * b, color="0.90", zorder=0)

    valid_bounds = [-4, -3, -2, -1, 0, 1, 2, 3, 4]
    valid_colors = [
        "#4575b4", "#74add1", "#abd9e9", "#e0f3f8",
        "#ffffbf", "#fee090", "#fdae61", "#f46d43",
    ]
    valid_labels = [
        "only $-3$",
        "$-3$ or $-2$",
        "$-2$ or $-1$",
        "$-1$ or $0$",
        "$0$ or $+1$",
        "$+1$ or $+2$",
        "$+2$ or $+3$",
        "only $+3$",
    ]
    for i, label in enumerate(valid_labels):
        low, high = valid_bounds[i], valid_bounds[i + 1]
        ax_valid.fill_between(
            b, low * b, high * b,
            color=valid_colors[i], alpha=0.85, zorder=1,
        )
        ax_valid.text(
            1.27, 0.5 * (low + high) * 1.27, label,
            fontsize=9.5, ha="center", va="center", zorder=4,
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.72},
        )
    for k in range(-4, 5):
        ax_valid.plot(b, k * b, color="0.25", linewidth=1.0, zorder=2)

    # Right: z-hat in units of 2^mBits.  W = 0.5 * 2^mBits, and
    # 0 <= z - z-hat < 2W.  For each quarter of B/W in [2,4) we choose
    # integer thresholds on z-hat that guarantee a correct quotient digit
    # for every B in that quarter.
    ax_choose.fill_between(b, 4 * b, 8.15, color="0.90", zorder=0)
    ax_choose.fill_between(b, -10.15, -4 * b - 1, color="0.90", zorder=0)

    masks = [b <= 1.25, (b >= 1.25) & (b <= 1.5), b >= 1.5]
    # Lower boundary of q=-2,-1,0,1,2,3 in each B range, in units of 2^mBits.
    starts = [
        [-3.0, -2.0, -1.0, 0.5, 1.5, 2.5],
        [-3.5, -2.5, -1.0, 0.5, 2.0, 3.0],
        [-4.5, -3.0, -1.0, 0.5, 2.5, 4.0],
    ]
    colors = ["#4575b4", "#74add1", "#abd9e9", "#ffffbf",
              "#fdae61", "#f46d43", "#d73027"]
    for mask, lows in zip(masks, starts):
        x = b[mask]
        edges = [-4 * x - 1]
        edges += [np.full_like(x, low) for low in lows]
        edges += [4 * x]
        for i, color in enumerate(colors):
            ax_choose.fill_between(x, edges[i], edges[i + 1],
                                   color=color, alpha=0.82, zorder=1)

    # Dark threshold lines: six horizontal runs per B range, connected by
    # vertical steps at the range boundaries.
    for i in range(6):
        previous = None
        for mask, lows in zip(masks, starts):
            x = b[mask]
            ax_choose.plot(x, np.full_like(x, lows[i]),
                           color="0.25", linewidth=1.0, zorder=2)
            if previous is not None:
                ax_choose.plot([x[0], x[0]], [previous, lows[i]],
                               color="0.25", linewidth=1.0, zorder=2)
            previous = lows[i]
    ax_choose.plot(b, 4 * b, color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot(b, -4 * b - 1, color="0.25", linewidth=1.0, zorder=2)

    # Faintly repeat the validity-range boundaries from the left panel.
    for k in range(-4, 5):
        ax_choose.plot(b, k * b, color="0.35", linewidth=0.8, alpha=0.35,
                       zorder=2.5)

    choose_labels = [
        (1.375, -5.0, "-3"), (1.375, -3.0, "-2"),
        (1.375, -1.75, "-1"), (1.375, -0.25, "0"),
        (1.375, 1.25, "1"), (1.375, 2.5, "2"),
        (1.375, 4.25, "3"),
    ]
    for x, y, digit in choose_labels:
        ax_choose.text(
            x, y, rf"Choose ${digit}$", fontsize=9.5, fontweight="bold",
            ha="center", va="center", zorder=4,
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.72},
        )

    ax_valid.text(
        1.04, 6.75, "Infeasible\n($z\\geq 4B$)", fontsize=9,
        color="0.35", ha="left", va="center",
    )
    ax_valid.text(
        1.04, -8.6, "Infeasible\n($z\\leq -4B$)", fontsize=9,
        color="0.35", ha="left", va="center",
    )

    w = r"2^{mBits}"
    for ax in (ax_valid, ax_choose):
        ax.set_xlim(0.985, 2.01)
        ax.set_xticks([1.0, 1.25, 1.5, 1.75, 2.0])
        ax.set_xticklabels([
            rf"$1\times{w}$", rf"$\frac{{5}}{{4}}\times{w}$",
            rf"$\frac{{3}}{{2}}\times{w}$", rf"$\frac{{7}}{{4}}\times{w}$",
            rf"$2\times{w}$",
        ])
        ax.set_xlabel(r"$B$")
        ax.grid(color="0.90", linewidth=0.6, linestyle="--", zorder=0)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
    ax_valid.set_ylim(-10.15, 8.15)
    ax_choose.set_ylim(-10.15, 8.15)
    valid_yticks = list(range(-10, 9))
    ax_valid.set_yticks(valid_yticks)
    ax_valid.set_yticklabels([
        r"$0$" if y == 0 else rf"${y}\times{w}$" for y in valid_yticks
    ], fontsize=8.0)
    ax_valid.spines["right"].set_visible(True)
    ax_valid.tick_params(axis="y", right=True, labelright=True, labelsize=8.0)
    ax_valid.set_ylabel(r"$z=4s_j$")
    ax_valid.set_title("Valid quotient digits", fontsize=11.5)

    # Right vertical scale: z-hat has step W = 0.5 * 2^mBits.
    hat_values = [k / 2 for k in range(-17, 16)]
    hat_labels_left = []
    for value in hat_values:
        if abs(value * 2 % 2) < 1e-9:
            coeff = str(int(value))
        else:
            coeff = f"{value:.1f}"
        hat_labels_left.append(rf"${coeff}\times{w}$")
    ax_choose.set_yticks(hat_values)
    ax_choose.set_yticklabels(hat_labels_left, fontsize=7.2)
    ax_choose.tick_params(axis="y", length=3, pad=2)
    ax_choose.set_ylabel(r"$\hat z$ (estimate)", fontsize=10.5)
    ax_choose.set_title("Choose logic", fontsize=11.5)

    # Every possible z-hat value and all quotient digits it can select as
    # B ranges over [2W, 4W).
    ax_hat = ax_choose.twinx()
    choices = {
        -17: "-3", -16: "-3", -15: "-3", -14: "-3", -13: "-3",
        -12: "-3", -11: "-3", -10: "-3",
        -9: "-3/-2", -8: "-3/-2", -7: "-3/-2",
        -6: "-2/-1", -5: "-2/-1", -4: "-1", -3: "-1",
        -2: "0", -1: "0", 0: "0", 1: "+1", 2: "+1",
        3: "+1/+2", 4: "+1/+2", 5: "+2/+3", 6: "+2/+3",
        7: "+2/+3", 8: "+3", 9: "+3", 10: "+3", 11: "+3",
        12: "+3", 13: "+3", 14: "+3", 15: "+3",
    }
    hat_labels_right = []
    for value in hat_values:
        k = int(round(value * 2))
        choice = choices[k]
        coeff = str(int(value)) if k % 2 == 0 else f"{value:.1f}"
        if "/" in choice:
            choice_tex = f"${choice}$"
        elif choice == "0":
            choice_tex = r"$0$"
        else:
            choice_tex = f"${choice}$"
        hat_labels_right.append(
            rf"${coeff}\times{w}$ $\to$ {choice_tex}"
        )
    ax_hat.set_yticks(hat_values)
    ax_hat.set_yticklabels(hat_labels_right, fontsize=7.2)
    ax_hat.set_ylim(ax_choose.get_ylim())
    ax_hat.set_ylabel(r"$\hat z\ \to\ \mathrm{Choose}$", fontsize=10)
    ax_hat.spines["top"].set_visible(False)
    ax_hat.spines["left"].set_visible(False)
    ax_hat.tick_params(axis="y", length=3, pad=4)

    ax_choose.text(
        1.03, 7.95,
        "Boundary convention:\n"
        "horizontal line $\\rightarrow$ choose the band above\n"
        "$B=\\frac{5}{2}W$ or $3W$ $\\rightarrow$ choose the right-hand segment",
        fontsize=8.0, ha="left", va="top", zorder=5,
        bbox={"facecolor": "white", "edgecolor": "0.6", "alpha": 0.9,
              "boxstyle": "round,pad=0.35"},
    )

    fig.suptitle(
        r"Radix-4 SRT with 6-bit estimate: $W=\frac{1}{2}\cdot2^{mBits}$",
        fontsize=13,
    )
    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-pd-radix4.png")
    plt.close(fig)

if __name__ == "__main__":
    draw_radix2_z_ranges()
    draw_radix4_z_ranges()
