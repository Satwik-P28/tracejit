//! Adaptive admission: decide whether one execution is worth tracing at all.
//!
//! This is an economic pre-trace decision and nothing else. It cannot promote a record, skip a
//! guard, change a classification or alter an output: after it, the ordinary direct or traced path
//! runs unchanged.
//!
//! Revision 1 imported the B2 cost model `C = 95.93 + 1.119 D`, `H = 38.18 + 0.048 D` from the host
//! it was fitted on. The hit regression had R² 0.097 and on this host over-predicted the hit by an
//! order of magnitude, so the rule refused profitable work and no measured sample could correct it.
//! Revision 2 uses measurements of the host the rule runs on (`research/tj-admit-001/calibrate_host.py`,
//! evidence beside it):
//!
//! * [`HOST_HIT_CEILING_NS`] — the largest per-invocation hit cost measured here;
//! * [`HOST_PREMIUM_CEILING_NS`] — the largest measured trace premium `C - D` here;
//! * [`HOST_HIT_MIN_NS`] — the smallest hit measured here. No hit on this host is cheaper than a
//!   native run this short, so no repeat can repay a trace for one.
//!
//! The ceilings are upper bounds over a fixed matrix of representative commands, so they cannot
//! extrapolate and they can only make the rule stricter for an identity the matrix does not cover. A
//! per-identity measurement replaces the ceiling once it exists, and an identity the ceilings refuse
//! may spend one explicitly budgeted exploration trace to obtain it.
//!
//! Inputs, all measured, per invocation of one cache identity:
//!
//! * `D` — measured runtime of this identity (the cache's `direct_ns` sample; none → refuse).
//! * `C` — this identity's measured cold cost, else `D + HOST_PREMIUM_CEILING_NS`.
//! * `H` — this identity's measured hit cost, else `HOST_HIT_CEILING_NS`.
//! * `p` — reuse rate, `(hits + 0.5) / (hits + deopts + 1)`: a Jeffreys prior of 0.5 with no
//!   samples, so the rule never assumes reuse it has not seen.
//! * `o` — recorded invocations of this identity, `hits + skips + deopts`.
//!
//! ADMIT iff every gate passes:
//!
//! * `G1` a direct-cost sample exists;
//! * `G2` `H < D` — a hit must be cheaper than the native run. Before this identity has a measured
//!   hit, `H` is the smallest hit measured on this host: a run shorter than that cannot be repaid
//!   by any repeat. A measured hit that is not cheaper is refused the same way;
//! * `G3` `o >= 1` — this identity has been invoked at least twice;
//! * `G5` `p (D - H) >= (1 + l) (C - D)` with `l = 0.25`.
//!
//! There is no extrapolation gate: the estimates are host constants and per-identity samples, not a
//! fitted line with a domain.
//!
//! `G5` assumes the most conservative useful horizon: exactly one more use. A refused invocation
//! pays `D`. An admitted one pays `C` now and `H` on the next reuse, so the expected gain is
//! `p (D - H)`, and the loss if the next use never comes is the trace premium `C - D`. The margin
//! `l` requires the expected gain to exceed that loss by 25 %. The general requirement is
//! `(C - D) / (p (D - H))` future reuses; the rule admits only when one reuse is enough.
//!
//! A wrong admit therefore loses at most `C - D` per decision. The rule cannot see a workload that
//! stops after the admitted run; that loss is the price of the decision, and
//! `research/tj-admit-001/REPORT.md` states it.

use tracejit_cache::AdmissionCost;

