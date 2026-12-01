use tracejit_reuse::certificate::{certify, verify_decrease, verify_delta, verify_full, Verdict};
use tracejit_reuse::flow::{dinic, edmonds_karp, oracle_min_cut, push_relabel};
use tracejit_reuse::graph::{Network, Rng};
use tracejit_reuse::lattice;

fn random_network_range(rng: &mut Rng, n: usize, lo: u64, hi: u64, max_cap: u64) -> Network {
    let m = rng.range(lo, hi) as usize;
    random_network(rng, n, m, max_cap)
}

fn random_network(rng: &mut Rng, n: usize, m: usize, max_cap: u64) -> Network {
    let mut net = Network::new(n);
    for _ in 0..m {
        let tail = rng.below(n as u64) as u32;
        let head = rng.below(n as u64) as u32;
        let cap = rng.range(0, max_cap);
        net.add_arc(tail, head, cap);
    }
    net
}

#[test]
fn independent_solvers_agree_with_exhaustive_cut() {
    let mut rng = Rng::new(0xC0FF_EE12);
    for _ in 0..300 {
        let n = 2 + rng.below(5) as usize;
        let m = rng.range(0, 2 * n as u64) as usize;
        let net = random_network(&mut rng, n, m, 20);
        let (d, df) = dinic(&net, 0, n - 1);
        let (p, pf) = push_relabel(&net, 0, n - 1);
        let (e, ef) = edmonds_karp(&net, 0, n - 1);
        let oracle = oracle_min_cut(&net, 0, n - 1).expect("small graph");
        assert_eq!(d, oracle, "dinic vs exhaustive cut");
        assert_eq!(p, d, "push-relabel vs dinic");
        assert_eq!(e, d, "edmonds-karp vs dinic");
        assert_eq!(net.value(&df).max(0) as u128, d);
        assert_eq!(net.value(&pf).max(0) as u128, p);
        assert_eq!(net.value(&ef).max(0) as u128, e);
        assert!(net.is_feasible(&df, 0, n - 1));
    }
}

#[test]
fn large_capacities_do_not_overflow() {
    let mut net = Network::new(4);
    net.add_arc(0, 1, u64::MAX);
    net.add_arc(0, 2, u64::MAX);
    net.add_arc(1, 3, u64::MAX);
    net.add_arc(2, 3, u64::MAX);
    net.add_arc(1, 2, u64::MAX);
    let (value, flow) = push_relabel(&net, 0, 3);
    let (d, _) = dinic(&net, 0, 3);
    assert_eq!(value, 2 * u128::from(u64::MAX));
    assert_eq!(d, value);
    let cert = certify(&net, 0, 3);
    assert!(verify_full(&net, 0, 3, &cert));
    assert!((u128::from(u64::MAX)..).contains(&cert.value));
    assert!(net.is_feasible(&flow, 0, 3));
}

#[test]
fn self_loops_parallel_and_antiparallel_arcs() {
    let mut net = Network::new(3);
    net.add_arc(0, 0, 999); // self-loop: no flow, no cut contribution
    net.add_arc(0, 1, 3);
    net.add_arc(0, 1, 4); // parallel
    net.add_arc(1, 0, 5); // antiparallel
    net.add_arc(1, 2, 6);
    let (value, flow) = dinic(&net, 0, 2);
    assert_eq!(value, 6);
    assert_eq!(flow[0], 0, "self-loop carries no flow");
    let cert = certify(&net, 0, 2);
    assert!(verify_full(&net, 0, 2, &cert));
    assert_eq!(net.cut_capacity(&cert.side), 6);
}

#[test]
fn delta_acceptance_implies_full_verification() {
    let mut rng = Rng::new(0x5EED_2026);
    for _ in 0..500 {
        let n = 3 + rng.below(5) as usize;
        let net = random_network_range(&mut rng, n, n as u64, 3 * n as u64, 15);
        let cert = certify(&net, 0, n - 1);
        assert!(verify_full(&net, 0, n - 1, &cert));
        let mut updates = Vec::new();
        for _ in 0..rng.range(1, 3) {
            let arc = rng.below(net.arc_count() as u64) as usize;
            updates.push((arc, rng.range(0, 15)));
        }
        let new_net = net.apply(&updates);
        if verify_delta(&new_net, &cert, &updates) == Verdict::Accepted {
            assert!(
                verify_full(&new_net, 0, n - 1, &cert),
                "delta acceptance must imply full verification"
            );
            let (oracle, _) = dinic(&new_net, 0, n - 1);
            assert_eq!(cert.value, oracle);
        }
    }
}

#[test]
fn monotone_decrease_preserves_optimality() {
    let mut rng = Rng::new(0xDEC0_DE15);
    for _ in 0..500 {
        let n = 3 + rng.below(5) as usize;
        let net = random_network_range(&mut rng, n, n as u64, 3 * n as u64, 20);
        let cert = certify(&net, 0, n - 1);
        let updates: Vec<_> = (0..rng.range(1, 5))
            .map(|_| {
                let arc = rng.below(net.arc_count() as u64) as usize;
                (arc, rng.below(net.cap[arc] + 1))
            })
            .collect();
        let new_net = net.apply(&updates);
        assert!(updates.iter().all(|&(e, cap)| cap <= net.cap[e]));
        if verify_decrease(&net, &cert, &updates) == Verdict::Accepted {
            let (oracle, _) = dinic(&new_net, 0, n - 1);
            assert_eq!(
                cert.value, oracle,
                "monotone decrease must preserve the optimum"
            );
        }
    }
}

