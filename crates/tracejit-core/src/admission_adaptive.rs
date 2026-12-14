//! Adaptive admission: decide whether one execution is worth tracing at all.
//!
//! This is an economic pre-trace decision and nothing else. It cannot promote a record, skip a
//! guard, change a classification or alter an output: after it, the ordinary direct or traced path
//! runs unchanged. The rule is derived from the B2 end-to-end cost model
//! (`research/b2-e2e-cost-model.md`) and is evaluated offline row by row in
//! `research/tj-admit-001/`.
//!
//! Inputs, all measured or fitted:
//!
//! * `D` — measured native runtime of this identity (the cache's `direct_ns` sample).
//! * `C` — predicted cold traced cost, `95.9286 + 1.1186 D` ms, or a measured cold sample.
//! * `H` — predicted hit cost, `38.1779 + 0.0478 D` ms, or a measured hit sample, floored at 6 ms.
//! * `p` — reuse rate, `(hits + 0.5) / (hits + deopts + 1)`: a Jeffreys prior of 0.5 with no
//!   samples, so the rule never assumes reuse it has not seen.
//! * `o` — recorded invocations of this identity, `hits + skips + deopts`.
//!
//! ADMIT iff every gate passes:
//!
//! * `G1` a direct-cost sample exists;
//! * `G2` `H < D` — a hit must be cheaper than the native run;
//! * `G3` `o >= 1` — this identity has been invoked at least twice;
//! * `G4` `D` is inside the fitted range, or the cold cost was measured;
//! * `G5` `p (D - H) >= (1 + l) (C - D)` with `l = 0.25`.
//!
//! `G5` assumes the most conservative useful horizon: exactly one more use. A refused invocation
//! pays `D`. An admitted one pays `C` now and `H` on the next reuse, so the expected gain is
//! `p (D - H)`, and the loss if the next use never comes is the trace premium `C - D`. The margin
//! `l` requires the expected gain to exceed that loss by 25 %. The general requirement is
//! `r * (C - D) / (p (D - H))` future reuses; the rule admits only when one reuse is enough.
//!
//! A wrong admit therefore loses at most `C - D`. The rule cannot see a workload that stops after
//! the admitted run; that loss is the price of the decision, and `research/tj-admit-001/REPORT.md`
//! states it.

use tracejit_cache::AdmissionCost;

/// B2 ordinary least squares fit, cold traced cost: `C = a + b D`, in nanoseconds and ms.
pub const B2_COLD_INTERCEPT_NS: f64 = 95_928_600.0;
pub const B2_COLD_SLOPE: f64 = 1.1186;
/// B2 ordinary least squares fit, warm hit cost: `H = a + b D`.
pub const B2_HIT_INTERCEPT_NS: f64 = 38_177_900.0;
pub const B2_HIT_SLOPE: f64 = 0.0478;
/// Native-runtime range the fit may be extrapolated over, rounded to 0.01 ms: twice the measured
/// range of the 20 rows (2.47 ms to 611.47 ms). The doubled bound is a stated tolerance for an
/// affine fit, not a measured limit. Beyond it the rule refuses unless a cold sample exists.
pub const B2_FIT_MIN_DIRECT_NS: f64 = 2_470_000.0 / 2.0;
pub const B2_FIT_MAX_DIRECT_NS: f64 = 611_470_000.0 * 2.0;
/// A hit costs at least process start, identity, lookup and guard work.
pub const HIT_COST_FLOOR_NS: f64 = 6_000_000.0;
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
    /// The native runtime is outside the range the cost model was fitted on.
    G4,
    /// One reuse does not repay the trace premium with the margin.
    G5,
}

impl Gate {
    pub fn name(self) -> &'static str {
        match self {
            Gate::G1 => "G1",
            Gate::G2 => "G2",
            Gate::G3 => "G3",
            Gate::G4 => "G4",
            Gate::G5 => "G5",
        }
    }
}

#[derive(Clone, Debug)]
pub struct AdaptiveDecision {
    pub admit: bool,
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
}

pub fn predicted_cold_ns(direct_ns: f64) -> f64 {
    B2_COLD_INTERCEPT_NS + B2_COLD_SLOPE * direct_ns
}

