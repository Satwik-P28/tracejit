#!/usr/bin/env python3
"""Synthetic arithmetic checks for research/tj-diff-001/COST_MODEL.md.

Every quantity here is a chosen parameter value, not a measurement and not a
performance result. The script verifies the algebraic derivations on finite
grids with exact rational arithmetic and writes a JSON evidence file.
"""

from __future__ import annotations

import itertools
import json
import math
import sys
from fractions import Fraction
from pathlib import Path


def total_tj(n, D, O, p, H, M, t):
    return D + O + (n - 1) * (p * (H + M) + (1 - p) * (D + t * O))


def saving_tj(n, D, O, p, H, M, t):
    return n * D - total_tj(n, D, O, p, H, M, t)


def gain(D, O, p, H, M, t):
    return p * (D - H - M) - (1 - p) * t * O


def total_baseline(n, D, O_B, p, H_B, M_B, t, A):
    return A + D + O_B + (n - 1) * (p * (H_B + M_B) + (1 - p) * (D + t * O_B))


def ceil_div(a: Fraction, b: Fraction) -> int:
    assert b > 0
    return -((-a.numerator * b.denominator) // (a.denominator * b.numerator))


def check_break_even():
    grid = dict(
        D=[Fraction(1), Fraction(2), Fraction(5), Fraction(10)],
        O=[Fraction(1), Fraction(2), Fraction(5), Fraction(10), Fraction(20)],
        H=[Fraction(0), Fraction(1), Fraction(2), Fraction(5)],
        M=[Fraction(0), Fraction(1)],
        p=[Fraction(0), Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), Fraction(1)],
        t=[Fraction(0), Fraction(1, 2), Fraction(1)],
    )
    cells = 0
    formula_cells = 0
    violations = 0
    for D, O, H, M, p, t in itertools.product(*grid.values()):
        cells += 1
        G = gain(D, O, p, H, M, t)
        if G > 0:
            formula_cells += 1
            n_star = 1 + ceil_div(O, G)
            # Break-even convention: cost recovered (saving >= 0) at N*.
            if not (saving_tj(n_star - 1, D, O, p, H, M, t) < 0
                    and saving_tj(n_star, D, O, p, H, M, t) >= 0):
                violations += 1
            if n_star < 2:
                violations += 1
            # Strictly positive saving requires N > 1 + O/G.
            if O % G == 0:
                if not saving_tj(n_star + 1, D, O, p, H, M, t) > 0:
                    violations += 1
            else:
                if not saving_tj(n_star, D, O, p, H, M, t) > 0:
                    violations += 1
        else:
            # Non-positive gain: no N can recover cost (saving = (N-1)G - O <= 0).
            for n in (1, 2, 10, 100):
                if saving_tj(n, D, O, p, H, M, t) >= 0:
                    violations += 1
    return {
        "cells": cells,
        "cells_with_positive_gain": formula_cells,
        "violations": violations,
        "rule": "Break-even (cost recovered, saving >= 0): G > 0 and minimal N = 1 + ceil(O/G). Strictly positive saving needs N > 1 + O/G (one more when O/G is an exact integer).",
    }


def check_per_hit_condition():
    cells = 0
    violations = 0
    for D, O, H, M, p, t in itertools.product(
        [Fraction(1), Fraction(2), Fraction(5)],
        [Fraction(1), Fraction(3)],
        [Fraction(0), Fraction(1), Fraction(5)],
        [Fraction(0), Fraction(1)],
        [Fraction(0), Fraction(1, 2), Fraction(1)],
        [Fraction(0), Fraction(1)],
    ):
        if D > H + M:
            continue
        cells += 1
        for n in (1, 2, 5, 50, 1000):
            if saving_tj(n, D, O, p, H, M, t) > 0:
                violations += 1
    return {
        "cells_with_D_le_H_plus_M": cells,
        "violations": violations,
        "rule": "If D <= H + M, saving is never positive for any N",
    }