#[test]
fn minimum_cuts_are_closed_under_union_and_intersection() {
    let mut rng = Rng::new(0x1A771CE);
    let mut checked = 0;
    for _ in 0..300 {
        let n = 3 + rng.below(4) as usize;
        let net = random_network_range(&mut rng, n, n as u64, 2 * n as u64, 6);
        let cert = certify(&net, 0, n - 1);
        let lattice = match lattice::build(&net, &cert.flow, 0, n - 1) {
            Some(l) => l,
            None => continue,
        };
        let cuts = match lattice.all_cuts(4096) {
            Some(c) => c,
            None => continue,
        };
        let minimal = lattice.minimal_side();
        let maximal = lattice.maximal_side();
        assert_eq!(net.cut_capacity(&minimal), cert.value);
        assert_eq!(net.cut_capacity(&maximal), cert.value);
        for cut in &cuts {
            assert_eq!(
                net.cut_capacity(cut),
                cert.value,
                "enumerated cut is minimum"
            );
        }
        for a in cuts.iter().take(8) {
            for b in cuts.iter().take(8) {
                let union: Vec<bool> = a.iter().zip(b).map(|(x, y)| *x || *y).collect();
                let inter: Vec<bool> = a.iter().zip(b).map(|(x, y)| *x && *y).collect();
                assert_eq!(net.cut_capacity(&union), cert.value, "union of min cuts");
                assert_eq!(
                    net.cut_capacity(&inter),
                    cert.value,
                    "intersection of min cuts"
                );
                checked += 1;
            }
        }
        for &e in &lattice.essential_arcs(&net) {
            for cut in &cuts {
                assert!(
                    cut[net.tail[e] as usize] && !cut[net.head[e] as usize],
                    "essential arc must cross every minimum cut"
                );
            }
        }
    }
    assert!(
        checked > 100,
        "expected a meaningful number of lattice pairs"
    );
}

#[test]
fn witness_relocation_is_exact() {
    let mut rng = Rng::new(0x9A77_1CE5);
    let mut some = 0;
    let mut none = 0;
    for _ in 0..400 {
        let n = 3 + rng.below(4) as usize;
        let net = random_network_range(&mut rng, n, n as u64, 2 * n as u64, 6);
        let cert = certify(&net, 0, n - 1);
        let lattice = match lattice::build(&net, &cert.flow, 0, n - 1) {
            Some(l) => l,
            None => continue,
        };
        let cuts = match lattice.all_cuts(4096) {
            Some(c) => c,
            None => continue,
        };
        let updates: Vec<(usize, u64)> = (0..rng.range(1, 3))
            .map(|_| {
                let arc = rng.below(net.arc_count() as u64) as usize;
                (arc, rng.range(0, 6))
            })
            .collect();
        let new_net = net.apply(&updates);
        let feasible = new_net.is_feasible(&cert.flow, 0, n - 1);
        let forbidden: Vec<(usize, usize)> = updates
            .iter()
            .filter(|&&(e, _)| !net.is_self_loop(e))
            .map(|&(e, _)| (net.tail[e] as usize, net.head[e] as usize))
            .collect();
        let relocated = lattice.avoiding(&forbidden);
        let brute = if feasible {
            cuts.iter()
                .find(|cut| lattice::cut_survives(&net, cut, cert.value, &updates, &cert.flow))
                .cloned()
        } else {
            None
        };
        if feasible {
            assert_eq!(
                relocated.is_some(),
                brute.is_some(),
                "relocation must decide survival exactly for a feasible retained flow"
            );
        } else {
            assert!(
                brute.is_none(),
                "an infeasible retained flow admits no cut certificate"
            );
        }
        match relocated {
            Some(side) => {
                some += 1;
                assert_eq!(net.cut_capacity(&side), cert.value);
                for &(e, _) in &updates {
                    if net.is_self_loop(e) {
                        continue;
                    }
                    assert!(
                        !(side[net.tail[e] as usize] && !side[net.head[e] as usize]),
                        "relocated cut must avoid every changed arc"
                    );
                }
            }
            None => none += 1,
        }
    }
    assert!(some > 0 && none > 0, "both outcomes must be exercised");
}

#[test]
fn residual_refresh_is_complete_for_feasible_flows() {
    let mut rng = Rng::new(0x2EF2E5);
    for _ in 0..300 {
        let n = 3 + rng.below(4) as usize;
        let net = random_network_range(&mut rng, n, n as u64, 3 * n as u64, 10);
        let cert = certify(&net, 0, n - 1);
        let updates: Vec<_> = (0..rng.range(1, 4))
            .map(|_| {
                let arc = rng.below(net.arc_count() as u64) as usize;
                (arc, rng.range(0, 10))
            })
            .collect();
        let new_net = net.apply(&updates);
        match tracejit_reuse::refresh(&new_net, 0, n - 1, &cert.flow) {
            Some(side) => {
                assert_eq!(new_net.cut_capacity(&side), cert.value);
                let (oracle, _) = dinic(&new_net, 0, n - 1);
                assert_eq!(cert.value, oracle);
            }
            None => {
                let (oracle, _) = dinic(&new_net, 0, n - 1);
                assert!(
                    !new_net.is_feasible(&cert.flow, 0, n - 1) || oracle != cert.value,
                    "refresh may only fail when the retained result is not optimal"
                );
            }
        }
    }
}
