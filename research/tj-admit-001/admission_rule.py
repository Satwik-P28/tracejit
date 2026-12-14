#!/usr/bin/env python3
"""The adaptive admission rule, in Python, mirroring crates/tracejit-core/src/admission_adaptive.rs.

Revision 3. The rule no longer imports a cross-host cost model. Its estimates are two ceilings
measured on this host by `calibrate_host.py`:

    HOST_HIT_CEILING_NS      the largest per-invocation hit cost measured here
    HOST_PREMIUM_CEILING_NS  the largest measured trace premium C - D here

They are estimates, not bounds: three committed runs of the same matrix differ by up to 69.5 %
(premium) and 36.4 % (hit). A measured premium that is negative is treated as unmeasured.

A per-identity measurement replaces the ceiling once it exists. The rule decides one thing: pay
for a trace now, or run the command directly. It never decides eligibility, never skips a guard and
never changes a record.

    D  measured runtime of this identity (ns)
    C  this identity's measured cold cost, else D + HOST_PREMIUM_CEILING_NS
    H  this identity's measured hit cost, else HOST_HIT_CEILING_NS
    p  reuse rate: (hits + 0.5) / (hits + deopts + 1), a Jeffreys prior of 0.5
    o  invocations of this identity already recorded (hits + skips + deopts)
    l  cost-of-being-wrong margin: the expected gain must beat the premium by 25 %

ADMIT iff every gate passes:

    G1  a direct-cost sample exists
    G2  H < D                              a hit must be cheaper than the native run
    G3  o >= 1                             this identity has been invoked at least twice
    G5  p * (D - H) >= (1 + l) * (C - D)

There is no extrapolation gate: the estimates are host constants and per-identity samples.

G5 assumes the most conservative useful horizon: exactly one more use. A refused invocation pays D.
An admitted one pays C now and H on the next reuse, so the expected gain is p*(D-H) and the loss if
the next use never comes is the trace premium C-D. The margin requires the expected gain to exceed
that loss by 25 %. The general requirement is (C-D)/(p*(D-H)) future reuses; the rule admits only
when one reuse is enough.

When the ceilings refuse an identity that a hit would profit (G2 passes) and that has repeated
(G3 passes), the rule offers one bootstrap trace: a budgeted exploration run that measures this
identity's cold and hit cost. It is charged against a cumulative per-cache budget before it runs and
is never offered twice for the same identity.

`decide_b2_fit` is the revision-1 rule, kept only so its historical result can be reproduced. It is
no longer implemented in Rust.
"""

from __future__ import annotations

import json
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent / "evidence"
# The three committed calibration runs. Their spread is the reason the constants are called
# estimates: the premium moved by up to 69.5 % between them, the hit by up to 36.4 %.
_CALIBRATION_RUNS = [
    json.loads((EVIDENCE / name).read_text())
    for name in ("host_calibration.json", "host_calibration_remeasure.json", "host_calibration_r3.json")
]

# Estimates of this host's costs, in ns. Not bounds: the largest hit and the largest premium of
# the three committed runs, and the smallest hit minimum of the three. A fourth run can move them
# either way. These values mirror the constants in admission_adaptive.rs.
HOST_HIT_CEILING_NS = float(max(run["ceilings"]["hit_ns"] for run in _CALIBRATION_RUNS))
HOST_PREMIUM_CEILING_NS = float(max(run["ceilings"]["premium_ns"] for run in _CALIBRATION_RUNS))
HOST_HIT_MIN_NS = float(min(run["ceilings"]["hit_min_ns"] for run in _CALIBRATION_RUNS))
# The horizon an exploration trace must be able to repay: this many reuses at the optimistic saving
# (run time less the smallest hit). It decides only whether a trace is bought at all.
BOOTSTRAP_HORIZON_REUSES = 10.0

# Cumulative exploration budget per cache, in ns of direct runtime.
BOOTSTRAP_BUDGET_NS = 2_000_000_000

# Jeffreys prior for the reuse rate: half a hit and half a miss. With no samples p = 0.5.
PRIOR_ALPHA = 0.5

# Cost of being wrong: required margin over the premium paid if the reuse never comes.
WRONG_COST_MARGIN = 0.25

# Revision-1 constants, historical benchmark only.
B2_COLD_INTERCEPT_NS = 95.9286e6
B2_COLD_SLOPE = 1.1186
B2_HIT_INTERCEPT_NS = 38.1779e6
B2_HIT_SLOPE = 0.0478
B2_D_MIN_NS = 2.47e6 / 2.0
B2_D_MAX_NS = 611.47e6 * 2.0
B2_HIT_COST_FLOOR_NS = 6.0e6


