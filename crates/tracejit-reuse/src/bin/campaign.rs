//! Phase 15 campaign: exhaustive, randomised, adversarial, scaling, distributional and held-out
//! passes over exact maximum-flow certificates and their minimum-cut lattices.
//!
//! Every served result is checked against an independent solver outside the timed region.

#![allow(clippy::too_many_arguments)]

use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::Instant;
use tracejit_reuse::certificate::{
    bounds, certify, refresh, verify_decrease, verify_delta, verify_full, verify_portfolio,
    Certificate, Verdict,
};
use tracejit_reuse::flow::{oracle_min_cut, push_relabel, warm_start};
use tracejit_reuse::graph::{Network, Rng, Update};
use tracejit_reuse::lattice;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
    Increase,
    Decrease,
    Mixed,
    OnCut,
    OutsideCut,
}

impl Kind {
    fn name(self) -> &'static str {
        match self {
            Kind::Increase => "increase",
            Kind::Decrease => "decrease",
            Kind::Mixed => "mixed",
            Kind::OnCut => "on_cut",
            Kind::OutsideCut => "outside_cut",
        }
    }
}

// ------------------------------------------------------------------------------------------------
// Generators
// ------------------------------------------------------------------------------------------------

fn random_net(rng: &mut Rng, n: usize, m: usize, cap_max: u64) -> Network {
    let mut net = Network::new(n);
    for _ in 0..m {
        let tail = rng.below(n as u64) as u32;
        let head = rng.below(n as u64) as u32;
        net.add_arc(tail, head, rng.range(0, cap_max));
    }
    net
}

/// Layered network: every arc goes from layer `i` to layer `i+1`, then a single sink collects the
/// last full layer. The sink therefore has `width * degree` incoming arcs, so no single arc can pin
/// the minimum cut.
fn layered_net(rng: &mut Rng, layers: usize, width: usize, degree: usize, cap_max: u64) -> Network {
    let n = (layers - 1) * width + 1;
    let mut net = Network::new(n);
    for layer in 0..layers.saturating_sub(2) {
        for slot in 0..width {
            let tail = layer * width + slot;
            for _ in 0..degree {
                let head = (layer + 1) * width + rng.below(width as u64) as usize;
                net.add_arc(tail as u32, head as u32, rng.range(1, cap_max));
            }
        }
    }
    let last = (layers - 2) * width;
    for slot in 0..width {
        for _ in 0..degree {
            net.add_arc((last + slot) as u32, (n - 1) as u32, rng.range(1, cap_max));
        }
    }
    net
}

fn grid_net(rng: &mut Rng, rows: usize, cols: usize, cap_max: u64) -> Network {
    let n = rows * cols;
    let mut net = Network::new(n);
    for r in 0..rows {
        for c in 0..cols {
            let v = r * cols + c;
            if c + 1 < cols {
                net.add_arc(v as u32, (v + 1) as u32, rng.range(1, cap_max));
                net.add_arc((v + 1) as u32, v as u32, rng.range(1, cap_max));
            }
            if r + 1 < rows {
                net.add_arc(v as u32, (v + cols) as u32, rng.range(1, cap_max));
                net.add_arc((v + cols) as u32, v as u32, rng.range(1, cap_max));
            }
        }
    }
    net
}

fn bipartite_net(rng: &mut Rng, left: usize, right: usize, degree: usize, cap_max: u64) -> Network {
    let n = left + right + 2;
    let s = 0;
    let t = n - 1;
    let mut net = Network::new(n);
    for i in 0..left {
        net.add_arc(s as u32, (1 + i) as u32, rng.range(1, cap_max));
    }
    for j in 0..right {
        net.add_arc((1 + left + j) as u32, t as u32, rng.range(1, cap_max));
    }
    for i in 0..left {
        for _ in 0..degree {
            let j = rng.below(right as u64) as usize;
            net.add_arc((1 + i) as u32, (1 + left + j) as u32, rng.range(0, cap_max));
        }
    }
    net
}

fn sample_updates(
    rng: &mut Rng,
    net: &Network,
    batch: usize,
    kind: Kind,
    side: &[bool],
) -> Vec<Update> {
    let crossing: Vec<usize> = net.cut_arcs(side);
    let mut pool: Vec<usize> = match kind {
        Kind::OnCut => {
            if crossing.is_empty() {
                (0..net.arc_count()).collect()
            } else {
                crossing
            }
        }
        Kind::OutsideCut => {
            let inside: Vec<usize> = (0..net.arc_count())
                .filter(|e| crossing.binary_search(e).is_err())
                .collect();
            if inside.is_empty() {
                (0..net.arc_count()).collect()
            } else {
                inside
            }
        }
        _ => (0..net.arc_count()).collect(),
    };
    if pool.is_empty() {
        return Vec::new();
    }
    let mut updates: Vec<Update> = Vec::new();
    for _ in 0..batch {
        if pool.is_empty() {
            break;
        }
        let arc = pool.swap_remove(rng.below(pool.len() as u64) as usize);
        if updates.iter().any(|&(e, _)| e == arc) {
            continue;
        }
        let old = net.cap[arc];
        let new = match kind {
            Kind::Decrease => rng.below(old.saturating_add(1)),
            Kind::Increase => old.saturating_add(rng.range(1, 8)),
            _ => {
                if rng.below(2) == 0 {
                    rng.below(old.saturating_add(1))
                } else {
                    old.saturating_add(rng.range(1, 8))
                }
            }
        };
        updates.push((arc, new));
    }
    updates
}