/// Largest per-invocation hit cost measured on this host, in ns: the 16 MiB restore row of
/// `research/tj-admit-001/evidence/host_calibration.json`. An upper bound, never a prediction.
pub const HOST_HIT_CEILING_NS: f64 = 35_606_000.0;
/// Largest measured trace premium `C - D` on this host, in ns, from the same calibration.
pub const HOST_PREMIUM_CEILING_NS: f64 = 29_560_000.0;
/// Smallest hit cost measured on this host, in ns. A native run below this cannot be repaid by any
/// repeat, whatever its hit would be.
pub const HOST_HIT_MIN_NS: f64 = 1_100_000.0;
/// Cumulative exploration budget per cache, in ns of direct runtime. A bootstrap trace is reserved
/// at `D + HOST_PREMIUM_CEILING_NS` before it runs, so the total exploration spend of one cache is
/// bounded by this number even though the estimate before the trace cannot be exact.
pub const BOOTSTRAP_BUDGET_NS: u64 = 2_000_000_000;

/// Jeffreys prior pseudo-count for the reuse rate.
pub const PRIOR_ALPHA: f64 = 0.5;
/// Cost of being wrong: the expected gain must beat the premium by this fraction.
pub const WRONG_COST_MARGIN: f64 = 0.25;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Gate {
    /// No measured direct cost.
    G1,
    /// A hit is not cheaper than the native run.
    G2,
    /// This identity has not been observed to repeat.
    G3,
    /// One reuse does not repay the trace premium with the margin.
    G5,
}

impl Gate {
    pub fn name(self) -> &'static str {
        match self {
            Gate::G1 => "G1",
            Gate::G2 => "G2",
            Gate::G3 => "G3",
            Gate::G5 => "G5",
        }
    }
}

#[derive(Clone, Debug)]
pub struct AdaptiveDecision {
    pub admit: bool,
    /// The identity has measured `D`, has repeated, would profit from a hit, and the host ceilings
    /// cannot justify a trace. It may spend one budgeted exploration trace to measure `C` and `H`.
    pub bootstrap: bool,
    pub gate: Gate,
    pub direct_ns: f64,
    pub predicted_cold_ns: f64,
    pub predicted_hit_ns: f64,
    pub reuse_rate: f64,
    pub observed_invocations: u64,
    pub expected_gain_ns: f64,
    pub required_gain_ns: f64,
}

impl AdaptiveDecision {
    /// One line for `decision_reason`. It is an explanation, never program output.
    pub fn reason(&self) -> String {
        if self.admit {
            format!(
                "adaptive admission: one reuse repays the trace premium with the 25 % margin \
                 (D {:.2} ms, C {:.2} ms, H {:.2} ms, p {:.3}, observed {})",
                self.direct_ns / 1e6,
                self.predicted_cold_ns / 1e6,
                self.predicted_hit_ns / 1e6,
                self.reuse_rate,
                self.observed_invocations
            )
        } else {
            format!(
                "adaptive admission refused at {} (D {:.2} ms, C {:.2} ms, H {:.2} ms, p {:.3}, \
                 observed {}, gain {:.2} ms, required {:.2} ms)",
                self.gate.name(),
                self.direct_ns / 1e6,
                self.predicted_cold_ns / 1e6,
                self.predicted_hit_ns / 1e6,
                self.reuse_rate,
                self.observed_invocations,
                self.expected_gain_ns / 1e6,
                self.required_gain_ns / 1e6
            )
        }
    }

    /// The reason recorded on a bootstrap trace.
    pub fn bootstrap_reason(&self) -> String {
        format!(
            "adaptive admission: one budgeted exploration trace measures this identity's cold and \
             hit cost (ceilings D {:.2} ms could not justify it: gain {:.2} ms, required {:.2} ms)",
            self.direct_ns / 1e6,
            self.expected_gain_ns / 1e6,
            self.required_gain_ns / 1e6
        )
    }
}

/// The worst-case charge a bootstrap trace reserves before it runs: the measured direct cost plus
/// the largest premium measured on this host.
pub fn bootstrap_charge_ns(direct_ns: f64) -> u64 {
    if direct_ns <= 0.0 {
        return 0;
    }
    u64::try_from((direct_ns + HOST_PREMIUM_CEILING_NS) as u128).unwrap_or(u64::MAX)
}

