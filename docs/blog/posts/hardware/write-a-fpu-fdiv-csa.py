#!/usr/bin/env python3
"""Draw the 4:2 CSA bit-slice chain and its C_in/C_out connections."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

OUT_DIR = Path(__file__).resolve().parent

BOX_EDGE = "#4c72b0"
BOX_FILL = "#eaf2fb"
ARROW = "0.25"


def arrow(ax, start, end):
    ax.annotate(
        "",
        xy=end,
        xytext=start,
        arrowprops=dict(
            arrowstyle="-|>",
            color=ARROW,
            linewidth=1.5,
            shrinkA=0,
            shrinkB=0,
        ),
    )


def draw_4_2_csa():
    fig, ax = plt.subplots(figsize=(10.4, 4.4), dpi=180)
    ax.set_xlim(0, 16.5)
    ax.set_ylim(0.65, 4.65)
    ax.axis("off")

    center_y = 2.45
    box_width = 2.0
    box_height = 1.55

    boxes = [
        (2.6, "bit 0 (LSB)", r"$X_0,Y_0,Z_0,W_0$", r"$S_0,\ C_0$"),
        (7.0, "bit i", r"$X_i,Y_i,Z_i,W_i$", r"$S_i,\ C_i$"),
        (
            12.3,
            "bit n-1 (MSB)",
            r"$X_{n-1},Y_{n-1},Z_{n-1},W_{n-1}$",
            r"$S_{n-1},\ C_{n-1}$",
        ),
    ]

    for cx, bit_label, inputs, outputs in boxes:
        box = FancyBboxPatch(
            (cx - box_width / 2, center_y - box_height / 2),
            box_width,
            box_height,
            boxstyle="round,pad=0.02,rounding_size=0.12",
            facecolor=BOX_FILL,
            edgecolor=BOX_EDGE,
            linewidth=1.5,
        )
        ax.add_patch(box)
        ax.text(cx, center_y + 0.28, "4:2 CSA", ha="center", va="center",
                fontsize=11)
        ax.text(cx, center_y - 0.34, bit_label, ha="center", va="center",
                fontsize=8.5, color="#3d4d59")
        ax.text(cx, center_y + box_height / 2 + 0.3, inputs, ha="center",
                va="bottom", fontsize=10)
        ax.text(cx, center_y - box_height / 2 - 0.3, outputs, ha="center",
                va="top", fontsize=10)

    # Carries entering and leaving the chain.
    arrow(ax, (0.2, center_y), (1.6, center_y))
    ax.text(0.9, center_y + 0.27, r"$C_{in}=C_{in,0}$", ha="center",
            va="bottom", fontsize=10)
    ax.text(0.9, center_y - 0.27, "1 bit", ha="center", va="top",
            fontsize=8, color="0.4")

    arrow(ax, (13.3, center_y), (15.7, center_y))
    ax.text(14.5, center_y + 0.27, r"$C_{out}=C_{out,n-1}$", ha="center",
            va="bottom", fontsize=10)
    ax.text(14.5, center_y - 0.27, r"weight $2^n$", ha="center", va="top",
            fontsize=8, color="0.4")

    # Connections between adjacent bit slices.
    arrow(ax, (3.6, center_y), (6.0, center_y))
    ax.text(4.8, center_y + 0.27, r"$C_{out,0}=C_{in,1}$", ha="center",
            va="bottom", fontsize=9)

    arrow(ax, (8.0, center_y), (9.0, center_y))
    arrow(ax, (10.3, center_y), (11.3, center_y))
    ax.text(9.65, center_y + 0.27, r"$C_{out,i}=C_{in,i+1}$", ha="center",
            va="bottom", fontsize=9)
    ax.text(9.65, center_y, r"$\cdots$", ha="center", va="center",
            fontsize=18)

    ax.set_title("4:2 CSA bit slices and the carry chain", fontsize=12)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "write-a-fpu-fdiv-csa-4-2.png")
    plt.close(fig)


if __name__ == "__main__":
    draw_4_2_csa()
