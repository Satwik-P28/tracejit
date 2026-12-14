//! Adaptive admission: decide whether one execution is worth tracing at all.
//!
//! This is an economic pre-trace decision and nothing else. It cannot promote a record, skip a
//! guard, change a classification or alter an output: after it, the ordinary direct or traced path
//! runs unchanged.
//!
//! Revision 1 imported the B2 cost model `C = 95.93 + 1.119 D`, `H = 38.18 + 0.048 D` from the host
//! it was fitted on. The hit regression had R² 0.097 and on this host over-predicted the hit by an
//! order of magnitude, so the rule refused profitable work and no measured sample could correct it.
//! Revision 2 replaced the fit with measurements of the host the rule runs on
//! (`research/tj-admit-001/calibrate_host.py`, evidence beside it):
//!
//! * [`HOST_HIT_CEILING_NS`] — the largest per-invocation hit cost measured here;
//! * [`HOST_PREMIUM_CEILING_NS`] — the largest measured trace premium `C - D` here;
//! * [`HOST_HIT_MIN_NS`] — the smallest hit measured here. No hit on this host is cheaper than a
//!   native run this short, so no repeat can repay a trace for one.
//!
//! **These are estimates, not bounds.** Three committed runs of the same matrix measured:
//!
//! | run | tracejit sha256 | hit | premium | smallest hit |
//! | --- | --- | ---: | ---: | ---: |
//! | 1 (`host_calibration.json`) | `68a26360…` | 35.606 ms | 29.560 ms | 1.100 ms |
//! | 2 (`host_calibration_remeasure.json`) | `a03b955e…` | 22.652 ms | 9.020 ms | 0.919 ms |
//! | 3 (`host_calibration_r3.json`) | this build | 29.028 ms | 14.942 ms | 0.979 ms |
//!
//! The premium moved 69.5 % and the hit 36.4 % between runs, and a fourth run can move them either
//! way. The constants are the largest hit and premium of the three runs and the smallest hit
//! minimum; the unit test derives them from the three evidence files, so the table cannot drift from
//! the code. An identity the estimates refuse may therefore be a profitable trace measured on a bad
//! day: the exploration trace exists for that case, and a per-identity measurement replaces the
//! estimate as soon as it exists. When the estimates are too low the rule is eager for an identity
//! it has not measured; the 25 % margin on `G5` and the per-identity measurement limit that
//! exposure, and the bootstrap is charged against a fixed budget.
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
//!
//! Revision 3 adds one bound after a trace. The first hit served from a record measures `H`, so the
//! rule can judge the record on measurement. If it refuses — the hit is not cheaper than the run, or
//! one reuse of the measured hit cannot repay the measured premium with the margin — the caller
//! stamps the record abandoned ([`abandonment`]). An abandoned record is never served and never
//! retraced, so the decision is taken at most once per record and cannot oscillate. The cost of a
//! bad bootstrap is therefore bounded by the premium it paid plus the hits served before the stamp.
//!
//! Revision 4 makes that bound true when the stamp cannot be written. The stamp is a SQLite write,
//! and a cache that reads but cannot write (a full disk, a read-only file system) refuses it. The
//! cache remembers such a refusal for the life of the process, so the record is still refused
//! there: one process serves it at most once. The memory is not durable, so while the write keeps
//! failing a later process can serve the record once more; the record states that limit rather than
//! claiming a bound the storage cannot hold. Two smaller corrections come with it: every measuring
//! policy honours the stamp (it belongs to the record, not to `adaptive`), and the sample the stamp
//! rests on is subject to the same 30-day limit as the decision itself
//! ([`ADMISSION_SAMPLE_TTL_MS`]).

use tracejit_cache::AdmissionCost;