pub fn reuse_rate(hits: u64, deopts: u64) -> f64 {
    (hits as f64 + PRIOR_ALPHA) / (hits.saturating_add(deopts) as f64 + 2.0 * PRIOR_ALPHA)
}

/// The admission decision. `None` means the cache holds no cost sample for this identity.
pub fn decide(cost: Option<&AdmissionCost>) -> AdaptiveDecision {
    let Some(cost) = cost else {
        return refuse(Gate::G1, 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0);
    };
    if cost.direct_ns == 0 {
        return refuse(Gate::G1, 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0);
    }

    let direct = cost.direct_ns as f64;
    // A measurement of this identity replaces the host ceiling: it is the same quantity, on the
    // same host, for the identity the decision is about.
    let cold = if cost.cold_ns > 0 {
        cost.cold_ns as f64
    } else {
        direct + HOST_PREMIUM_CEILING_NS
    };
    let measured_hit = cost.hit_ns > 0;
    let hit = if measured_hit {
        cost.hit_ns as f64
    } else {
        HOST_HIT_CEILING_NS
    };
    let observed = cost
        .hits
        .saturating_add(cost.skips)
        .saturating_add(cost.deopts);
    let p = reuse_rate(cost.hits, cost.deopts);

    let mut decision = AdaptiveDecision {
        admit: false,
        bootstrap: false,
        gate: Gate::G5,
        direct_ns: direct,
        predicted_cold_ns: cold,
        predicted_hit_ns: hit,
        reuse_rate: p,
        observed_invocations: observed,
        expected_gain_ns: 0.0,
        required_gain_ns: 0.0,
    };

    // With a measured hit, the comparison is exact. Without one, only a run shorter than every hit
    // measured on this host is refused here: for anything longer, a cheap hit is still possible and
    // the conservative estimate below (or a bootstrap trace) decides.
    if measured_hit {
        if hit >= direct {
            decision.gate = Gate::G2;
            return decision;
        }
    } else if direct <= HOST_HIT_MIN_NS {
        decision.gate = Gate::G2;
        return decision;
    }
    if observed < 1 {
        decision.gate = Gate::G3;
        return decision;
    }

    // `hit < direct` was checked above, so the denominator cannot be zero.
    let expected_gain = p * (direct - hit);
    let required_gain = (1.0 + WRONG_COST_MARGIN) * (cold - direct);
    decision.expected_gain_ns = expected_gain;
    decision.required_gain_ns = required_gain;
    decision.admit = expected_gain >= required_gain;
    decision.gate = Gate::G5;
    // The ceilings estimate costs, not this identity's costs. When they refuse an identity that a
    // hit would profit (G2) and that has repeated (G3), one measured trace can settle it. Once the
    // identity has a cold sample the question is answered, so a bootstrap happens at most once.
    decision.bootstrap = !decision.admit && cost.cold_ns == 0;
    decision
}