def check_invalidation_threshold():
    cells = 0
    violations = 0
    for D, H, M, O, t in itertools.product(
        [Fraction(2), Fraction(5), Fraction(10), Fraction(20)],
        [Fraction(0), Fraction(1), Fraction(2)],
        [Fraction(0), Fraction(1)],
        [Fraction(1), Fraction(3)],
        [Fraction(0), Fraction(1, 2), Fraction(1)],
    ):
        margin = D - H - M
        if margin <= 0 or t * O == 0:
            continue
        cells += 1
        q_crit = margin / (margin + t * O)
        for q in (Fraction(0), q_crit / 2, q_crit, q_crit * 2 if q_crit < 1 else Fraction(1)):
            if not (0 <= q <= 1):
                continue
            G = gain(D, O, 1 - q, H, M, t)
            expected = margin - q * (margin + t * O)
            if G != expected:
                violations += 1
            if q < q_crit and not G > 0:
                violations += 1
            if q == q_crit and G != 0:
                violations += 1
            if q > q_crit and not G < 0:
                violations += 1
    return {
        "cells": cells,
        "violations": violations,
        "rule": "With p=1-q, G>0 iff D>H+M and q < (D-H-M)/(D-H-M+tO)",
    }


def check_matched_dominance():
    cells = 0
    strict_cells = 0
    violations = 0
    for O_B, O_T, H_B, H_T, M_B, M_T in itertools.product(
        [Fraction(0), Fraction(1), Fraction(5)],
        [Fraction(0), Fraction(1), Fraction(5)],
        [Fraction(1), Fraction(5), Fraction(20)],
        [Fraction(1), Fraction(5), Fraction(20)],
        [Fraction(0), Fraction(1)],
        [Fraction(0), Fraction(1)],
    ):
        if not (O_T >= O_B and H_T >= H_B and M_T >= M_B):
            continue
        cells += 1
        D = Fraction(100)
        p = Fraction(1, 2)
        t = Fraction(1, 2)
        any_strict = False
        for n in (1, 2, 3, 10, 100):
            tj = total_tj(n, D, O_T, p, H_T, M_T, t)
            base = total_baseline(n, D, O_B, p, H_B, M_B, t, Fraction(0))
            if tj < base:
                violations += 1
            if tj > base:
                any_strict = True
        if any_strict:
            strict_cells += 1
    return {
        "cells": cells,
        "cells_with_strict_TRACEJIT_loss": strict_cells,
        "violations": violations,
        "rule": "Under matched oracle (A=0) with O_T>=O_B, H_T+M_T>=H_B+M_B, Total_TJ >= Total_B for every N",
    }


def check_acquisition_window():
    cells = 0
    violations = 0
    winning_cells = 0
    tj_win_pairs = 0
    max_window = 0
    for A, O_B, O_T, H_B, H_T, M_B, M_T in itertools.product(
        [Fraction(0), Fraction(10), Fraction(50), Fraction(200)],
        [Fraction(0), Fraction(2)],
        [Fraction(0), Fraction(5), Fraction(20)],
        [Fraction(1), Fraction(5)],
        [Fraction(1), Fraction(8)],
        [Fraction(0), Fraction(1)],
        [Fraction(0), Fraction(1)],
    ):
        if not (O_T >= O_B and H_T + M_T >= H_B + M_B):
            continue
        D = Fraction(100)
        p = Fraction(3, 4)
        t = Fraction(1, 2)
        cells += 1
        window = 0
        cell_wins = False
        for n in range(1, 60):
            delta = ((O_T - O_B)
                     + (n - 1) * (p * (H_T + M_T - H_B - M_B)
                                  + (1 - p) * t * (O_T - O_B)))
            tj = total_tj(n, D, O_T, p, H_T, M_T, t)
            base = total_baseline(n, D, O_B, p, H_B, M_B, t, A)
            if tj < base:
                tj_win_pairs += 1
                window += 1
                cell_wins = True
            # Sign check: TJ wins iff A > Delta(N).
            if (tj < base) != (A > delta):
                violations += 1
            if (tj == base) != (A == delta):
                violations += 1
            if A == 0 and tj < base:
                violations += 1
        if cell_wins:
            winning_cells += 1
        max_window = max(max_window, window)
    return {
        "cells": cells,
        "cells_with_any_win_for_some_N": winning_cells,
        "cell_N_winning_pairs": tj_win_pairs,
        "largest_winning_window_length_on_grid": max_window,
        "violations": violations,
        "rule": "Total_TJ < Total_B iff A > Delta(N); with A=0 TraceJIT never wins under matched dominance assumptions",
    }


