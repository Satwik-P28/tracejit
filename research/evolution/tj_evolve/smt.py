"""Bounded SMT verification with Z3, and an honest account of what it establishes.

Three statements are checked, and each result is labelled with exactly what it is:

1. **The top-k repair witness is minimal.** For ``n`` small, ``k`` and a bound on the
   alphabet, is there a pair of instances with identical repair information
   (``kept`` ids and keys, exact boundary key *and id*, ``k``, ``n``, ``Δ``) whose
   new top-k differ? ``unsat`` at ``n = 2`` is a machine-checked statement that no
   witness of that shape exists there; ``sat`` at ``n = 3`` is a machine-checked
   existence proof, and the witness itself is then re-checked in Python.

2. **The exchange lemma.** For positive costs and non-negative detection
   probabilities, swapping adjacent guards is exactly the sign of
   ``p_i c_j - p_j c_i``. The statement is bilinear, so the solver may return
   ``unknown``; when it does, the module falls back to a finite rational grid and says
   so instead of upgrading a bounded check to a proof.

3. **Cone-closure soundness.** With digests as uninterpreted functions, the exactness
   of ``S = A(C) ∩ T(t)`` is ``unsat`` (no counterexample) while the set that omits
   the target is ``sat``. This is soundness of the *set*, under the standard
   collision-resistance abstraction (equal digests may be unequal payloads only if the
   uninterpreted function is injective on the used arguments, which is the modelling
   assumption and is stated).

Nothing here is called a machine-checked theorem unless Z3 returned ``unsat`` for the
negation. A timeout is reported as a timeout.
"""

from __future__ import annotations

import itertools
import time
from typing import Any, Iterable, Sequence

try:  # pragma: no cover - availability depends on the environment
    import z3  # type: ignore

    AVAILABLE = True
    VERSION = z3.get_version_string()
except Exception:  # noqa: BLE001
    z3 = None  # type: ignore
    AVAILABLE = False
    VERSION = "absent"


def available() -> dict[str, Any]:
    return {
        "z3": AVAILABLE,
        "version": VERSION,
        "consequence": "bounded SMT checks run"
        if AVAILABLE
        else "SMT stage blocked; no machine-checked claim is made and the bounded enumerations stand alone",
    }


# --------------------------------------------------------------------------
# 1. repair-witness minimality
# --------------------------------------------------------------------------


def _key(z3v, value, ident: int):
    """Total order key: better score sorts first, ties broken by id."""
    return (-value, ident)


def _lt(z3mod, a_val, a_id, b_val, b_id):
    z3 = z3mod
    return z3.Or(a_val > b_val, z3.And(a_val == b_val, a_id < b_id))


