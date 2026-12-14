#!/usr/bin/env python3
"""The adaptive admission rule, in Python, mirroring crates/tracejit-core/src/admission_adaptive.rs.

The rule decides one thing: pay for a trace now, or run the command directly. It never
decides eligibility, never skips a guard and never changes a record. Every input is a
measured cost, a fitted cost, or a count the cache already stores.

    D  measured native runtime (ns)
    C  predicted cold traced cost, a_C + b_C * D, or a measured cold sample
    H  predicted hit cost, a_H + b_H * D, or a measured hit sample, floored at 6 ms
    p  reuse rate: hits / (hits + deopts), with a Jeffreys prior (alpha = 0.5)
    o  invocations of this identity already recorded (hits + skips + deopts)
    l  cost-of-being-wrong margin: the expected gain must beat the premium by 25 %

ADMIT iff every gate passes:

    G1  a direct-cost sample exists
    G2  H < D                              a hit must be cheaper than the native run
    G3  o >= 1                             this identity has been invoked at least twice
    G4  D is inside the fitted range, or the cold cost was measured
    G5  p * (D - H) >= (1 + l) * (C - D)

G5 assumes the most conservative useful horizon: exactly one more use. A refused
invocation pays D. An admitted one pays C now and H on the next reuse, so the expected
gain is p*(D-H) and the loss if the next use never comes is the trace premium C-D. The
margin l requires the expected gain to exceed that loss by 25 %. The general requirement
is r*(C-D)/(p*(D-H)) future reuses; the rule admits only when one reuse is enough.

A wrong admit therefore loses at most C-D; a right one gains at least (1+l)(C-D).
The rule cannot see a workload that stops after the admitted run; that is the loss.
"""

from __future__ import annotations

# B2's ordinary least squares fit on the 20 timed Phase AA rows (ms), converted to ns.
B2_COLD_INTERCEPT_NS = 95.9286e6
B2_COLD_SLOPE = 1.1186
B2_HIT_INTERCEPT_NS = 38.1779e6
B2_HIT_SLOPE = 0.0478

# The native-runtime range the fit may be extrapolated over: twice the measured range of
# the 20 rows. Beyond it the fit is treated as an extrapolation and the rule refuses unless
# a cold sample exists. The doubling is a stated tolerance for an affine fit.
B2_D_MIN_NS = 2.47e6 / 2.0
B2_D_MAX_NS = 611.47e6 * 2.0

# A hit cannot cost less than process start, identity, lookup and guard work.
HIT_COST_FLOOR_NS = 6.0e6

# Jeffreys prior for the reuse rate: half a hit and half a miss. With no samples p = 0.5.
PRIOR_ALPHA = 0.5

# Cost of being wrong: required margin over the premium paid if the reuse never comes.
WRONG_COST_MARGIN = 0.25


def predicted_cold_ns(direct_ns: float) -> float:
    return B2_COLD_INTERCEPT_NS + B2_COLD_SLOPE * direct_ns


def predicted_hit_ns(direct_ns: float) -> float:
    return B2_HIT_INTERCEPT_NS + B2_HIT_SLOPE * direct_ns


def reuse_rate(hits: int, deopts: int) -> float:
    return (hits + PRIOR_ALPHA) / (hits + deopts + 2.0 * PRIOR_ALPHA)


