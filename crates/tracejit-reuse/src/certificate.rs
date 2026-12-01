//! Optimality certificates for maximum flow and their change-local checks.
//!
//! Two verifiers are kept deliberately separate: `verify_delta` checks the stored cut against the
//! change set only, while `verify_full` re-derives every proposition. An accepted `verify_delta`
//! implies `verify_full` only because the certificate was valid before the change; the tests assert
//! that implication rather than assuming it.

use crate::graph::{Network, Update};

/// A retained feasible flow together with a minimum-cut witness for its value.
#[derive(Clone, Debug)]
pub struct Certificate {
    pub flow: Vec<u64>,
    pub value: u128,
    pub side: Vec<bool>,
}

/// Why a change-local check ended where it did.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    /// The retained result is still certified optimal.
    Accepted,
    /// The retained flow violates a new capacity.
    Infeasible,
    /// The stored cut is no longer tight.
    CutBroken,
}

/// Build a certificate from a maximum flow. `None` if `(s,t)` is disconnected.
pub fn certify(net: &Network, s: usize, t: usize) -> Certificate {
    let (value, flow) = crate::flow::dinic(net, s, t);
    let side = net.residual_reachable(&flow, s);
    Certificate { flow, value, side }
}

/// Complete verification: feasibility, a genuine `s`-`t` cut, and tightness of that cut.
pub fn verify_full(net: &Network, s: usize, t: usize, cert: &Certificate) -> bool {
    if !net.is_feasible(&cert.flow, s, t) {
        return false;
    }
    if !cert.side[s] || cert.side[t] {
        return false;
    }
    let value = net.value(&cert.flow);
    if value < 0 || value as u128 != cert.value {
        return false;
    }
    net.cut_capacity(&cert.side) == cert.value
}

/// `O(|Δ|)` change-local check against one stored cut.
///
/// Conservation and the flow value are invariant under a capacity edit, so only two propositions
/// can change: a retained flow may exceed a new capacity, and a capacity edit on a cut arc moves
/// the cut capacity away from the retained value.
pub fn verify_delta(net: &Network, cert: &Certificate, updates: &[Update]) -> Verdict {
    for &(e, cap) in updates {
        if cert.flow[e] > cap {
            return Verdict::Infeasible;
        }
    }
    for &(e, _) in updates {
        if net.is_self_loop(e) {
            continue;
        }
        if cert.side[net.tail[e] as usize] && !cert.side[net.head[e] as usize] {
            return Verdict::CutBroken;
        }
    }
    Verdict::Accepted
}

/// `O(|Δ|)` check for a monotone capacity decrease.
///
/// Theorem (Phase 15, Lemma 9): if every capacity weakly decreases and the retained flow is still
/// feasible, the flow is still maximum, because the residual graph of the retained flow on the new
/// capacities is a subgraph of the old residual graph. No cut information is needed.
pub fn verify_decrease(old: &Network, cert: &Certificate, updates: &[Update]) -> Verdict {
    for &(e, cap) in updates {
        // Monotonicity is a property of the transition, not of the new network alone. Without the
        // old capacities this verifier would accept an increase, which the theorem does not cover.
        if cap > old.cap[e] {
            return Verdict::Infeasible;
        }
        if cert.flow[e] > cap {
            return Verdict::Infeasible;
        }
    }
    // No full feasibility scan: the retained flow conserved at every vertex before the change,
    // conservation is independent of capacities, and every changed arc is checked above. Scanning
    // the whole graph here would turn an `O(|Δ|)` verifier into an `O(E)` one.
    Verdict::Accepted
}

/// Rebuild the cut witness from residual reachability on the updated network, `O(E)`.
/// Complete for feasible flows: a returned cut is always tight.
pub fn refresh(net_new: &Network, s: usize, t: usize, flow: &[u64]) -> Option<Vec<bool>> {
    if !net_new.is_feasible(flow, s, t) {
        return None;
    }
    let side = net_new.residual_reachable(flow, s);
    if side[t] {
        return None;
    }
    let value = net_new.value(flow);
    if value < 0 || net_new.cut_capacity(&side) != value as u128 {
        return None;
    }
    Some(side)
}

/// A cut-portfolio check: `O(k|Δ|)` with early exit on the first surviving cut.
pub fn verify_portfolio(
    net: &Network,
    flow: &[u64],
    value: u128,
    sides: &[Vec<bool>],
    updates: &[Update],
) -> Verdict {
    for &(e, cap) in updates {
        if flow[e] > cap {
            return Verdict::Infeasible;
        }
    }
    for side in sides {
        let mut tight = true;
        for &(e, _) in updates {
            if net.is_self_loop(e) {
                continue;
            }
            if side[net.tail[e] as usize] && !side[net.head[e] as usize] {
                tight = false;
                break;
            }
        }
        if tight {
            // The stored cut was tight before the change and no changed arc crosses it, so its
            // capacity is unchanged and still equals `value`. No arc scan is needed here; scanning
            // would silently turn an `O(k|Δ|)` check into an `O(kE)` one.
            debug_assert_eq!(net.cut_capacity(side), value);
            return Verdict::Accepted;
        }
    }
    Verdict::CutBroken
}

/// Certified bounds for an invalidated certificate: any feasible flow is a lower bound, any cut is
/// an upper bound. Returns `(lower, upper)` on the optimal value of `net_new`.
pub fn bounds(
    net_new: &Network,
    s: usize,
    t: usize,
    flow: &[u64],
    sides: &[Vec<bool>],
) -> (u128, u128) {
    let lower = if net_new.is_feasible(flow, s, t) {
        net_new.value(flow).max(0) as u128
    } else {
        0
    };
    let mut upper = net_new.cut_capacity(&{
        let mut side = vec![true; net_new.n];
        side[t] = false;
        side
    });
    for side in sides {
        if side[s] && !side[t] {
            upper = upper.min(net_new.cut_capacity(side));
        }
    }
    (lower, upper)
}