fn sample_updates_rand(
    rng: &mut Rng,
    net: &Network,
    lo: u64,
    hi: u64,
    kind: Kind,
    side: &[bool],
) -> Vec<Update> {
    let batch = rng.range(lo, hi) as usize;
    sample_updates(rng, net, batch, kind, side)
}

// ------------------------------------------------------------------------------------------------
// Pass 1: exhaustive small instances
// ------------------------------------------------------------------------------------------------

#[derive(Default)]
struct ExhaustiveStats {
    trials: usize,
    accepted: usize,
    accepted_decrease: usize,
    incorrect: usize,
    incorrect_decrease: usize,
    false_invalidation: usize,
    infeasible: usize,
    relocation_available: usize,
    relocation_mismatch: usize,
    false_invalidations_recovered: usize,
}

fn check_graph(net: &Network, st: &mut ExhaustiveStats, examples: &mut Vec<Value>) {
    let n = net.n;
    let cert = certify(net, 0, n - 1);
    let oracle = oracle_min_cut(net, 0, n - 1).expect("small graph");
    assert_eq!(cert.value, oracle);
    assert!(verify_full(net, 0, n - 1, &cert));
    let lattice = lattice::build(net, &cert.flow, 0, n - 1);
    let cuts = lattice
        .as_ref()
        .and_then(|l| l.all_cuts(256))
        .unwrap_or_default();

    for arc in 0..net.arc_count() {
        for new_cap in 0..=2u64 {
            st.trials += 1;
            let updates = vec![(arc, new_cap)];
            let new_net = net.apply(&updates);
            let oracle_new = oracle_min_cut(&new_net, 0, n - 1).expect("small graph");
            let verdict = verify_delta(&new_net, &cert, &updates);
            let mut false_inv = false;
            match verdict {
                Verdict::Accepted => {
                    st.accepted += 1;
                    if cert.value != oracle_new {
                        st.incorrect += 1;
                        if examples.len() < 5 {
                            examples.push(json!({
                                "kind": "delta_false_accept",
                                "n": n,
                                "arcs": net.tail.iter().zip(&net.head).zip(&net.cap)
                                    .map(|((&u, &v), &c)| json!([u, v, c])).collect::<Vec<_>>(),
                                "arc": arc,
                                "new_cap": new_cap,
                                "served": cert.value,
                                "oracle": oracle_new,
                            }));
                        }
                    }
                }
                Verdict::Infeasible => st.infeasible += 1,
                Verdict::CutBroken => {
                    if cert.value == oracle_new {
                        st.false_invalidation += 1;
                        false_inv = true;
                    }
                }
            }
            if verify_decrease(net, &cert, &updates) == Verdict::Accepted {
                st.accepted_decrease += 1;
                if cert.value != oracle_new {
                    st.incorrect_decrease += 1;
                }
            }
            if let Some(l) = &lattice {
                let feasible = new_net.is_feasible(&cert.flow, 0, n - 1);
                let forbidden: Vec<(usize, usize)> = updates
                    .iter()
                    .filter(|&&(e, _)| !net.is_self_loop(e))
                    .map(|&(e, _)| (net.tail[e] as usize, net.head[e] as usize))
                    .collect();
                let relocated = l.avoiding(&forbidden);
                if relocated.is_some() {
                    st.relocation_available += 1;
                }
                if false_inv && feasible && relocated.is_some() {
                    st.false_invalidations_recovered += 1;
                }
                if feasible {
                    let brute_exists = cuts.iter().any(|cut| {
                        lattice::cut_survives(net, cut, cert.value, &updates, &cert.flow)
                    });
                    if brute_exists != relocated.is_some() {
                        st.relocation_mismatch += 1;
                    }
                }
            }
        }
    }
}

fn pass_exhaustive() -> Value {
    let mut st = ExhaustiveStats::default();
    let mut examples: Vec<Value> = Vec::new();

    // All 64 loop-free digraphs on three vertices with unit capacities.
    let pairs: Vec<(u32, u32)> = (0..3u32)
        .flat_map(|u| (0..3u32).map(move |v| (u, v)))
        .filter(|(u, v)| u != v)
        .collect();
    for mask in 0..(1u32 << pairs.len()) {
        let mut net = Network::new(3);
        for (i, &(u, v)) in pairs.iter().enumerate() {
            if mask & (1 << i) != 0 {
                net.add_arc(u, v, 1);
            }
        }
        check_graph(&net, &mut st, &mut examples);
    }
    let three_vertex_trials = st.trials;

    // 400 sampled digraphs on four vertices (12 arcs), half density, unit capacities.
    let pairs4: Vec<(u32, u32)> = (0..4u32)
        .flat_map(|u| (0..4u32).map(move |v| (u, v)))
        .filter(|(u, v)| u != v)
        .collect();
    let mut rng = Rng::new(0x4004_2026);
    for _ in 0..400 {
        let mut net = Network::new(4);
        for &(u, v) in &pairs4 {
            if rng.below(2) == 0 {
                net.add_arc(u, v, 1);
            }
        }
        check_graph(&net, &mut st, &mut examples);
    }

    json!({
        "trials": st.trials,
        "three_vertex_trials": three_vertex_trials,
        "four_vertex_trials": st.trials - three_vertex_trials,
        "accepted_delta": st.accepted,
        "accepted_decrease": st.accepted_decrease,
        "incorrect_accepts_delta": st.incorrect,
        "incorrect_accepts_decrease": st.incorrect_decrease,
        "false_invalidations": st.false_invalidation,
        "infeasible": st.infeasible,
        "relocation_available": st.relocation_available,
        "relocation_mismatches": st.relocation_mismatch,
        "false_invalidations_recovered": st.false_invalidations_recovered,
        "counterexamples": examples,
    })
}