pub fn predicted_hit_ns(direct_ns: f64) -> f64 {
    B2_HIT_INTERCEPT_NS + B2_HIT_SLOPE * direct_ns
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
    let mut cold = predicted_cold_ns(direct);
    if cost.cold_ns > 0 {
        cold = cold.max(cost.cold_ns as f64);
    }
    let mut hit = predicted_hit_ns(direct).max(HIT_COST_FLOOR_NS);
    if cost.hit_ns > 0 {
        hit = hit.max(cost.hit_ns as f64);
    }
    let observed = cost
        .hits
        .saturating_add(cost.skips)
        .saturating_add(cost.deopts);
    let p = reuse_rate(cost.hits, cost.deopts);

    let mut decision = AdaptiveDecision {
        admit: false,
        gate: Gate::G5,
        direct_ns: direct,
        predicted_cold_ns: cold,
        predicted_hit_ns: hit,
        reuse_rate: p,
        observed_invocations: observed,
        expected_gain_ns: 0.0,
        required_gain_ns: 0.0,
    };

    if hit >= direct {
        decision.gate = Gate::G2;
        return decision;
    }
    if observed < 1 {
        decision.gate = Gate::G3;
        return decision;
    }
    if cost.cold_ns == 0 && !(B2_FIT_MIN_DIRECT_NS..=B2_FIT_MAX_DIRECT_NS).contains(&direct) {
        decision.gate = Gate::G4;
        return decision;
    }

    // `hit < direct` was checked above, so the denominator cannot be zero.
    let expected_gain = p * (direct - hit);
    let required_gain = (1.0 + WRONG_COST_MARGIN) * (cold - direct);
    decision.expected_gain_ns = expected_gain;
    decision.required_gain_ns = required_gain;
    decision.admit = expected_gain >= required_gain;
    decision.gate = Gate::G5;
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
    fn no_cost_sample_is_g1() {
        let decision = decide(None);
        assert!(!decision.admit);
        assert_eq!(decision.gate, Gate::G1);
    }

    #[test]
    fn a_hit_that_is_not_cheaper_than_the_native_run_is_refused() {
        // 3 ms native: the predicted hit is above 38 ms (B2), so no repeat count repays it.
        let decision = decide(Some(&cost(3.0, 5, 20, 0)));
        assert!(!decision.admit);
        assert_eq!(decision.gate, Gate::G2);
    }

    #[test]
    fn an_identity_not_observed_to_repeat_is_refused() {
        let decision = decide(Some(&cost(600.0, 0, 0, 0)));
        assert!(!decision.admit);
        assert_eq!(decision.gate, Gate::G3);
    }

    #[test]
    fn an_extrapolated_native_runtime_is_refused_without_a_cold_sample() {
        let decision = decide(Some(&cost(2_000.0, 0, 1, 0)));
        assert!(!decision.admit);
        assert_eq!(decision.gate, Gate::G4);
    }

    #[test]
    fn the_fit_tolerance_covers_twice_the_measured_range() {
        // 620 ms is just past the largest fitted row (611.47 ms); the doubling tolerance admits
        // it to G5 rather than refusing it as an extrapolation.
        let decision = decide(Some(&cost(620.0, 0, 1, 0)));
        assert_ne!(decision.gate, Gate::G4, "{decision:?}");
        assert!(decision.admit, "{decision:?}");
    }

    #[test]
    fn a_measured_cold_sample_lifts_the_extrapolation_gate() {
        let mut sample = cost(2_000.0, 0, 1, 0);
        sample.cold_ns = 2_400_000_000;
        let decision = decide(Some(&sample));
        assert_ne!(decision.gate, Gate::G4);
        assert!(decision.admit, "{decision:?}");
    }

    #[test]
    fn the_committed_gcc_noopt_row_is_refused() {
        // B2 row: D 73.28, C 365.46, H 70.98 ms; ten recorded invocations, never repaid.
        let decision = decide(Some(&cost(73.28, 0, 9, 0)));
        assert!(!decision.admit);
        assert_eq!(decision.gate, Gate::G5);
    }

    #[test]
    fn an_expensive_clear_win_is_admitted_after_one_repeat() {
        // B2 row gcc-cc-heavy-tu: D 610.11, C 806.31, H 86.35 ms.
        let decision = decide(Some(&cost(610.11, 0, 1, 0)));
        assert!(decision.admit, "{decision:?}");
        assert_eq!(decision.reuse_rate, 0.5);
    }

    #[test]
    fn observed_deopts_lower_the_reuse_rate_and_can_refuse_a_win() {
        let mut sample = cost(610.11, 1, 0, 8);
        assert!(sample.hit_ns == 0);
        let decision = decide(Some(&sample));
        assert!(!decision.admit, "{decision:?}");
        assert_eq!(decision.gate, Gate::G5);
        // A measured cheap hit lifts the estimate again but the reuse record still refuses it.
        sample.hit_ns = 60_000_000;
        let decision = decide(Some(&sample));
        assert!(!decision.admit, "{decision:?}");
    }

    #[test]
    fn a_measured_expensive_hit_is_refused_even_on_a_large_command() {
        let mut sample = cost(610.11, 0, 1, 0);
        sample.hit_ns = 700_000_000;
        let decision = decide(Some(&sample));
        assert_eq!(decision.gate, Gate::G2);
    }

    #[test]
    fn the_margin_is_load_bearing() {
        // p = 0.5. Choose D so that the gain equals the premium exactly: the margin refuses it.
        // gain = 0.5 (D - H(D)); premium = C(D) - D. Solve numerically for D.
        let mut d = 100.0;
        while d < 1_000.0 {
            let direct = d * 1e6;
            let hit = predicted_hit_ns(direct).max(HIT_COST_FLOOR_NS);
            let gain = 0.5 * (direct - hit);
            let premium = predicted_cold_ns(direct) - direct;
            if (gain - premium).abs() < 0.5e6 {
                let decision = decide(Some(&cost(d, 0, 1, 0)));
                assert!(
                    !decision.admit,
                    "a bare break-even must not be admitted: {decision:?}"
                );
                return;
            }
            d += 0.01;
        }
        panic!("no break-even native runtime found in the search window");
    }

    #[test]
    fn the_reuse_rate_has_a_jeffreys_prior() {
        assert_eq!(reuse_rate(0, 0), 0.5);
        assert!(reuse_rate(0, 4) < 0.2);
        assert!(reuse_rate(9, 0) > 0.9);
    }
}