/// Largest per-invocation hit cost measured on this host in any of the three committed runs, in ns:
/// the 16 MiB restore row of run 1 (35.606 ms; runs 2 and 3 measured 22.652 and 29.028 ms).
/// An estimate of this host's cost, never a bound and never a prediction.
pub const HOST_HIT_CEILING_NS: f64 = 35_606_000.0;
/// Largest measured trace premium `C - D` in any of the three committed runs, in ns: 29.560 ms in
/// run 1, against 9.020 ms in run 2 and 14.942 ms in run 3. An estimate, never a bound.
pub const HOST_PREMIUM_CEILING_NS: f64 = 29_560_000.0;
/// Smallest hit cost measured in any of the three committed runs, in ns: 0.919 ms (run 2); runs 1
/// and 3 measured 1.100 and 0.979 ms. A native run below this cannot be repaid by any repeat,
/// whatever its hit would be. Revision 2 used 1.100 ms, which was not the smallest measurement.
pub const HOST_HIT_MIN_NS: f64 = 919_000.0;
/// The horizon an exploration trace must be able to repay: this many reuses, at the optimistic
/// saving of the run time less the smallest hit measured here. It answers one question only — could
/// this trace ever pay? — so that a millisecond command is not handed a trace that costs thirty
/// times its run. The admission decision itself is unchanged.
pub const BOOTSTRAP_HORIZON_REUSES: f64 = 10.0;
/// Cumulative exploration budget per cache, in ns of direct runtime. A bootstrap trace is reserved
/// at `D + HOST_PREMIUM_CEILING_NS` before it runs, so the total exploration spend of one cache is
/// bounded by this number even though the estimate before the trace cannot be exact.
pub const BOOTSTRAP_BUDGET_NS: u64 = 2_000_000_000;

/// The oldest cost sample the rule or the abandonment judgement will use, in ms. A sample older
/// than this is discarded: an estimate this old says nothing about this host today, and the stamp
/// is permanent, so the number it rests on must be current.
pub const ADMISSION_SAMPLE_TTL_MS: u128 = 30 * 24 * 60 * 60 * 1000;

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