// ------------------------------------------------------------------------------------------------
// Pass 2: randomised
// ------------------------------------------------------------------------------------------------

fn pass_random(trials: usize, seed: u64) -> Value {
    let mut rng = Rng::new(seed);
    let mut accepted = 0usize;
    let mut accepted_decrease = 0usize;
    let mut incorrect = 0usize;
    let mut incorrect_decrease = 0usize;
    let mut false_invalidation = 0usize;
    let mut cut_broken = 0usize;
    let mut infeasible = 0usize;
    let mut oracle_checks = 0usize;
    let mut oracle_mismatch = 0usize;
    let mut relocation_available = 0usize;
    let mut relocation_feasible = 0usize;
    let mut relocation_mismatch = 0usize;
    let mut false_invalidations_recovered = 0usize;
    let mut bounds_tight = 0usize;
    let mut bounds_gap_sum = 0u128;
    let mut examples: Vec<Value> = Vec::new();

    for _ in 0..trials {
        let n = 4 + rng.below(21) as usize;
        let m = rng.range(n as u64, 4 * n as u64) as usize;
        let net = random_net(&mut rng, n, m, 30);
        let cert = certify(&net, 0, n - 1);
        assert!(verify_full(&net, 0, n - 1, &cert));
        let kinds = [
            Kind::Increase,
            Kind::Decrease,
            Kind::Mixed,
            Kind::OnCut,
            Kind::OutsideCut,
        ];
        let kind = kinds[rng.below(kinds.len() as u64) as usize];
        let updates = sample_updates_rand(&mut rng, &net, 1, 4, kind, &cert.side);
        if updates.is_empty() {
            continue;
        }
        let new_net = net.apply(&updates);
        let (oracle_new, oracle_flow) = push_relabel(&new_net, 0, n - 1);
        assert_eq!(new_net.value(&oracle_flow).max(0) as u128, oracle_new);
        if n <= 14 && oracle_checks < 400 {
            oracle_checks += 1;
            if oracle_min_cut(&new_net, 0, n - 1) != Some(oracle_new) {
                oracle_mismatch += 1;
            }
        }
        let verdict = verify_delta(&new_net, &cert, &updates);
        let mut false_inv = false;
        match verdict {
            Verdict::Accepted => {
                accepted += 1;
                if cert.value != oracle_new {
                    incorrect += 1;
                    if examples.len() < 5 {
                        examples.push(json!({
                            "kind": "delta_false_accept",
                            "n": n,
                            "m": m,
                            "updates": updates,
                            "served": cert.value,
                            "oracle": oracle_new,
                        }));
                    }
                }
            }
            Verdict::Infeasible => infeasible += 1,
            Verdict::CutBroken => {
                cut_broken += 1;
                if cert.value == oracle_new {
                    false_invalidation += 1;
                    false_inv = true;
                }
            }
        }
        if verify_decrease(&net, &cert, &updates) == Verdict::Accepted {
            accepted_decrease += 1;
            if cert.value != oracle_new {
                incorrect_decrease += 1;
            }
        }

        let feasible = new_net.is_feasible(&cert.flow, 0, n - 1);
        let (lower, upper) = bounds(
            &new_net,
            0,
            n - 1,
            &cert.flow,
            std::slice::from_ref(&cert.side),
        );
        if lower == upper && lower == oracle_new {
            bounds_tight += 1;
        }
        bounds_gap_sum += upper.saturating_sub(lower);

        if let Some(l) = lattice::build(&net, &cert.flow, 0, n - 1) {
            let forbidden: Vec<(usize, usize)> = updates
                .iter()
                .filter(|&&(e, _)| !net.is_self_loop(e))
                .map(|&(e, _)| (net.tail[e] as usize, net.head[e] as usize))
                .collect();
            let relocated = l.avoiding(&forbidden);
            if relocated.is_some() {
                relocation_available += 1;
            }
            if false_inv && feasible && relocated.is_some() {
                false_invalidations_recovered += 1;
            }
            if feasible {
                relocation_feasible += 1;
                if let Some(cuts) = l.all_cuts(128) {
                    let brute = cuts.iter().any(|cut| {
                        lattice::cut_survives(&net, cut, cert.value, &updates, &cert.flow)
                    });
                    if brute != relocated.is_some() {
                        relocation_mismatch += 1;
                    }
                }
                if let Some(side) = relocated {
                    if new_net.cut_capacity(&side) != cert.value {
                        relocation_mismatch += 1;
                    }
                }
            }
        }
    }
    json!({
        "trials": trials,
        "accepted_delta": accepted,
        "accepted_decrease": accepted_decrease,
        "incorrect_accepts_delta": incorrect,
        "incorrect_accepts_decrease": incorrect_decrease,
        "cut_broken": cut_broken,
        "false_invalidations": false_invalidation,
        "infeasible": infeasible,
        "oracle_checks": oracle_checks,
        "oracle_mismatches": oracle_mismatch,
        "feasible_after_update": relocation_feasible,
        "relocation_available": relocation_available,
        "relocation_mismatches": relocation_mismatch,
        "false_invalidations_recovered": false_invalidations_recovered,
        "bounds_tight": bounds_tight,
        "mean_bounds_gap": if trials == 0 { 0.0 } else { bounds_gap_sum as f64 / trials as f64 },
        "counterexamples": examples,
    })
}