#[allow(clippy::too_many_arguments)]
fn refuse(
    gate: Gate,
    direct: f64,
    cold: f64,
    hit: f64,
    p: f64,
    observed: u64,
    gain: f64,
    required: f64,
) -> AdaptiveDecision {
    AdaptiveDecision {
        admit: false,
        bootstrap: false,
        gate,
        direct_ns: direct,
        predicted_cold_ns: cold,
        predicted_hit_ns: hit,
        reuse_rate: p,
        observed_invocations: observed,
        expected_gain_ns: gain,
        required_gain_ns: required,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cost(direct_ms: f64, hits: u64, skips: u64, deopts: u64) -> AdmissionCost {
        AdmissionCost {
            direct_ns: (direct_ms * 1e6) as u64,
            hit_ns: 0,
            cold_ns: 0,
            hits,
            skips,
            deopts,
            updated_ms: 0,
        }
    }

    #[test]
    fn the_constants_match_the_committed_calibration() {
        let calibration: serde_json::Value = serde_json::from_str(include_str!(
            "../../../research/tj-admit-001/evidence/host_calibration.json"
        ))
        .expect("calibration JSON");
        let hit = calibration["ceilings"]["hit_ns"]
            .as_u64()
            .expect("hit ceiling");
        let premium = calibration["ceilings"]["premium_ns"]
            .as_u64()
            .expect("premium ceiling");
        let floor = calibration["ceilings"]["hit_min_ns"]
            .as_u64()
            .expect("hit minimum");
        assert_eq!(hit as f64, HOST_HIT_CEILING_NS, "hit ceiling drifted");
        assert_eq!(
            premium as f64, HOST_PREMIUM_CEILING_NS,
            "premium ceiling drifted"
        );
        assert_eq!(floor as f64, HOST_HIT_MIN_NS, "hit minimum drifted");
    }

    #[test]
    fn no_cost_sample_is_g1() {
        let decision = decide(None);
        assert!(!decision.admit);
        assert!(!decision.bootstrap);
        assert_eq!(decision.gate, Gate::G1);
    }

    #[test]
    fn a_run_shorter_than_every_measured_hit_is_refused_at_g2() {
        // 0.5 ms native: shorter than the smallest hit measured on this host, so no repeat repays
        // a trace. Refused even though it has repeated, and no bootstrap is offered.
        let decision = decide(Some(&cost(0.5, 5, 20, 0)));
        assert!(!decision.admit, "{decision:?}");
        assert!(!decision.bootstrap, "a bootstrap cannot make a hit cheaper");
        assert_eq!(decision.gate, Gate::G2);
    }

    #[test]
    fn a_measured_hit_dearer_than_the_run_is_refused_without_a_bootstrap() {
        let mut sample = cost(20.0, 0, 1, 0);
        sample.hit_ns = 25_000_000;
        let decision = decide(Some(&sample));
        assert!(!decision.admit, "{decision:?}");
        assert!(!decision.bootstrap, "the hit is already measured and dear");
        assert_eq!(decision.gate, Gate::G2);
    }

    #[test]
    fn an_identity_not_observed_to_repeat_is_refused() {
        let decision = decide(Some(&cost(600.0, 0, 0, 0)));
        assert!(!decision.admit);
        assert!(!decision.bootstrap);
        assert_eq!(decision.gate, Gate::G3);
    }

    #[test]
    fn a_runtime_far_above_the_historical_fit_range_is_decided_locally() {
        // 5 s is eight times the largest row the B2 fit ever saw. Revision 1 refused it unless a
        // cold sample existed; the local ceilings have no domain, so it is decided on its costs.
        let decision = decide(Some(&cost(5_000.0, 1, 1, 0)));
        assert_ne!(decision.gate, Gate::G1);
        assert!(decision.admit, "{decision:?}");
    }

    #[test]
    fn a_win_at_the_hit_ceiling_is_admitted() {
        // The ceilings admit only above 35.606 + 2.5 x 29.56 = 109.5 ms. At 120 ms, one reuse is
        // enough: 0.5 (120 - 35.606) = 42.2 ms against 1.25 x 29.56 = 36.95 ms.
        let decision = decide(Some(&cost(120.0, 0, 1, 0)));
        assert!(decision.admit, "{decision:?}");
        assert_eq!(decision.reuse_rate, 0.5);
        assert!(!decision.bootstrap);
    }

    #[test]
    fn a_marginal_identity_is_offered_one_bootstrap_trace() {
        // D 40 ms: a hit would be cheaper (G2 passes) and the identity has repeated (G3 passes),
        // but 0.5 (40 - 24.311) = 7.84 ms does not repay 17.23 ms.
        let decision = decide(Some(&cost(40.0, 0, 1, 0)));
        assert!(!decision.admit, "{decision:?}");
        assert!(decision.bootstrap, "{decision:?}");
        assert_eq!(decision.gate, Gate::G5);
    }

    #[test]
    fn a_measured_hit_sample_replaces_the_ceiling() {
        // 80 ms cannot be admitted at the ceiling (0.5 (80 - 35.606) = 22.2 ms < 36.95 ms), but
        // this identity's own measured 1 ms hit makes one reuse worth it. The replacement is
        // load-bearing: the same inputs bootstrap without it.
        let at_ceiling = decide(Some(&cost(80.0, 0, 1, 0)));
        assert!(!at_ceiling.admit && at_ceiling.bootstrap, "{at_ceiling:?}");
        let mut sample = cost(80.0, 0, 1, 0);
        sample.hit_ns = 1_000_000;
        let decision = decide(Some(&sample));
        assert!(decision.admit, "{decision:?}");
        assert_eq!(decision.predicted_hit_ns, 1_000_000.0);
        assert!(!decision.bootstrap);
    }

    #[test]
    fn a_measured_cold_sample_ends_the_bootstrap() {
        let mut sample = cost(40.0, 0, 1, 0);
        // This identity's own trace costs 20 ms over its direct run, so the question is answered:
        // no bootstrap is offered again, and the measured premium is what the margin tests.
        sample.cold_ns = 60_000_000;
        let decision = decide(Some(&sample));
        assert!(!decision.admit, "{decision:?}");
        assert!(
            !decision.bootstrap,
            "the identity has already been traced once"
        );
        assert_eq!(decision.predicted_cold_ns, 60_000_000.0);
    }

    #[test]
    fn a_measured_expensive_hit_is_refused_even_on_a_large_command() {
        let mut sample = cost(610.0, 0, 1, 0);
        sample.hit_ns = 700_000_000;
        let decision = decide(Some(&sample));
        assert_eq!(decision.gate, Gate::G2);
        assert!(!decision.bootstrap);
    }

    #[test]
    fn observed_deopts_lower_the_reuse_rate_and_can_refuse_a_win() {
        let mut sample = cost(70.0, 1, 0, 8);
        sample.cold_ns = 85_000_000;
        let decision = decide(Some(&sample));
        assert!(!decision.admit, "{decision:?}");
        assert_eq!(decision.gate, Gate::G5);
        assert!(decision.reuse_rate < 0.2, "{decision:?}");
    }

    #[test]
    fn the_margin_is_load_bearing() {
        // p = 0.5. Find the D where one reuse breaks even exactly against the host ceilings: the
        // 25 % margin must refuse it.
        let mut d = HOST_HIT_CEILING_NS / 1e6 + 0.01;
        while d < 200.0 {
            let direct = d * 1e6;
            let gain = 0.5 * (direct - HOST_HIT_CEILING_NS);
            let premium = HOST_PREMIUM_CEILING_NS;
            if (gain - premium).abs() < 0.05e6 {
                let decision = decide(Some(&cost(d, 0, 1, 0)));
                assert!(
                    !decision.admit,
                    "a bare break-even must not be admitted: {decision:?}"
                );
                return;
            }
            d += 0.001;
        }
        panic!("no break-even native runtime found in the search window");
    }

    #[test]
    fn the_reuse_rate_has_a_jeffreys_prior() {
        assert_eq!(reuse_rate(0, 0), 0.5);
        assert!(reuse_rate(0, 4) < 0.2);
        assert!(reuse_rate(9, 0) > 0.9);
    }

    #[test]
    fn a_bootstrap_charge_covers_the_worst_measured_premium() {
        let charge = bootstrap_charge_ns(HOST_HIT_CEILING_NS);
        assert_eq!(charge as f64, HOST_HIT_CEILING_NS + HOST_PREMIUM_CEILING_NS);
        assert_eq!(bootstrap_charge_ns(0.0), 0);
    }
}