/// Why measured evidence retires this record, if it does.
///
/// Two measured situations retire a record. The first is a hit that is not cheaper than the native
/// run: every later hit would lose again. The second is a record whose measured premium one reuse
/// of its measured hit cannot repay with the margin — a record the rule would refuse if it were
/// deciding fresh. `write-16m` is that case on this host (a 35.61 ms hit over a 43.99 ms run, after
/// a 29.56 ms premium).
///
/// Retiring such a record has a cost and the record states it: the premium is already paid, so
/// serving the hit would still save the difference on every later use. The rule retires it anyway,
/// because its own test says one reuse must repay, and an opt-in policy that cannot drop a record
/// has no way back from a trace it would not take today. Either way the loss is bounded: with the
/// stamp it is one premium plus the hits served before it, and without it the record keeps serving
/// an identity the policy refused.
///
/// The decision is taken once per record: the caller stamps the record abandoned, and an abandoned
/// record is never served and never retraced, so the choice cannot oscillate. That one-way stamp
/// is the bound on reconsideration; when its write is refused, the cache refuses the record in
/// memory for the life of the process instead.
///
/// `now_ms` is the current time, used for one purpose: a sample older than
/// [`ADMISSION_SAMPLE_TTL_MS`] is not judged, because the stamp is permanent and a stale number
/// must not end a record for good.
pub fn abandonment(cost: &AdmissionCost, now_ms: u128) -> Option<String> {
    if now_ms.saturating_sub(cost.updated_ms) > ADMISSION_SAMPLE_TTL_MS {
        return None;
    }
    if cost.direct_ns == 0 || cost.hit_ns == 0 || decide(Some(cost)).admit {
        return None;
    }
    if cost.hit_ns >= cost.direct_ns {
        return Some(format!(
            "the measured hit ({:.2} ms) is not cheaper than the native runtime ({:.2} ms)",
            cost.hit_ns as f64 / 1e6,
            cost.direct_ns as f64 / 1e6
        ));
    }
    // A measured premium that one reuse cannot repay. The trace is already paid, so this is a
    // policy choice, not a recovery: the record is retired so that the policy stops serving an
    // identity its own one-reuse test refuses. `research/tj-admit-001/REPORT.md` states what it
    // costs on `write-16m` and why the loss is bounded either way.
    if cost.cold_ns > cost.direct_ns {
        return Some(format!(
            "one reuse of the measured hit ({:.2} ms) does not repay the measured premium \
             ({:.2} ms over the native runtime) with the 25 % margin",
            cost.hit_ns as f64 / 1e6,
            (cost.cold_ns - cost.direct_ns) as f64 / 1e6
        ));
    }
    None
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
    // A measurement of this identity replaces the host estimate, but only when it says something.
    // A measured cold cost at or below the measured native run is timing noise, not a free win:
    // two timings on a shared machine can cross. It is treated as unmeasured, so the estimate
    // stands and the rule stays conservative instead of admitting on a measurement that only
    // reports noise.
    let cold = if cost.cold_ns > cost.direct_ns {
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
    // The estimates describe this host, not this identity. When they refuse an identity that a hit
    // would profit (G2) and that has repeated (G3), one measured trace can settle it. Once the
    // identity has a cold sample the question is answered, so a bootstrap happens at most once.
    //
    // A trace is offered only when it could pay: at the optimistic saving of the run time less the
    // smallest hit measured here, it must repay its charge within a fixed number of reuses. Below
    // that, exploration costs far more than the command can ever save — a 1 ms run would be handed
    // a 30 ms trace — and the run is refused with a stated reason instead.
    let optimistic_saving = BOOTSTRAP_HORIZON_REUSES * (direct - HOST_HIT_MIN_NS);
    decision.bootstrap = !decision.admit
        && cost.cold_ns == 0
        && optimistic_saving >= bootstrap_charge_ns(direct) as f64;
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

    /// A fixed clock for the tests, so a sample can be fresh or stale on purpose.
    const TEST_NOW_MS: u128 = 1_700_000_000_000;

    fn cost(direct_ms: f64, hits: u64, skips: u64, deopts: u64) -> AdmissionCost {
        AdmissionCost {
            direct_ns: (direct_ms * 1e6) as u64,
            hit_ns: 0,
            cold_ns: 0,
            hits,
            skips,
            deopts,
            updated_ms: TEST_NOW_MS,
        }
    }

    /// B17: the constants are the largest hit and premium and the smallest hit minimum of the three
    /// committed runs, and this test derives them from the three evidence files. Pinning them makes
    /// them look like facts; keeping the spread of the runs in the module table above is what keeps
    /// them estimates.
    #[test]
    fn the_constants_are_the_spread_of_the_three_committed_runs() {
        let runs = [
            include_str!("../../../research/tj-admit-001/evidence/host_calibration.json"),
            include_str!("../../../research/tj-admit-001/evidence/host_calibration_remeasure.json"),
            include_str!("../../../research/tj-admit-001/evidence/host_calibration_r3.json"),
        ]
        .map(|text| serde_json::from_str::<serde_json::Value>(text).expect("calibration JSON"));
        let field = |run: &serde_json::Value, name: &str| {
            run["ceilings"][name].as_u64().expect(name) as f64
        };
        let hit = runs
            .iter()
            .map(|run| field(run, "hit_ns"))
            .fold(f64::NEG_INFINITY, f64::max);
        let premium = runs
            .iter()
            .map(|run| field(run, "premium_ns"))
            .fold(f64::NEG_INFINITY, f64::max);
        let floor = runs
            .iter()
            .map(|run| field(run, "hit_min_ns"))
            .fold(f64::INFINITY, f64::min);
        assert_eq!(hit, HOST_HIT_CEILING_NS, "hit estimate drifted");
        assert_eq!(premium, HOST_PREMIUM_CEILING_NS, "premium estimate drifted");
        assert_eq!(floor, HOST_HIT_MIN_NS, "hit minimum drifted");
        // The spread is the reason for the word "estimate": the runs disagree, in both directions.
        let premium_values = runs
            .iter()
            .map(|run| field(run, "premium_ns"))
            .collect::<Vec<_>>();
        assert!(
            premium_values.iter().any(|value| *value < premium * 0.5),
            "at least one run must show the premium far below the estimate"
        );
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
        // but 0.5 (40 - 35.606) = 2.20 ms does not repay 36.95 ms, and 19.54 ms could.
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

    /// B18: the identity-level counterpart of the negative-premium rows. Run 1 of the calibration
    /// measured `spin-90ms` at 41.044 ms traced against 48.368 ms native (`-7.324 ms` premium).
    /// Two timings can cross, so such a sample is noise: it must not become "the trace is free"
    /// and admit with no margin.
    #[test]
    fn a_negative_measured_premium_is_treated_as_unmeasured() {
        let mut sample = cost(48.4, 0, 1, 0);
        sample.cold_ns = 41_000_000; // below the measured native run: noise, not a premium
        let decision = decide(Some(&sample));
        assert!(
            !decision.admit,
            "a negative measured premium must not admit: {decision:?}"
        );
        assert!(
            (decision.predicted_cold_ns - (48_400_000.0 + HOST_PREMIUM_CEILING_NS)).abs() < 1.0,
            "the estimate must stand: {decision:?}"
        );
    }

    /// B16: reconsideration is taken once, on measurement, and both losing shapes retire a record.
    #[test]
    fn measured_evidence_retires_a_record_the_rule_would_refuse() {
        // A record the rule keeps: an 80 ms run, a 2 ms measured hit, a 2 ms measured premium.
        let mut good = cost(80.0, 3, 1, 0);
        good.hit_ns = 2_000_000;
        good.cold_ns = 82_000_000;
        assert_eq!(
            abandonment(&good, TEST_NOW_MS),
            None,
            "a profitable record must be kept"
        );

        // `write-16m` from the committed calibration: a 43.995 ms run, a 35.606 ms hit and a
        // 29.56 ms premium. One reuse gains 8.39 ms against the 36.95 ms the margin requires.
        let mut writer = cost(43.995, 3, 1, 0);
        writer.hit_ns = 35_606_000;
        writer.cold_ns = 73_555_000;
        let reason = abandonment(&writer, TEST_NOW_MS).expect("the measured loser must be retired");
        assert!(
            reason.contains("does not repay the measured premium"),
            "{reason}"
        );

        // A hit at or above the run: every later hit would lose, so the record is retired.
        let mut loser = cost(20.0, 3, 1, 0);
        loser.hit_ns = 25_000_000;
        loser.cold_ns = 45_000_000;
        let reason = abandonment(&loser, TEST_NOW_MS).expect("a dear hit must retire the record");
        assert!(reason.contains("not cheaper"), "{reason}");

        // No measurement yet: nothing to retire.
        assert_eq!(abandonment(&cost(20.0, 0, 1, 0), TEST_NOW_MS), None);
        assert_eq!(abandonment(&cost(0.0, 1, 0, 0), TEST_NOW_MS), None);
    }

    /// B25: the stamp is permanent, so the sample it rests on must be current. A sample older than
    /// the limit `decide` applies cannot retire a record for good.
    #[test]
    fn a_stale_sample_does_not_retire_a_record() {
        let mut writer = cost(43.995, 3, 1, 0);
        writer.hit_ns = 35_606_000;
        writer.cold_ns = 73_555_000;
        assert!(
            abandonment(&writer, TEST_NOW_MS).is_some(),
            "a current sample must retire the record"
        );
        assert_eq!(
            abandonment(&writer, TEST_NOW_MS + ADMISSION_SAMPLE_TTL_MS + 1),
            None,
            "a month-old sample must not retire a record for good"
        );
        assert_eq!(
            abandonment(&writer, TEST_NOW_MS + ADMISSION_SAMPLE_TTL_MS),
            abandonment(&writer, TEST_NOW_MS),
            "the limit is inclusive"
        );
    }

    /// The exploration trace is bounded at both ends: it costs at most one premium, and it is
    /// offered only when it could repay that charge within the exploration horizon.
    #[test]
    fn a_millisecond_command_is_refused_without_an_exploration_trace() {
        // `/bin/true` measured at 0.99 ms. Ten reuses at the optimistic saving (0.071 ms each)
        // come to 0.71 ms, against a 30.48 ms charge, so no trace is bought.
        let tiny = decide(Some(&cost(0.99, 0, 1, 0)));
        assert!(!tiny.admit && !tiny.bootstrap, "{tiny:?}");
        assert_eq!(tiny.gate, Gate::G5);
        // 40 ms can: ten reuses at (40 - 0.919) ms are 390.8 ms against a 69.56 ms charge.
        assert!(decide(Some(&cost(40.0, 0, 1, 0))).bootstrap);
    }

    #[test]
    fn a_bootstrap_charge_covers_the_worst_measured_premium() {
        let charge = bootstrap_charge_ns(HOST_HIT_CEILING_NS);
        assert_eq!(charge as f64, HOST_HIT_CEILING_NS + HOST_PREMIUM_CEILING_NS);
        assert_eq!(bootstrap_charge_ns(0.0), 0);
    }
}