// ------------------------------------------------------------------------------------------------
// Pass 3: adversarial
// ------------------------------------------------------------------------------------------------

fn pass_adversarial() -> Value {
    let mut cases: Vec<Value> = Vec::new();
    let mut matched = 0usize;

    let check =
        |name: &str, condition: bool, note: &str, cases: &mut Vec<Value>, matched: &mut usize| {
            if condition {
                *matched += 1;
            }
            cases.push(json!({"case": name, "passed": condition, "note": note}));
        };

    // Parallel arcs.
    let mut net = Network::new(3);
    net.add_arc(0, 1, 2);
    net.add_arc(0, 1, 3);
    net.add_arc(1, 2, 4);
    let cert = certify(&net, 0, 2);
    check(
        "parallel_arcs",
        cert.value == 4 && verify_full(&net, 0, 2, &cert),
        "two parallel arcs (0,1) are distinct; cut is 4",
        &mut cases,
        &mut matched,
    );

    // Antiparallel arcs: the residual graph must keep both directions independent.
    let mut net = Network::new(3);
    net.add_arc(0, 1, 5);
    net.add_arc(1, 0, 5);
    net.add_arc(1, 2, 3);
    let cert = certify(&net, 0, 2);
    check(
        "antiparallel_arcs",
        cert.value == 3 && verify_full(&net, 0, 2, &cert),
        "antiparallel pair does not create free residual capacity",
        &mut cases,
        &mut matched,
    );

    // Zero capacities everywhere.
    let mut net = Network::new(4);
    net.add_arc(0, 1, 0);
    net.add_arc(1, 3, 0);
    let cert = certify(&net, 0, 3);
    check(
        "all_zero_capacity",
        cert.value == 0 && verify_full(&net, 0, 3, &cert),
        "zero-flow certificate with an empty cut is valid",
        &mut cases,
        &mut matched,
    );

    // Self-loops.
    let mut net = Network::new(2);
    net.add_arc(0, 0, u64::MAX);
    net.add_arc(1, 1, u64::MAX);
    net.add_arc(0, 1, 7);
    let cert = certify(&net, 0, 1);
    check(
        "self_loops",
        cert.value == 7 && verify_full(&net, 0, 1, &cert) && cert.flow[0] == 0 && cert.flow[1] == 0,
        "self-loops carry no flow and never cross a cut",
        &mut cases,
        &mut matched,
    );

    // Disconnected terminals.
    let mut net = Network::new(4);
    net.add_arc(0, 1, 5);
    net.add_arc(2, 3, 5);
    let cert = certify(&net, 0, 3);
    check(
        "disconnected",
        cert.value == 0 && !cert.side[2] && !cert.side[3] && verify_full(&net, 0, 3, &cert),
        "the source-minimal zero cut is the residual-reachable set, which excludes disconnected parts",
        &mut cases,
        &mut matched,
    );

    // Huge capacities: the cut sum must not wrap.
    let mut net = Network::new(3);
    net.add_arc(0, 1, u64::MAX);
    net.add_arc(1, 2, u64::MAX);
    let cert = certify(&net, 0, 2);
    check(
        "overflow_boundary",
        cert.value == u128::from(u64::MAX) && verify_full(&net, 0, 2, &cert),
        "u64::MAX capacity is summed exactly in u128",
        &mut cases,
        &mut matched,
    );

    // Unique minimum cut: a cheap direct arc pins the cut to {0}.
    let mut net = Network::new(3);
    net.add_arc(0, 1, 2);
    net.add_arc(0, 2, 1);
    net.add_arc(1, 2, 3);
    let cert = certify(&net, 0, 2);
    let unique = lattice::build(&net, &cert.flow, 0, 2)
        .and_then(|l| l.all_cuts(16))
        .map(|cuts| cuts.len() == 1)
        .unwrap_or(false);
    check(
        "unique_min_cut",
        unique,
        "asymmetric path capacities leave {0} as the unique minimum cut",
        &mut cases,
        &mut matched,
    );

    // Many minimum cuts: two disjoint paths.
    let mut net = Network::new(4);
    net.add_arc(0, 1, 5);
    net.add_arc(1, 3, 5);
    net.add_arc(0, 2, 5);
    net.add_arc(2, 3, 5);
    let cert = certify(&net, 0, 3);
    let count = lattice::build(&net, &cert.flow, 0, 3)
        .and_then(|l| l.all_cuts(64))
        .map(|cuts| cuts.len())
        .unwrap_or(0);
    check(
        "multiple_min_cuts",
        count >= 4,
        "two disjoint paths admit the four combinations of the two cut pairs",
        &mut cases,
        &mut matched,
    );

    // A mutation on a non-cut arc cannot invalidate the witness.
    let mut net = Network::new(4);
    net.add_arc(0, 1, 5);
    net.add_arc(1, 3, 5);
    net.add_arc(0, 2, 5);
    net.add_arc(2, 3, 5);
    let cert = certify(&net, 0, 3);
    let outside = (0..net.arc_count())
        .find(|&e| !cert.side[net.tail[e] as usize] || cert.side[net.head[e] as usize]);
    let survives = outside
        .map(|e| verify_delta(&net, &cert, &[(e, net.cap[e] + 100)]) == Verdict::Accepted)
        .unwrap_or(false);
    check(
        "change_outside_cut",
        survives,
        "increasing a capacity outside the stored cut keeps it tight",
        &mut cases,
        &mut matched,
    );

    // A mutation on a cut arc invalidates the witness but not necessarily the optimum.
    let cut_arc = net.cut_arcs(&cert.side)[0];
    let verdict = verify_delta(&net, &cert, &[(cut_arc, net.cap[cut_arc] + 1)]);
    check(
        "change_on_cut",
        verdict == Verdict::CutBroken,
        "a capacity change on a cut arc breaks tightness of that cut",
        &mut cases,
        &mut matched,
    );

    json!({"cases": cases, "matched": matched, "total": cases.len()})
}