def reuse_rate(hits: int, deopts: int) -> float:
    return (hits + PRIOR_ALPHA) / (hits + deopts + 2.0 * PRIOR_ALPHA)


def bootstrap_charge_ns(direct_ns: float) -> int:
    """The worst-case charge a bootstrap reserves before it runs."""
    if direct_ns <= 0:
        return 0
    return int(direct_ns + HOST_PREMIUM_CEILING_NS)


def decide(
    *,
    direct_ns: float | None,
    measured_cold_ns: float | None = None,
    measured_hit_ns: float | None = None,
    hits: int = 0,
    skips: int = 0,
    deopts: int = 0,
    budget_ok: bool = True,
) -> dict:
    """Returns {"admit": bool, "bootstrap": bool, "gate": str, "reason": str, "numbers": {...}}."""
    if direct_ns is None or direct_ns <= 0:
        return _refuse("G1", "no measured direct cost for this identity", {}, bootstrap=False)

    # A measured premium is usable only when the trace really cost more than the run. A negative
    # premium is timing noise, not a free win: it is treated as unmeasured, so the ceiling stands
    # and the rule stays conservative instead of admitting on a measurement that says nothing.
    measured_premium = bool(measured_cold_ns) and measured_cold_ns > direct_ns
    cold = float(measured_cold_ns) if measured_premium else direct_ns + HOST_PREMIUM_CEILING_NS
    hit = float(measured_hit_ns) if measured_hit_ns else HOST_HIT_CEILING_NS

    observed = hits + skips + deopts
    p = reuse_rate(hits, deopts)
    numbers = {
        "direct_ms": round(direct_ns / 1e6, 4),
        "cold_ms": round(cold / 1e6, 4),
        "hit_ms": round(hit / 1e6, 4),
        "observed_invocations": observed,
        "reuse_rate": round(p, 4),
    }

    if measured_hit_ns:
        if not hit < direct_ns:
            return _refuse("G2", "a hit is not cheaper than the native run", numbers, bootstrap=False)
    elif direct_ns <= HOST_HIT_MIN_NS:
        return _refuse(
            "G2",
            "shorter than the smallest hit measured on this host, so no repeat can repay a trace",
            numbers,
            bootstrap=False,
        )
    if observed < 1:
        return _refuse("G3", "this identity has not been observed to repeat", numbers, bootstrap=False)

    expected_gain = p * (direct_ns - hit)
    required = (1.0 + WRONG_COST_MARGIN) * (cold - direct_ns)
    numbers["expected_gain_ms"] = round(expected_gain / 1e6, 4)
    numbers["required_gain_ms"] = round(required / 1e6, 4)
    numbers["reuses_required"] = round((cold - direct_ns) / expected_gain, 4) if expected_gain else None
    if expected_gain < required:
        if measured_cold_ns:
            return _refuse(
                "G5",
                "one reuse does not repay this identity's measured trace premium with the 25 % margin",
                numbers,
                bootstrap=False,
            )
        if not budget_ok:
            return _refuse(
                "G5",
                "one reuse does not repay the host premium with the 25 % margin; exploration budget exhausted",
                numbers,
                bootstrap=False,
            )
        # A trace is bought only when it could pay: at the optimistic saving of the run time less
        # the smallest hit measured here, it must repay its charge within the exploration horizon.
        optimistic_saving = BOOTSTRAP_HORIZON_REUSES * (direct_ns - HOST_HIT_MIN_NS)
        if optimistic_saving < bootstrap_charge_ns(direct_ns):
            return _refuse(
                "G5",
                "too short to repay an exploration trace even at the smallest hit measured on this host",
                numbers,
                bootstrap=False,
            )
        return {
            "admit": False,
            "bootstrap": True,
            "gate": "G5",
            "reason": "the host ceilings cannot justify a trace; one budgeted exploration trace would measure this identity",
            "numbers": numbers,
        }
    return {
        "admit": True,
        "bootstrap": False,
        "gate": "G5",
        "reason": "one reuse repays the trace premium with the 25 % margin",
        "numbers": numbers,
    }