def decide(
    *,
    direct_ns: float | None,
    measured_cold_ns: float | None = None,
    measured_hit_ns: float | None = None,
    hits: int = 0,
    skips: int = 0,
    deopts: int = 0,
) -> dict:
    """Returns {"admit": bool, "gate": str, "reason": str, "numbers": {...}}."""
    if direct_ns is None or direct_ns <= 0:
        return _refuse("G1", "no measured direct cost for this identity", {})

    cold = predicted_cold_ns(direct_ns)
    if measured_cold_ns:
        cold = max(cold, float(measured_cold_ns))
    hit = predicted_hit_ns(direct_ns)
    if measured_hit_ns:
        hit = max(hit, float(measured_hit_ns))
    hit = max(hit, HIT_COST_FLOOR_NS)

    observed = hits + skips + deopts
    p = reuse_rate(hits, deopts)
    numbers = {
        "direct_ms": round(direct_ns / 1e6, 4),
        "cold_ms": round(cold / 1e6, 4),
        "hit_ms": round(hit / 1e6, 4),
        "observed_invocations": observed,
        "reuse_rate": round(p, 4),
    }

    if not hit < direct_ns:
        return _refuse("G2", "a hit is not cheaper than the native run", numbers)
    if observed < 1:
        return _refuse("G3", "this identity has not been observed to repeat", numbers)
    if not measured_cold_ns and not (B2_D_MIN_NS <= direct_ns <= B2_D_MAX_NS):
        return _refuse("G4", "native runtime is outside the range the cost model was fitted on", numbers)

    expected_gain = p * (direct_ns - hit)
    expected_paid = (1.0 + WRONG_COST_MARGIN) * (cold - direct_ns)
    numbers["expected_gain_ms"] = round(expected_gain / 1e6, 4)
    numbers["required_gain_ms"] = round(expected_paid / 1e6, 4)
    numbers["reuses_required"] = (
        round((cold - direct_ns) / (p * (direct_ns - hit)), 4) if direct_ns > hit else None
    )
    if expected_gain < expected_paid:
        return _refuse("G5", "one reuse does not repay the trace premium with the 25 % margin", numbers)
    return {
        "admit": True,
        "gate": "G5",
        "reason": "one reuse repays the trace premium with the 25 % margin",
        "numbers": numbers,
    }


def _refuse(gate: str, reason: str, numbers: dict) -> dict:
    return {"admit": False, "gate": gate, "reason": reason, "numbers": numbers}


def decide_late_horizon(
    *,
    direct_ns: float | None,
    measured_cold_ns: float | None = None,
    measured_hit_ns: float | None = None,
    hits: int = 0,
    skips: int = 0,
    deopts: int = 0,
) -> dict:
    """Rejected variant: horizon = the repeats already observed, not one.

    Kept so the negative result can be reproduced. It admits more, but it can admit late in a
    workload: by the time the observed repeats cover the premium, few uses remain to repay it.
    """
    observed = hits + skips + deopts
    admission = decide(
        direct_ns=direct_ns,
        measured_cold_ns=measured_cold_ns,
        measured_hit_ns=measured_hit_ns,
        hits=hits,
        skips=skips,
        deopts=deopts,
    )
    numbers = admission["numbers"]
    if admission["admit"] or admission["gate"] != "G5" or direct_ns is None:
        return admission
    cold = numbers["cold_ms"] * 1e6
    hit = numbers["hit_ms"] * 1e6
    p = numbers["reuse_rate"]
    gain = observed * p * (direct_ns - hit)
    required = (1.0 + WRONG_COST_MARGIN) * (cold - direct_ns)
    if observed >= 1 and gain >= required:
        numbers["expected_gain_ms"] = round(gain / 1e6, 4)
        numbers["required_gain_ms"] = round(required / 1e6, 4)
        return {
            "admit": True,
            "gate": "G5",
            "reason": "late-horizon variant: observed repeats repay the premium",
            "numbers": numbers,
        }
    return admission


def session_cost(
    *,
    direct_ms: float,
    cold_ms: float,
    hit_ms: float,
    reps: int,
    rule,
) -> dict:
    """Simulate one identity invoked `reps` times under `rule`.

    Every later reuse hits: the recorded workload is a stable input (B2 §2.1 REPEAT).
    The decision uses predicted costs (the rule cannot know C and H before it traces);
    the accounting uses measured C and H.
    """
    total_ms = 0.0
    hits = skips = deopts = 0
    traced = False
    admits_at = None
    decisions = []
    for invocation in range(1, reps + 1):
        if traced:
            total_ms += hit_ms
            hits += 1
            decisions.append("HIT")
            continue
        decision = rule(
            direct_ns=direct_ms * 1e6,
            hits=hits,
            skips=skips,
            deopts=deopts,
        )
        if decision["admit"]:
            total_ms += cold_ms
            traced = True
            admits_at = invocation
            decisions.append("TRACE")
        else:
            total_ms += direct_ms
            skips += 1
            decisions.append(f"SKIP:{decision['gate']}")
    return {
        "total_ms": total_ms,
        "admits_at": admits_at,
        "hits": hits,
        "skips": skips,
        "decisions": decisions,
    }