// ------------------------------------------------------------------------------------------------
// Timing helpers
// ------------------------------------------------------------------------------------------------

fn median_ms(mut samples: Vec<f64>) -> f64 {
    samples.sort_by(|a, b| a.partial_cmp(b).expect("finite"));
    if samples.is_empty() {
        return 0.0;
    }
    samples[samples.len() / 2]
}

fn time_ms<F: FnMut()>(reps: usize, mut f: F) -> f64 {
    let mut samples = Vec::with_capacity(reps);
    for _ in 0..reps {
        let start = Instant::now();
        f();
        samples.push(start.elapsed().as_secs_f64() * 1000.0);
    }
    median_ms(samples)
}

// ------------------------------------------------------------------------------------------------
// Pass 4: scaling
// ------------------------------------------------------------------------------------------------

fn pass_scaling() -> Value {
    let mut rows: Vec<Value> = Vec::new();
    for &(label, layers, width, cap) in &[
        ("layers=10,width=10", 10usize, 10usize, 1_000_000u64),
        ("layers=6,width=100", 6, 100, 1_000_000),
        ("layers=8,width=250", 8, 250, 1_000_000),
        ("layers=8,width=1250", 8, 1250, 1_000_000),
        ("random_n=2000", 0, 0, 1_000_000),
    ] {
        let mut rng = Rng::new(0xA11CE + (layers * width) as u64);
        let net = if layers == 0 {
            random_net(&mut rng, width.max(2000), 3 * width.max(2000), cap)
        } else {
            layered_net(&mut rng, layers, width, 3, cap)
        };
        let n = net.n;
        let (value, flow) = push_relabel(&net, 0, n - 1);
        let side = net.residual_reachable(&flow, 0);
        let cert = Certificate {
            flow: flow.clone(),
            value,
            side,
        };
        assert!(verify_full(&net, 0, n - 1, &cert));
        let updates = sample_updates(&mut rng, &net, 2, Kind::Mixed, &cert.side);
        let new_net = net.apply(&updates);
        let lattice = lattice::build(&net, &cert.flow, 0, n - 1);
        let portfolio: Vec<Vec<bool>> = lattice
            .as_ref()
            .map(|l| vec![l.minimal_side(), l.maximal_side()])
            .unwrap_or_else(|| vec![cert.side.clone()]);
        let forbidden: Vec<(usize, usize)> = updates
            .iter()
            .filter(|&&(e, _)| !net.is_self_loop(e))
            .map(|&(e, _)| (net.tail[e] as usize, net.head[e] as usize))
            .collect();

        let reps = if n >= 10_000 { 3 } else { 5 };
        let push_ms = time_ms(reps, || {
            let _ = push_relabel(&new_net, 0, n - 1);
        });
        let dinic_ms = time_ms(reps, || {
            let _ = tracejit_reuse::flow::dinic(&new_net, 0, n - 1);
        });
        let recompute_ms = push_ms.min(dinic_ms);
        let warm_ms = time_ms(reps, || {
            let _ = warm_start(&new_net, 0, n - 1, &cert.flow);
        });
        let delta_ms = time_ms(200, || {
            let _ = verify_delta(&new_net, &cert, &updates);
        });
        let portfolio_ms = time_ms(200, || {
            let _ = verify_portfolio(&net, &cert.flow, cert.value, &portfolio, &updates);
        });
        let refresh_ms = time_ms(reps.max(3), || {
            let _ = refresh(&new_net, 0, n - 1, &cert.flow);
        });
        let relocate_ms = time_ms(reps.max(3), || {
            if let Some(l) = lattice::build(&net, &cert.flow, 0, n - 1) {
                let _ = l.avoiding(&forbidden);
            }
        });

        rows.push(json!({
            "label": label,
            "n": net.n,
            "m": net.arc_count(),
            "value": value,
            "components": lattice.as_ref().map(|l| l.ncomp),
            "recompute_ms": recompute_ms,
            "dinic_ms": dinic_ms,
            "push_relabel_ms": push_ms,
            "warm_start_ms": warm_ms,
            "delta_verify_ms": delta_ms,
            "portfolio2_verify_ms": portfolio_ms,
            "refresh_ms": refresh_ms,
            "relocate_ms": relocate_ms,
            "delta_verdict": format!("{:?}", verify_delta(&new_net, &cert, &updates)),
            "portfolio_verdict": format!("{:?}", verify_portfolio(&net, &cert.flow, cert.value, &portfolio, &updates)),
            "refresh_accepts": refresh(&new_net, 0, n - 1, &cert.flow).is_some(),
        }));
    }
    Value::Array(rows)
}