def representative_example():
    # Clearly synthetic parameters for illustrating the acquisition window.
    D = Fraction(100)
    O_B = Fraction(0)
    O_T = Fraction(10)
    H_B = Fraction(5)
    H_T = Fraction(8)
    M_B = Fraction(0)
    M_T = Fraction(1)
    p = Fraction(1)
    t = Fraction(0)
    A = Fraction(50)
    rows = []
    for n in (1, 2, 5, 10, 11, 20):
        delta = ((O_T - O_B)
                 + (n - 1) * (p * (H_T + M_T - H_B - M_B)
                              + (1 - p) * t * (O_T - O_B)))
        tj = total_tj(n, D, O_T, p, H_T, M_T, t)
        base = total_baseline(n, D, O_B, p, H_B, M_B, t, A)
        rows.append({
            "N": n,
            "Delta_N": str(delta),
            "Total_TJ": str(tj),
            "Total_declared_with_A": str(base),
            "TraceJIT_lower": tj < base,
        })
    return {
        "note": "Synthetic illustration only; not a measurement.",
        "parameters": {
            "D": str(D), "O_B": str(O_B), "O_T": str(O_T),
            "H_B": str(H_B), "H_T": str(H_T), "M_B": str(M_B), "M_T": str(M_T),
            "p": str(p), "t": str(t), "A": str(A),
        },
        "window": "TraceJIT total cost is lower only for N <= 10; from N = 11 the declared baseline is lower or equal.",
        "rows": rows,
    }


def check_storage_capacity():
    # Monotonicity check: larger per-record storage never increases capacity.
    cells = 0
    violations = 0
    for B in (10, 100, 1000):
        for s_b in range(1, 200, 7):
            for extra in range(0, 200, 11):
                s_t = s_b + extra
                cells += 1
                cap_b = B // s_b
                cap_t = B // s_t
                if cap_t > cap_b:
                    violations += 1
    return {
        "cells": cells,
        "violations": violations,
        "rule": "S_TJ >= S_B implies floor(B/S_TJ) <= floor(B/S_B); larger metadata cannot increase retained identities under a fixed budget",
    }


def main() -> int:
    checks = {
        "break_even": check_break_even(),
        "per_hit_condition": check_per_hit_condition(),
        "invalidation_threshold": check_invalidation_threshold(),
        "matched_dominance": check_matched_dominance(),
        "acquisition_window": check_acquisition_window(),
        "storage_capacity": check_storage_capacity(),
    }
    example = representative_example()
    total_violations = sum(c["violations"] for c in checks.values())
    out = {
        "record": "TJ-DIFF-001 synthetic cost-model checks",
        "kind": "synthetic arithmetic only; no host measurement, no timing, no performance claim",
        "date": "2026-12-17",
        "script": "research/tj-diff-001/check_cost_model.py",
        "checks": checks,
        "total_violations": total_violations,
        "representative_example": example,
    }
    out_path = Path(__file__).parent / "evidence" / "cost_model_checks.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, sort_keys=False) + "\n")
    print(json.dumps(out, indent=2, sort_keys=False))
    return 0 if total_violations == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