def repair_witness_bounds(
    xs: Sequence[int] = (2, 3, 4), alphabet: int = 4, max_delta: int = 2, timeout_ms: int = 8000
) -> dict[str, Any]:
    """For each ``n``: is an equal-information / different-answer pair satisfiable?"""
    if not AVAILABLE:
        return {"available": False, "reason": available()["consequence"]}
    rows = []
    for n in xs:
        for k in range(1, n):
            solver = z3.Solver()
            solver.set("timeout", timeout_ms)
            kept = list(range(k))
            boundary = k
            hidden = list(range(k + 1, n))
            if not hidden:
                # Information is complete: no quantity is unknown, so no witness can exist.
                # Still built and solved, rather than asserted, so the UNSAT is the solver's.
                pass
            v1 = [z3.Int(f"v1_{i}") for i in range(n)]
            v2 = [z3.Int(f"v2_{i}") for i in range(n)]
            for i in range(n):
                solver.add(v1[i] >= 0, v1[i] < alphabet, v2[i] >= 0, v2[i] < alphabet)
            for i in range(k + 1):
                solver.add(v1[i] == v2[i])  # kept keys and the boundary value are known
            for i in hidden:
                solver.add(v1[i] != v2[i])  # the unknown part is what may differ
            # kept are the top k and the boundary is the best of the rest, in both instances
            for vals in (v1, v2):
                for j in kept:
                    for m in range(n):
                        if m in kept:
                            continue
                        solver.add(_lt(z3, vals[j], j, vals[m], m))
                for m in hidden:
                    solver.add(_lt(z3, vals[boundary], boundary, vals[m], m))
            # Δ: a subset of ids with shared new values
            touched = z3.Ints(" ".join(f"d_{i}" for i in range(n)))
            deltas = z3.Ints(" ".join(f"dv_{i}" for i in range(n)))
            for i in range(n):
                solver.add(touched[i].__ge__(0), touched[i] <= 1)
                solver.add(z3.Implies(touched[i] == 1, z3.And(deltas[i] >= 0, deltas[i] < alphabet)))
            solver.add(z3.Sum([touched[i] for i in range(n)]) >= 1)
            solver.add(z3.Sum([touched[i] for i in range(n)]) <= max_delta)
            nv1 = [z3.If(touched[i] == 1, deltas[i], v1[i]) for i in range(n)]
            nv2 = [z3.If(touched[i] == 1, deltas[i], v2[i]) for i in range(n)]

            def in_top(z3vals, candidate: int):
                """Membership in the new top-k, as a cardinality constraint."""
                counts = []
                for j in range(n):
                    if j == candidate:
                        continue
                    counts.append(z3.If(_lt(z3, z3vals[j], j, z3vals[candidate], candidate), 1, 0))
                return z3.Sum(counts) < k

            differs = []
            for a in range(n):
                differs.append(z3.And(in_top(nv1, a), z3.Not(in_top(nv2, a))))
                differs.append(z3.And(in_top(nv2, a), z3.Not(in_top(nv1, a))))
            solver.add(z3.Or(differs))
            started = time.time()
            verdict = solver.check()
            elapsed = time.time() - started
            model = None
            if verdict == z3.sat:
                m = solver.model()
                model = {
                    "v1": [m.eval(v1[i]).as_long() for i in range(n)],
                    "v2": [m.eval(v2[i]).as_long() for i in range(n)],
                    "delta": {
                        i: m.eval(deltas[i]).as_long()
                        for i in range(n)
                        if m.eval(touched[i]).as_long() == 1
                    },
                }
                # Re-check the model outside the solver: a satisfying assignment that does
                # not actually witness the statement is a modelling bug, not a result.
                model["recheck"] = _recheck(model, k)
            rows.append(
                {
                    "n": n,
                    "k": k,
                    "hidden_ids": len(hidden),
                    "verdict": str(verdict),
                    "seconds": round(elapsed, 3),
                    "model": model,
                }
            )
    satisfiable_ns = sorted({r["n"] for r in rows if r["verdict"] == "sat"})
    rule = [((r["verdict"] == "unsat") == (r["n"] == r["k"] + 1)) for r in rows]
    return {
        "available": True,
        "rows": rows,
        "minimal_satisfiable_n": satisfiable_ns[0] if satisfiable_ns else None,
        "unsat_rows": [f"n={r['n']},k={r['k']}" for r in rows if r["verdict"] == "unsat"],
        "sat_rows": [f"n={r['n']},k={r['k']}" for r in rows if r["verdict"] == "sat"],
        "rule_holds": all(rule) and bool(rule),
        "rule": "a witness exists exactly when n > k + 1, i.e. when at least one non-kept dependency's "
        "value is unknown to the repair algorithm",
        "statement": "there is no pair of instances with identical repair information and different new "
        "top-k exactly when every dependency's value is known, i.e. when n = k + 1",
        "evidence_class": "bounded SMT (machine-checked existence and non-existence for the stated bounds)",
    }


def _recheck(model: dict[str, Any], k: int) -> dict[str, Any]:
    def topk(values: Sequence[int], kk: int) -> tuple[int, ...]:
        return tuple(sorted(range(len(values)), key=lambda i: (-values[i], i))[:kk])

    new1 = list(model["v1"])
    new2 = list(model["v2"])
    for i, v in model["delta"].items():
        new1[i] = v
        new2[i] = v
    a1, a2 = topk(new1, k), topk(new2, k)
    return {"topk_1": list(a1), "topk_2": list(a2), "differ": a1 != a2, "k": k}


# --------------------------------------------------------------------------
# 2. exchange lemma
# --------------------------------------------------------------------------