// ------------------------------------------------------------------------------------------------
// Pass 5: distributional survival and portfolio generalisation
// ------------------------------------------------------------------------------------------------

fn pass_distribution() -> Value {
    let mut rng = Rng::new(0xD157_2026);
    let families = ["random", "layered", "grid", "bipartite"];
    let kinds = [Kind::Mixed, Kind::OnCut, Kind::OutsideCut];
    let mut rows: Vec<Value> = Vec::new();

    for family in families {
        for kind in kinds {
            let mut stored_cover = 0usize;
            let mut single_best_cover = 0usize;
            let mut portfolio_cover = [0usize; 3];
            let mut total = 0usize;
            let mut windows = 0usize;
            for _ in 0..40 {
                let net = match family {
                    "random" => random_net(&mut rng, 12, 30, 8),
                    "layered" => layered_net(&mut rng, 4, 4, 2, 8),
                    "grid" => grid_net(&mut rng, 4, 4, 8),
                    _ => bipartite_net(&mut rng, 5, 5, 3, 8),
                };
                let cert = certify(&net, 0, net.n - 1);
                let lattice = match lattice::build(&net, &cert.flow, 0, net.n - 1) {
                    Some(l) => l,
                    None => continue,
                };
                let candidates = match lattice.all_cuts(64) {
                    Some(c) => c,
                    None => continue,
                };
                if candidates.len() < 2 {
                    continue;
                }
                windows += 1;
                let train: Vec<Vec<Update>> = (0..16)
                    .map(|_| sample_updates_rand(&mut rng, &net, 1, 3, kind, &cert.side))
                    .collect();
                let test: Vec<Vec<Update>> = (0..16)
                    .map(|_| sample_updates_rand(&mut rng, &net, 1, 3, kind, &cert.side))
                    .collect();
                for scenario in &test {
                    total += 1;
                    if lattice::cut_survives(&net, &cert.side, cert.value, scenario, &cert.flow) {
                        stored_cover += 1;
                    }
                    if candidates.iter().any(|cut| {
                        lattice::cut_survives(&net, cut, cert.value, scenario, &cert.flow)
                    }) {
                        single_best_cover += 1;
                    }
                }
                for (slot, k) in [1usize, 3, 5].iter().enumerate() {
                    let chosen = lattice::greedy_portfolio(
                        &candidates,
                        &net,
                        &cert.flow,
                        cert.value,
                        &train,
                        *k,
                    );
                    let sides: Vec<&[bool]> =
                        chosen.iter().map(|&i| candidates[i].as_slice()).collect();
                    portfolio_cover[slot] +=
                        lattice::covered(&sides, &net, &cert.flow, cert.value, &test);
                }
            }
            rows.push(json!({
                "family": family,
                "mutation": kind.name(),
                "windows": windows,
                "scenarios": total,
                "stored_cut_coverage": ratio(stored_cover, total),
                "best_single_cut_coverage": ratio(single_best_cover, total),
                "portfolio_k1": ratio(portfolio_cover[0], total),
                "portfolio_k3": ratio(portfolio_cover[1], total),
                "portfolio_k5": ratio(portfolio_cover[2], total),
            }));
        }
    }
    Value::Array(rows)
}

fn ratio(part: usize, total: usize) -> f64 {
    if total == 0 {
        0.0
    } else {
        part as f64 / total as f64
    }
}

// ------------------------------------------------------------------------------------------------
// Pass 6: held-out sessions
// ------------------------------------------------------------------------------------------------

