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
    """Draw valid radix-4 digits and the asymmetric integer thresholds."""
    b = np.linspace(1.0, 2.0, 301)
    left = b <= 1.5
    right = b > 1.5
    fig, (ax_valid, ax_choose) = plt.subplots(
        1, 2, figsize=(15.8, 6.4), dpi=180,
        layout="constrained", sharey=False,
    )

    # Left: z = 4s_j lies in [-4B, 4B).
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

    # Right: thresholds are still integer multiples of W.  Since e >= 0,
    # the negative half is shifted down by W relative to the z thresholds.
    def band(mask, low, high, color):
        ax_choose.fill_between(
            b[mask], low(b)[mask], high(b)[mask],
            color=color, alpha=0.82, zorder=1,
        )
    ones = np.ones_like(b)
    all_b = np.ones_like(b, dtype=bool)
    # Draw in increasing digit order: at a shared threshold the left-closed
    # interval belongs to the larger digit.
    band(left, lambda x: -4 * x - 2, lambda x: -3 * ones, "#4575b4")    # -3
    band(right, lambda x: -4 * x - 2, lambda x: -4 * ones, "#4575b4")   # -3
    band(left, lambda x: -3 * ones, lambda x: -2 * ones, "#74add1")     # -2
    band(right, lambda x: -4 * ones, lambda x: -2 * ones, "#74add1")    # -2
    band(all_b, lambda x: -2 * ones, lambda x: -1 * ones, "#abd9e9")    # -1
    band(all_b, lambda x: -ones, lambda x: np.zeros_like(x), "#ffffbf")  # 0
    band(all_b, lambda x: np.zeros_like(x), lambda x: 2 * ones, "#fdae61")  # +1
    band(left, lambda x: 2 * ones, lambda x: 3 * ones, "#f46d43")       # +2
    band(right, lambda x: 2 * ones, lambda x: 4 * ones, "#f46d43")      # +2
    band(left, lambda x: 3 * ones, lambda x: 4 * x, "#d73027")          # +3
    band(right, lambda x: 4 * ones, lambda x: 4 * x, "#d73027")         # +3

    # Integer/threshold boundaries.
    for y in (0, 2, -1, -2):
        ax_choose.axhline(y, color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot([1.0, 1.5], [3, 3], color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot([1.5, 2.0], [4, 4], color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot([1.5, 1.5], [3, 4], color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot([1.0, 1.5], [-3, -3], color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot([1.5, 2.0], [-4, -4], color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot([1.5, 1.5], [-3, -4], color="0.25", linewidth=1.0, zorder=2)
    ax_choose.plot(b, -4 * b - 2, color="0.25", linewidth=1.0, zorder=2)
    ax_choose.axvline(1.5, color="0.45", linewidth=1.0, linestyle=":", zorder=2)

    # Faintly repeat the validity-range boundaries from the left panel.
    ax_choose.fill_between(b, 4 * b, 8.15, color="0.90", zorder=0)
    ax_choose.fill_between(b, -10.15, -4 * b - 2, color="0.90", zorder=0)
    for k in range(-4, 5):
        ax_choose.plot(b, k * b, color="0.35", linewidth=0.8, alpha=0.4,
                       zorder=2.5)

    labels_left = [
        (3.5, "3"), (2.5, "2"), (1.0, "1"), (-0.5, "0"),
        (-1.5, "-1"), (-2.5, "-2"), (-3.5, "-3"),
    ]
    for y, digit in labels_left:
        ax_choose.text(
            1.20, y, rf"Choose ${digit}$", fontsize=10.0, fontweight="bold",
            ha="center", va="center", zorder=4,
            bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.72},
        )
    ax_choose.text(
        1.78, 5.5, r"Choose $3$", fontsize=10.0, fontweight="bold",
        ha="center", va="center", zorder=4,
        bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.72},
    )
    ax_choose.text(
        1.78, -6.5, r"Choose $-3$", fontsize=10.0, fontweight="bold",
        ha="center", va="center", zorder=4,
        bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.72},
    )
    ax_choose.text(
        1.50, 7.55, r"$B=\frac{3}{2}W$", fontsize=9.5,
        ha="center", va="center",
        bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.75},
    )

    ax_valid.text(
        1.04, 6.75, "Infeasible\n($z\\geq 4B$)", fontsize=9,
        color="0.35", ha="left", va="center",
    )
    ax_valid.text(
        1.04, -6.75, "Infeasible\n($z\\leq -4B$)", fontsize=9,
        color="0.35", ha="left", va="center",
    )

    w = r"2^{mBits}"
    for ax in (ax_valid, ax_choose):
        ax.set_xlim(0.985, 2.01)
        ax.set_xticks([1.0, 1.5, 2.0])
        ax.set_xticklabels([
            rf"$1\times{w}$",
            rf"$\frac{{3}}{{2}}\times{w}$",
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
    choice_yticks = list(range(-10, 9))
    ax_choose.set_yticks(choice_yticks)
    ax_choose.set_yticklabels([
        r"$0$" if y == 0 else rf"${y}\times{w}$" for y in choice_yticks
    ], fontsize=8.0)
    ax_choose.tick_params(axis="y", length=3, pad=3)
    ax_valid.set_ylabel(r"$z=4s_j$")
    ax_choose.set_ylabel(r"$\hat z$ (estimate)", fontsize=10.5)
    ax_valid.set_title("Valid quotient digits", fontsize=11.5)
    ax_choose.set_title("Choose logic", fontsize=11.5)

    # Right-hand lookup axis: every possible z-hat value and its choice.
    # Values that can select two digits for different B use "+2/+3" form.
    ax_hat = ax_choose.twinx()
    hat_values = list(range(7, -10, -1))
    hat_digits = {
        7: "+3", 6: "+3", 5: "+3", 4: "+3", 3: "+2/+3",
        2: "+2", 1: "+1", 0: "+1", -1: "0", -2: "-1", -3: "-2",
        -4: "-3/-2", -5: "-3", -6: "-3", -7: "-3", -8: "-3", -9: "-3",
    }
    hat_labels = []
    for value in hat_values:
        value_label = r"$0$" if value == 0 else rf"${value}\times{w}$"
        digit_label = hat_digits[value]
        if "/" in digit_label:
            digit_label = "$" + digit_label.replace("/", "/") + "$"
        elif digit_label == "0":
            digit_label = r"$0$"
        else:
            digit_label = f"${digit_label}$"
        hat_labels.append(rf"{value_label} $\to$ {digit_label}")
    ax_hat.set_yticks(hat_values)
    ax_hat.set_yticklabels(hat_labels, fontsize=8.5)
    ax_hat.set_ylim(ax_choose.get_ylim())
    ax_hat.set_ylabel(r"$\hat z\ \to\ \mathrm{Choose}$", fontsize=10)
    ax_hat.spines["top"].set_visible(False)
    ax_hat.spines["left"].set_visible(False)
    ax_hat.tick_params(axis="y", length=3, pad=5)

    fig.suptitle(
        r"Radix-4 SRT: valid quotient digits and asymmetric selection",
        fontsize=13,
    )
    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-pd-radix4.png")
    plt.close(fig)

if __name__ == "__main__":
    draw_radix2_z_ranges()
    draw_radix4_z_ranges()