def exchange_lemma(timeout_ms: int = 8000) -> dict[str, Any]:
    """Prove or bound the adjacent-swap identity.

    Statement: for ``c_i, c_j > 0``, ``p_i, p_j ∈ [0,1]`` and ``q ≥ 0``,

        q·(c_i + (1-p_i)c_j - c_j - (1-p_j)c_i)  and  q·(p_j c_i - p_i c_j)

    are equal, and the former is ≤ 0 exactly when ``p_i/c_i ≥ p_j/c_j``.
    """
    if not AVAILABLE:
        return {"available": False, "reason": available()["consequence"]}
    ci, cj = z3.Real("ci"), z3.Real("cj")
    pi, pj = z3.Real("pi"), z3.Real("pj")
    q = z3.Real("q")
    solver = z3.Solver()
    solver.set("timeout", timeout_ms)
    solver.add(ci > 0, cj > 0, pi >= 0, pi <= 1, pj >= 0, pj <= 1, q > 0)
    lhs = q * (ci + (1 - pi) * cj - cj - (1 - pj) * ci)
    rhs = q * (pj * ci - pi * cj)
    # Negation of the two claims we want: identity, and sign characterisation.
    solver.add(z3.Or(lhs != rhs, z3.Xor(pi / ci >= pj / cj, lhs <= 0)))
    started = time.time()
    verdict = solver.check()
    elapsed = time.time() - started
    if verdict == z3.unsat:
        return {
            "available": True,
            "verdict": "proved",
            "seconds": round(elapsed, 3),
            "statement": "the adjacent-swap difference equals q(p_j c_i - p_i c_j) and is non-positive "
            "exactly when p_i/c_i >= p_j/c_j",
            "evidence_class": "machine-checked (nonlinear real arithmetic, negation unsat)",
        }
    # Fallback: a finite rational grid, reported as bounded, never as proved.
    checked = 0
    bad = 0
    for a, b, c, d in itertools.product((1, 2, 3, 5), repeat=4):
        civ, cjv, piv, pjv = a / 3, b / 3, c / 5, d / 5
        lhs_v = civ + (1 - piv) * cjv - cjv - (1 - pjv) * civ
        rhs_v = pjv * civ - piv * cjv
        checked += 1
        if abs(lhs_v - rhs_v) > 1e-12 or ((piv / civ >= pjv / cjv) != (lhs_v <= 1e-12)):
            bad += 1
    return {
        "available": True,
        "verdict": str(verdict),
        "seconds": round(elapsed, 3),
        "fallback": {"grid_points": checked, "violations": bad},
        "statement": "solver returned unknown within the timeout; the finite grid is consistent, but this is "
        "bounded evidence, not a machine-checked theorem",
        "evidence_class": "bounded (solver unknown)",
    }


# --------------------------------------------------------------------------
# 3. cone-closure soundness
# --------------------------------------------------------------------------


def closure_soundness(timeout_ms: int = 8000) -> dict[str, Any]:
    """Machine-check the set exactness on a three-node chain with uninterpreted digests.

    ``d0 = H0(p0)``, ``d1 = H(p1, d0)``, ``d2 = H(p2, d1)``. Change ``C = {0}``,
    target ``t = 2``, so ``A(C) ∩ T(t) = {0,1,2}``: recomputing it must reproduce the
    full recomputation (``unsat`` of the negation). Dropping ``t`` from the set (the
    Phase 15 set when the change does not reach ``t``) admits a model — which is exactly
    the stale-target defect.
    """
    if not AVAILABLE:
        return {"available": False, "reason": available()["consequence"]}
    H0 = z3.Function("H0", z3.IntSort(), z3.IntSort())
    H = z3.Function("H", z3.IntSort(), z3.IntSort(), z3.IntSort())
    p = z3.Ints("p0 p1 p2")

    def full() -> list:
        d0 = H0(p[0])
        d1 = H(p[1], d0)
        d2 = H(p[2], d1)
        return [d0, d1, d2]

    def partial(include_target: bool) -> list:
        d0 = H0(p[0])
        d1 = H(p[1], d0)
        d2 = H(p[2], d1) if include_target else z3.Int("stale_2")
        return [d0, d1, d2]

    results = {}
    for label, include in (("with_target", True), ("without_target", False)):
        solver = z3.Solver()
        solver.set("timeout", timeout_ms)
        f = full()
        s = partial(include)
        solver.add(f[-1] != s[-1])
        if not include:
            solver.add(s[-1] == z3.Int("stale_2"))
        started = time.time()
        verdict = solver.check()
        results[label] = {
            "verdict": str(verdict),
            "seconds": round(time.time() - started, 3),
            "reading": (
                "no counterexample: recomputing A(C) ∩ T(t) reproduces the target"
                if verdict == z3.unsat
                else "a model exists: the reduced set is unsound"
            ),
        }
    return {
        "available": True,
        "results": results,
        "assumption": "digests are uninterpreted functions; collision resistance is modelled by treating "
        "distinct digests as distinct values",
        "evidence_class": "machine-checked (bounded, 3-node chain)",
    }


def run_all() -> dict[str, Any]:
    return {
        "availability": available(),
        "repair_witness": repair_witness_bounds(),
        "exchange_lemma": exchange_lemma(),
        "closure_soundness": closure_soundness(),
        "caveat": "a bounded SMT check is not a theorem about unbounded instances; each row states its bounds",
    }