def abandonment(
    *,
    direct_ns: float,
    measured_cold_ns: float | None,
    measured_hit_ns: float | None,
    hits: int,
    skips: int,
    deopts: int,
    sample_age_ms: int = 0,
) -> str | None:
    """Why measured evidence retires this record, if it does. Mirrors `abandonment` in Rust.

    One decision per record: the caller stamps it abandoned, and an abandoned record is never
    served and never retraced. The stamp is permanent, so the sample it rests on must be current:
    a sample older than the decision's own 30-day limit retires nothing (`ADMISSION_SAMPLE_TTL_MS`
    in Rust). The simulation judges a sample it has just measured, so its age is zero.
    """
    if sample_age_ms > ADMISSION_SAMPLE_TTL_MS:
        return None
    if not direct_ns or not measured_hit_ns:
        return None
    decision = decide(
        direct_ns=direct_ns,
        measured_cold_ns=measured_cold_ns,
        measured_hit_ns=measured_hit_ns,
        hits=hits,
        skips=skips,
        deopts=deopts,
    )
    if decision["admit"]:
        return None
    if measured_hit_ns >= direct_ns:
        return "the measured hit is not cheaper than the native run"
    if measured_cold_ns and measured_cold_ns > direct_ns:
        return "one reuse does not repay the measured premium with the 25 % margin"
    return None


ADMISSION_SAMPLE_TTL_MS = 30 * 24 * 60 * 60 * 1000


def _refuse(gate: str, reason: str, numbers: dict, *, bootstrap: bool) -> dict:
    return {"admit": False, "bootstrap": bootstrap, "gate": gate, "reason": reason, "numbers": numbers}


def decide_b2_fit(
    *,
    direct_ns: float | None,
    measured_cold_ns: float | None = None,
    measured_hit_ns: float | None = None,
    hits: int = 0,
    skips: int = 0,
    deopts: int = 0,
) -> dict:
    """Revision 1: the imported B2 fit with a 2x extrapolation band and a 6 ms hit floor.

    Historical benchmark only. Revision 2 removed it because the hit regression had R^2 0.097 and
    the fit is not this host's cost model. It is kept so the revision-1 result stays reproducible.
    """
    if direct_ns is None or direct_ns <= 0:
        return _refuse("G1", "no measured direct cost for this identity", {}, bootstrap=False)

    cold = B2_COLD_INTERCEPT_NS + B2_COLD_SLOPE * direct_ns
    if measured_cold_ns:
        cold = max(cold, float(measured_cold_ns))
    hit = B2_HIT_INTERCEPT_NS + B2_HIT_SLOPE * direct_ns
    if measured_hit_ns:
        hit = max(hit, float(measured_hit_ns))
    hit = max(hit, B2_HIT_COST_FLOOR_NS)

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
        return _refuse("G2", "a hit is not cheaper than the native run", numbers, bootstrap=False)
    if observed < 1:
        return _refuse("G3", "this identity has not been observed to repeat", numbers, bootstrap=False)
    if not measured_cold_ns and not (B2_D_MIN_NS <= direct_ns <= B2_D_MAX_NS):
        return _refuse(
            "G4", "native runtime is outside the range the cost model was fitted on", numbers, bootstrap=False
        )

    expected_gain = p * (direct_ns - hit)
    required = (1.0 + WRONG_COST_MARGIN) * (cold - direct_ns)
    numbers["expected_gain_ms"] = round(expected_gain / 1e6, 4)
    numbers["required_gain_ms"] = round(required / 1e6, 4)
    if expected_gain < required:
        return _refuse(
            "G5",
            "one reuse does not repay the trace premium with the 25 % margin",
            numbers,
            bootstrap=False,
        )
    return {
        "admit": True,
        "bootstrap": False,
        "gate": "G5",
        "reason": "one reuse repays the trace premium with the 25 % margin",
        "numbers": numbers,
    }


def decide_late_horizon(
    *,
    direct_ns: float | None,
    measured_cold_ns: float | None = None,
    measured_hit_ns: float | None = None,
    hits: int = 0,
    skips: int = 0,
    deopts: int = 0,
) -> dict:
    """Rejected variant of the revision-1 rule: horizon = the repeats already observed, not one.

    Kept so the negative result can be reproduced. It admits more, but it can admit late in a
    workload: by the time the observed repeats cover the premium, few uses remain to repay it.
    """
    observed = hits + skips + deopts
    admission = decide_b2_fit(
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
            "bootstrap": False,
            "gate": "G5",
            "reason": "late-horizon variant: observed repeats repay the premium",
            "numbers": numbers,
        }
    return admission