fn session(policy: &str, seed: u64, steps: usize, n: usize, decrease_only: bool) -> Value {
    let mut rng = Rng::new(seed);
    let mut net = layered_net(&mut rng, 6, n / 6, 3, 500);
    let n = net.n;
    let mut cert = certify(&net, 0, n - 1);
    let mut total_ms = 0.0f64;
    let mut hits = 0usize;
    let mut incorrect = 0usize;

    for _ in 0..steps {
        let kind = if decrease_only {
            Kind::Decrease
        } else {
            match rng.below(5) {
                0 => Kind::Increase,
                1 => Kind::Decrease,
                2 => Kind::OutsideCut,
                3 => Kind::OnCut,
                _ => Kind::Mixed,
            }
        };
        let updates = sample_updates_rand(&mut rng, &net, 1, 3, kind, &cert.side);
        if updates.is_empty() {
            continue;
        }
        let new_net = net.apply(&updates);
        let start = Instant::now();
        let mut accepted = false;
        let mut served = cert.value;
        match policy {
            "single" => match verify_delta(&new_net, &cert, &updates) {
                Verdict::Accepted => accepted = true,
                _ => {
                    let (value, flow) = push_relabel(&new_net, 0, new_net.n - 1);
                    let side = new_net.residual_reachable(&flow, 0);
                    cert = Certificate { flow, value, side };
                    served = value;
                }
            },
            "decrease" => match verify_decrease(&net, &cert, &updates) {
                Verdict::Accepted => accepted = true,
                _ => {
                    let (value, flow) = push_relabel(&new_net, 0, new_net.n - 1);
                    let side = new_net.residual_reachable(&flow, 0);
                    cert = Certificate { flow, value, side };
                    served = value;
                }
            },
            "refresh" => match verify_delta(&new_net, &cert, &updates) {
                Verdict::Accepted => accepted = true,
                _ => {
                    if let Some(side) = refresh(&new_net, 0, new_net.n - 1, &cert.flow) {
                        accepted = true;
                        cert.side = side;
                    } else {
                        let (value, flow) = push_relabel(&new_net, 0, new_net.n - 1);
                        let side = new_net.residual_reachable(&flow, 0);
                        cert = Certificate { flow, value, side };
                        served = value;
                    }
                }
            },
            "relocate" => match verify_delta(&new_net, &cert, &updates) {
                Verdict::Accepted => accepted = true,
                _ => {
                    let relocated = lattice::build(&net, &cert.flow, 0, net.n - 1).and_then(|l| {
                        let forbidden: Vec<(usize, usize)> = updates
                            .iter()
                            .filter(|&&(e, _)| !net.is_self_loop(e))
                            .map(|&(e, _)| (net.tail[e] as usize, net.head[e] as usize))
                            .collect();
                        l.avoiding(&forbidden)
                    });
                    match relocated {
                        Some(side) if new_net.is_feasible(&cert.flow, 0, new_net.n - 1) => {
                            accepted = true;
                            cert.side = side;
                        }
                        _ => {
                            let (value, flow) = push_relabel(&new_net, 0, new_net.n - 1);
                            let side = new_net.residual_reachable(&flow, 0);
                            cert = Certificate { flow, value, side };
                            served = value;
                        }
                    }
                }
            },
            "verify_warm" => match verify_delta(&new_net, &cert, &updates) {
                Verdict::Accepted => accepted = true,
                _ => {
                    let (value, flow, _) = warm_start(&new_net, 0, new_net.n - 1, &cert.flow);
                    let side = new_net.residual_reachable(&flow, 0);
                    cert = Certificate { flow, value, side };
                    served = value;
                }
            },
            "relocate_warm" => match verify_delta(&new_net, &cert, &updates) {
                Verdict::Accepted => accepted = true,
                _ => {
                    let relocated = lattice::build(&net, &cert.flow, 0, net.n - 1).and_then(|l| {
                        let forbidden: Vec<(usize, usize)> = updates
                            .iter()
                            .filter(|&&(e, _)| !net.is_self_loop(e))
                            .map(|&(e, _)| (net.tail[e] as usize, net.head[e] as usize))
                            .collect();
                        l.avoiding(&forbidden)
                    });
                    match relocated {
                        Some(side) if new_net.is_feasible(&cert.flow, 0, new_net.n - 1) => {
                            accepted = true;
                            cert.side = side;
                        }
                        _ => {
                            let (value, flow, _) =
                                warm_start(&new_net, 0, new_net.n - 1, &cert.flow);
                            let side = new_net.residual_reachable(&flow, 0);
                            cert = Certificate { flow, value, side };
                            served = value;
                        }
                    }
                }
            },
            "warm" => {
                let (value, flow, _) = warm_start(&new_net, 0, new_net.n - 1, &cert.flow);
                let side = new_net.residual_reachable(&flow, 0);
                cert = Certificate { flow, value, side };
                served = value;
            }
            _ => {
                let (value, flow) = push_relabel(&new_net, 0, new_net.n - 1);
                let side = new_net.residual_reachable(&flow, 0);
                cert = Certificate { flow, value, side };
                served = value;
            }
        }
        total_ms += start.elapsed().as_secs_f64() * 1000.0;
        // Oracle outside the timed region.
        let (oracle, oracle_flow) = push_relabel(&new_net, 0, new_net.n - 1);
        assert_eq!(new_net.value(&oracle_flow).max(0) as u128, oracle);
        if served != oracle {
            incorrect += 1;
        }
        hits += usize::from(accepted);
        net = new_net;
    }
    json!({
        "policy": policy,
        "family": if decrease_only { "decrease" } else { "mixed" },
        "seed": seed,
        "steps": steps,
        "hits": hits,
        "hit_rate": ratio(hits, steps),
        "incorrect": incorrect,
        "total_ms": total_ms,
        "per_query_ms": total_ms / steps as f64,
    })
}

