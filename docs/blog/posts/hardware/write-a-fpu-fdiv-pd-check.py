#!/usr/bin/env python3
r"""Exact verification of the radix-2 and 6-bit radix-4 SRT rules.

Coordinates are normalized by W.  For radix-2, W = 2^mBits and

    W <= B < 2W,   z = 2s_j in [-2B, 2B),   0 <= z - z-hat < 2W.

For radix-4 with the 6-bit estimate, W = 2^(mBits-1) and

    2W <= B < 4W,  z = 4s_j in [-4B, 4B),   0 <= z - z-hat < 2W.

In both cases h = z-hat/W is an integer and a proposed digit q is valid
for every z consistent with h and B iff

    (q - 1)B <= max(hW, -bound*B)
    min(hW + 2W, bound*B) <= (q + 1)B,

where bound is 2 for radix-2 and 4 for radix-4.

For fixed h and q these are linear inequalities in B between the
breakpoints of max(h, -bound*B) and min(h + 2, bound*B).  Checking every
endpoint, every breakpoint and a midpoint between consecutive ones is
therefore exhaustive over real B, not a sampling grid.
"""

from fractions import Fraction

W = 1  # all coordinates are normalized by W

# (name, lower B/W, upper B/W, |z| bound in units of B, h range, rules)
# Each rule is (q, smallest h, largest h); None means unbounded.
CASES = [
    (
        "radix-2",
        Fraction(1), Fraction(2), 2, range(-5, 4),
        [
            (-1, None, -2),
            (0, -1, -1),
            (1, 0, None),
        ],
    ),
    (
        "radix-4 (6-bit estimate)",
        Fraction(2), Fraction(5, 2), 4, range(-17, 16),
        [
            (-3, None, -7), (-2, -6, -5), (-1, -4, -3),
            (0, -2, 0), (1, 1, 2), (2, 3, 4), (3, 5, None),
        ],
    ),
    (
        "radix-4 (6-bit estimate)",
        Fraction(5, 2), Fraction(3), 4, range(-17, 16),
        [
            (-3, None, -8), (-2, -7, -6), (-1, -5, -3),
            (0, -2, 0), (1, 1, 3), (2, 4, 5), (3, 6, None),
        ],
    ),
    (
        "radix-4 (6-bit estimate)",
        Fraction(3), Fraction(4), 4, range(-17, 16),
        [
            (-3, None, -10), (-2, -9, -7), (-1, -6, -3),
            (0, -2, 0), (1, 1, 4), (2, 5, 7), (3, 8, None),
        ],
    ),
]


def matches(rule, h):
    _, low, high = rule
    return (low is None or h >= low) and (high is None or h <= high)


def choice(rules, h):
    hits = [rule[0] for rule in rules if matches(rule, h)]
    assert len(hits) == 1, (h, hits)
    return hits[0]


def breakpoints(h, q, bound, lo, hi):
    """B values where feasibility or a linear inequality can change."""
    points = {lo, hi}

    # z_low = max(h, -bound*B), z_high = min(h + 2, bound*B)
    points.add(Fraction(-h, bound))
    points.add(Fraction(h + 2, bound))

    # z_low >= (q - 1)B  or  z_high <= (q + 1)B boundary
    if q != 1:
        points.add(Fraction(h, q - 1))
    if q != -1:
        points.add(Fraction(h + 2, q + 1))

    return sorted(p for p in points if lo <= p <= hi)


def check_at(B, h, q, bound):
    """Return True/False, or None when this h is infeasible at this B."""
    z_low = max(Fraction(h), -bound * B)
    z_high = min(Fraction(h + 2), bound * B)
    if z_low >= z_high:
        return None
    return z_low >= (q - 1) * B and z_high <= (q + 1) * B


def check_case(name, lo, hi, bound, h_values, rules):
    checked_pairs = 0
    checked_points = 0
    feasible_hs = set()
    for h in h_values:
        q = choice(rules, h)
        pts = breakpoints(h, q, bound, lo, hi)

        test_bs = []
        for i, B in enumerate(pts):
            test_bs.append(B)
            if i + 1 < len(pts):
                test_bs.append((B + pts[i + 1]) / 2)

        found_feasible = False
        for B in test_bs:
            result = check_at(B, h, q, bound)
            if result is None:
                continue
            found_feasible = True
            checked_points += 1
            assert result, (
                f"{name}: failed at B={B}W, h={h} (zhat={h}W), q={q}; "
                f"z interval is [{max(h, -bound*B)}, "
                f"{min(h+2, bound*B)})W"
            )
        if found_feasible:
            checked_pairs += 1
            feasible_hs.add(h)

    # The global h range contains every feasible integer h and no
    # impossible extremes.
    assert feasible_hs, f"{name}: no feasible h found"
    assert not any(
        max(Fraction(h), -bound * B)
        < min(Fraction(h + 2), bound * B)
        for h in (h_values.start - 1, h_values.stop)
        for B in (lo, (lo + hi) / 2, hi)
    ), f"{name}: an unlisted h is feasible"

    print(f"{name}:")
    print(f"  B/W in [{lo}, {hi}]: {checked_pairs} feasible integer h values")
    print(f"  checked {checked_points} breakpoints/midpoints, no invalid digit")
    return checked_points, feasible_hs


def main():
    total = 0
    checked_hs = {}
    for case in CASES:
        points, hs = check_case(*case)
        total += points
        checked_hs.setdefault(case[0], set()).update(hs)
    assert checked_hs["radix-2"] == set(range(-5, 4))
    assert checked_hs["radix-4 (6-bit estimate)"] == set(range(-17, 16))
    print("radix-2 covered h =", sorted(checked_hs["radix-2"]))
    print("radix-4 covered h =", sorted(checked_hs["radix-4 (6-bit estimate)"]))
    print(f"All rules verified exactly ({total} breakpoint/midpoint cases).")


if __name__ == "__main__":
    main()
