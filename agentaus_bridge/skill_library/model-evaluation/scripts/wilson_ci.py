#!/usr/bin/env python3
"""Wilson score interval for a pass rate, and a noise check between two arms.

Usage:
    wilson_ci.py PASSES N [--confidence 0.95]
    wilson_ci.py PASSES N --vs PASSES_B N_B [--confidence 0.95]

Prints the rate and its interval. With `--vs`, prints both arms and a verdict: if the two
intervals overlap, the difference is within noise and the verdict is "no change detected".
(Overlapping 95% intervals is a conservative test: it says "no change" more often than a
two-proportion test would. Treat "no change detected" as "not shown", not as "equal".)

Standard library only. Import `wilson(passes, n, confidence)` to use it from Python.
"""

from __future__ import annotations

import argparse
import math
import statistics
import sys


def z_for(confidence: float) -> float:
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    return statistics.NormalDist().inv_cdf(0.5 + confidence / 2)


def wilson(passes: int, n: int, confidence: float = 0.95) -> tuple[float, float, float]:
    """(rate, low, high) for `passes` successes out of `n`."""
    if n <= 0:
        raise ValueError("n must be at least 1")
    if not 0 <= passes <= n:
        raise ValueError("passes must be between 0 and n")
    z = z_for(confidence)
    p = passes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return p, max(0.0, centre - half), min(1.0, centre + half)


def describe(label: str, passes: int, n: int, confidence: float) -> str:
    p, low, high = wilson(passes, n, confidence)
    return (f"{label}{passes}/{n} = {p:.1%} "
            f"({confidence:.0%} CI {low:.1%} to {high:.1%})")


def verdict(a: tuple[int, int], b: tuple[int, int], confidence: float = 0.95) -> str:
    _, a_low, a_high = wilson(*a, confidence)
    _, b_low, b_high = wilson(*b, confidence)
    if a_low > b_high:
        return "A is higher (intervals do not overlap)"
    if b_low > a_high:
        return "B is higher (intervals do not overlap)"
    return "no change detected (intervals overlap; the difference is within noise)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Wilson score interval for a pass rate.")
    parser.add_argument("passes", type=int)
    parser.add_argument("n", type=int)
    parser.add_argument("--vs", nargs=2, type=int, metavar=("PASSES_B", "N_B"))
    parser.add_argument("--confidence", type=float, default=0.95)
    opts = parser.parse_args(argv)
    try:
        if opts.vs:
            print(describe("A: ", opts.passes, opts.n, opts.confidence))
            print(describe("B: ", opts.vs[0], opts.vs[1], opts.confidence))
            print("Verdict: " + verdict((opts.passes, opts.n), tuple(opts.vs), opts.confidence))
        else:
            print(describe("", opts.passes, opts.n, opts.confidence))
    except ValueError as error:
        print(f"wilson_ci: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