fn pass_holdout() -> Value {
    let mut rows: Vec<Value> = Vec::new();
    for policy in [
        "single",
        "refresh",
        "relocate",
        "verify_warm",
        "relocate_warm",
        "warm",
        "recompute",
    ] {
        for index in 0..8u64 {
            rows.push(session(policy, 9_600_000 + 100 * index, 20, 600, false));
        }
    }
    for policy in ["decrease", "warm", "recompute"] {
        for index in 0..8u64 {
            rows.push(session(policy, 9_700_000 + 100 * index, 20, 600, true));
        }
    }
    let mut keys: Vec<(String, String)> = Vec::new();
    for record in &rows {
        let key = (
            record["policy"].as_str().unwrap_or("").to_string(),
            record["family"].as_str().unwrap_or("").to_string(),
        );
        if !keys.contains(&key) {
            keys.push(key);
        }
    }
    let mut aggregate: Vec<Value> = Vec::new();
    for (policy, family) in keys {
        let group: Vec<&Value> = rows
            .iter()
            .filter(|r| r["policy"] == policy.as_str() && r["family"] == family.as_str())
            .collect();
        let steps: usize = group
            .iter()
            .map(|r| r["steps"].as_u64().unwrap_or(0) as usize)
            .sum();
        let hits: usize = group
            .iter()
            .map(|r| r["hits"].as_u64().unwrap_or(0) as usize)
            .sum();
        let incorrect: usize = group
            .iter()
            .map(|r| r["incorrect"].as_u64().unwrap_or(0) as usize)
            .sum();
        let total: f64 = group
            .iter()
            .map(|r| r["total_ms"].as_f64().unwrap_or(0.0))
            .sum();
        aggregate.push(json!({
            "policy": policy,
            "family": family,
            "sessions": group.len(),
            "steps": steps,
            "hit_rate": if steps == 0 { 0.0 } else { hits as f64 / steps as f64 },
            "incorrect": incorrect,
            "total_ms": total,
            "mean_per_query_ms": if steps == 0 { 0.0 } else { total / steps as f64 },
            "median_session_per_query_ms": median_ms(
                group.iter().map(|r| r["per_query_ms"].as_f64().unwrap_or(0.0)).collect()
            ),
        }));
    }
    json!({"sessions": rows, "aggregate": aggregate})
}

// ------------------------------------------------------------------------------------------------
// Driver
// ------------------------------------------------------------------------------------------------

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let stage = args.get(1).map(String::as_str).unwrap_or("all");
    let out = PathBuf::from(
        args.iter()
            .position(|a| a == "--out")
            .and_then(|i| args.get(i + 1))
            .cloned()
            .unwrap_or_else(|| "research/evidence15".to_string()),
    );
    std::fs::create_dir_all(&out).expect("create evidence directory");

    let started = Instant::now();
    if stage == "passes" || stage == "all" {
        let p1 = pass_exhaustive();
        println!("pass1: {}", p1["trials"]);
        write(&out, "pass1_exhaustive.json", &p1);
        let p2 = pass_random(10_000, 0xBEEF_2026);
        println!("pass2: {}", p2["trials"]);
        write(&out, "pass2_random.json", &p2);
        let p3 = pass_adversarial();
        println!("pass3: {} matched", p3["matched"]);
        write(&out, "pass3_adversarial.json", &p3);
        let summary = json!({"pass1": p1, "pass2": p2, "pass3": p3});
        write(&out, "summary.json", &summary);
    }
    if stage == "scaling" || stage == "all" {
        let scaled = pass_scaling();
        println!(
            "scaling rows: {}",
            scaled.as_array().map(|a| a.len()).unwrap_or(0)
        );
        write(&out, "scaling.json", &scaled);
    }
    if stage == "distribution" || stage == "all" {
        let distribution = pass_distribution();
        println!(
            "distribution rows: {}",
            distribution.as_array().map(|a| a.len()).unwrap_or(0)
        );
        write(&out, "distribution.json", &distribution);
    }
    if stage == "holdout" || stage == "all" {
        let holdout = pass_holdout();
        println!(
            "holdout aggregate: {}",
            holdout["aggregate"]
                .as_array()
                .map(|a| a.len())
                .unwrap_or(0)
        );
        write(&out, "holdout.json", &holdout);
    }
    println!("elapsed_s: {:.1}", started.elapsed().as_secs_f64());
}

fn write(dir: &Path, name: &str, value: &Value) {
    let path = dir.join(name);
    std::fs::write(
        &path,
        serde_json::to_string_pretty(value).expect("serialize") + "\n",
    )
    .expect("write evidence");
    println!("wrote {}", path.display());
}
