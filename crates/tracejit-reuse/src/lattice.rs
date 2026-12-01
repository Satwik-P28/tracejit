//! The minimum-cut lattice (Picard–Queyranne), witness relocation, and portfolio selection.
//!
//! All minimum cuts of a capacitated graph are exactly the successor-closed sets of the
//! condensation of the residual graph of a maximum flow that contain the source component and
//! exclude the sink component. This module builds that condensation, decides exactly whether a
//! minimum cut avoiding a given set of arcs exists, and evaluates portfolios of stored cuts.

use crate::graph::{Network, Update};

/// Condensation of the residual graph of a maximum flow.
#[derive(Clone, Debug)]
pub struct Lattice {
    pub comp: Vec<u32>,
    pub ncomp: usize,
    pub succ: Vec<Vec<u32>>,
    pub pred: Vec<Vec<u32>>,
    pub source_comp: u32,
    pub sink_comp: u32,
}

/// Build the residual condensation. `None` when `flow` is not maximum (the sink is residual
/// reachable) or is infeasible.
pub fn build(net: &Network, flow: &[u64], s: usize, t: usize) -> Option<Lattice> {
    if !net.is_feasible(flow, s, t) {
        return None;
    }
    let succ_v = net.residual_succ(flow);
    if reachable(&succ_v, s)[t] {
        return None;
    }
    let pred_v = net.residual_pred(&succ_v);
    let (comp, ncomp) = kosaraju(&succ_v, &pred_v);
    let mut succ = vec![Vec::new(); ncomp];
    let mut pred = vec![Vec::new(); ncomp];
    for u in 0..net.n {
        for &v in &succ_v[u] {
            let (cu, cv) = (comp[u] as usize, comp[v as usize] as usize);
            if cu != cv && !succ[cu].contains(&(cv as u32)) {
                succ[cu].push(cv as u32);
                pred[cv].push(cu as u32);
            }
        }
    }
    let source_comp = comp[s];
    let sink_comp = comp[t];
    Some(Lattice {
        comp,
        ncomp,
        succ,
        pred,
        source_comp,
        sink_comp,
    })
}

fn kosaraju(succ: &[Vec<u32>], pred: &[Vec<u32>]) -> (Vec<u32>, usize) {
    let n = succ.len();
    let mut seen = vec![false; n];
    let mut order = Vec::with_capacity(n);
    for start in 0..n {
        if seen[start] {
            continue;
        }
        seen[start] = true;
        let mut stack = vec![(start, 0usize)];
        while let Some((v, index)) = stack.pop() {
            if index < succ[v].len() {
                stack.push((v, index + 1));
                let w = succ[v][index] as usize;
                if !seen[w] {
                    seen[w] = true;
                    stack.push((w, 0));
                }
            } else {
                order.push(v);
            }
        }
    }
    let mut comp = vec![u32::MAX; n];
    let mut ncomp = 0usize;
    for &start in order.iter().rev() {
        if comp[start] != u32::MAX {
            continue;
        }
        comp[start] = ncomp as u32;
        let mut stack = vec![start];
        while let Some(v) = stack.pop() {
            for &u in &pred[v] {
                if comp[u as usize] == u32::MAX {
                    comp[u as usize] = ncomp as u32;
                    stack.push(u as usize);
                }
            }
        }
        ncomp += 1;
    }
    (comp, ncomp)
}

fn reachable(succ: &[Vec<u32>], start: usize) -> Vec<bool> {
    let mut seen = vec![false; succ.len()];
    seen[start] = true;
    let mut stack = vec![start];
    while let Some(v) = stack.pop() {
        for &w in &succ[v] {
            if !seen[w as usize] {
                seen[w as usize] = true;
                stack.push(w as usize);
            }
        }
    }
    seen
}

impl Lattice {
    /// Components reachable from the source component: the source-minimal minimum cut.
    pub fn minimal_side(&self) -> Vec<bool> {
        let set = reachable(&self.succ, self.source_comp as usize);
        self.side_from(&set)
    }

    /// Complement of the components that can reach the sink: the sink-maximal minimum cut.
    pub fn maximal_side(&self) -> Vec<bool> {
        let mut set = reachable(&self.pred, self.sink_comp as usize);
        for value in set.iter_mut() {
            *value = !*value;
        }
        self.side_from(&set)
    }

    fn side_from(&self, set: &[bool]) -> Vec<bool> {
        self.comp.iter().map(|&c| set[c as usize]).collect()
    }

    /// Arcs that cross every minimum cut.
    ///
    /// Lemma 13: an arc crosses every minimum cut iff its tail component is reachable from the
    /// source component and its head component can reach the sink component.
    pub fn essential_arcs(&self, net: &Network) -> Vec<usize> {
        let from_source = reachable(&self.succ, self.source_comp as usize);
        let to_sink = reachable(&self.pred, self.sink_comp as usize);
        (0..net.arc_count())
            .filter(|&e| {
                if net.is_self_loop(e) {
                    return false;
                }
                let tail = self.comp[net.tail[e] as usize] as usize;
                let head = self.comp[net.head[e] as usize] as usize;
                from_source[tail] && to_sink[head]
            })
            .collect()
    }

    /// Decide exactly whether some minimum cut avoids every arc in `forbidden`.
    ///
    /// A minimum cut is successor-closed in the condensation. Forbidding an arc `u -> v` from
    /// crossing means requiring `u ∈ X ⇒ v ∈ X`, i.e. adding the closure edge `u -> v`. The least
    /// closed set containing the source component is then unique; if it excludes the sink
    /// component, every added constraint is satisfiable simultaneously and that set is a minimum
    /// cut avoiding all forbidden arcs. If it contains the sink, no minimum cut does.
    pub fn avoiding(&self, forbidden: &[(usize, usize)]) -> Option<Vec<bool>> {
        let mut set = vec![false; self.ncomp];
        let mut stack = vec![self.source_comp as usize];
        set[self.source_comp as usize] = true;
        // Extra closure edges, indexed by head component.
        let mut extra: Vec<Vec<u32>> = vec![Vec::new(); self.ncomp];
        for &(tail, head) in forbidden {
            let (ct, ch) = (self.comp[tail] as usize, self.comp[head] as usize);
            if ct != ch {
                // Forbid `tail ∈ X ∧ head ∉ X`: including the tail must include the head.
                extra[ct].push(ch as u32);
            }
        }
        while let Some(v) = stack.pop() {
            for &w in &self.succ[v] {
                if !set[w as usize] {
                    set[w as usize] = true;
                    stack.push(w as usize);
                }
            }
            for &w in &extra[v] {
                if !set[w as usize] {
                    set[w as usize] = true;
                    stack.push(w as usize);
                }
            }
        }
        if set[self.sink_comp as usize] {
            return None;
        }
        Some(self.side_from(&set))
    }

    /// Every minimum cut, for small condensations only.
    pub fn all_cuts(&self, limit: usize) -> Option<Vec<Vec<bool>>> {
        if self.ncomp > 18 {
            return None;
        }
        let mut sides = Vec::new();
        for mask in 0..(1u32 << self.ncomp) {
            let mut set = vec![false; self.ncomp];
            for (c, slot) in set.iter_mut().enumerate() {
                *slot = mask & (1 << c) != 0;
            }
            if !set[self.source_comp as usize] || set[self.sink_comp as usize] {
                continue;
            }
            let mut closed = true;
            for (u, slots) in set.iter().enumerate() {
                if !*slots {
                    continue;
                }
                for &v in &self.succ[u] {
                    if !set[v as usize] {
                        closed = false;
                        break;
                    }
                }
                if !closed {
                    break;
                }
            }
            if closed {
                sides.push(self.side_from(&set));
                if sides.len() >= limit {
                    return Some(sides);
                }
            }
        }
        Some(sides)
    }
}

/// Whether a stored cut still certifies `value` after `updates`.
pub fn cut_survives(
    net: &Network,
    side: &[bool],
    value: u128,
    updates: &[Update],
    flow: &[u64],
) -> bool {
    for &(e, cap) in updates {
        if flow[e] > cap {
            return false;
        }
        if net.is_self_loop(e) {
            continue;
        }
        if side[net.tail[e] as usize] && !side[net.head[e] as usize] {
            return false;
        }
    }
    let mut capacity = 0u128;
    for e in 0..net.arc_count() {
        if net.is_self_loop(e) {
            continue;
        }
        if side[net.tail[e] as usize] && !side[net.head[e] as usize] {
            capacity += u128::from(net.cap[e]);
        }
    }
    capacity == value
}

/// A mutation scenario: a batch of capacity updates.
pub type Scenario = Vec<Update>;

/// Number of scenarios covered by a set of candidate cuts.
pub fn covered(
    cuts: &[&[bool]],
    net: &Network,
    flow: &[u64],
    value: u128,
    scenarios: &[Scenario],
) -> usize {
    scenarios
        .iter()
        .filter(|updates| {
            cuts.iter()
                .any(|side| cut_survives(net, side, value, updates, flow))
        })
        .count()
}

/// Greedy maximum coverage: repeatedly add the candidate covering the most uncovered scenarios.
pub fn greedy_portfolio(
    candidates: &[Vec<bool>],
    net: &Network,
    flow: &[u64],
    value: u128,
    scenarios: &[Scenario],
    k: usize,
) -> Vec<usize> {
    let mut chosen: Vec<usize> = Vec::new();
    let mut remaining: Vec<usize> = (0..scenarios.len()).collect();
    while chosen.len() < k {
        let mut best = None;
        let mut best_gain = 0usize;
        for (index, side) in candidates.iter().enumerate() {
            if chosen.contains(&index) {
                continue;
            }
            let gain = remaining
                .iter()
                .filter(|&&s| cut_survives(net, side, value, &scenarios[s], flow))
                .count();
            if gain > best_gain {
                best_gain = gain;
                best = Some(index);
            }
        }
        match best {
            Some(index) => {
                chosen.push(index);
                remaining.retain(|&s| {
                    !cut_survives(net, &candidates[index], value, &scenarios[s], flow)
                });
            }
            None => break,
        }
    }
    chosen
}

/// Exhaustive optimal portfolio of at most `k` cuts (small candidate sets only).
pub fn optimal_portfolio(
    candidates: &[Vec<bool>],
    net: &Network,
    flow: &[u64],
    value: u128,
    scenarios: &[Scenario],
    k: usize,
) -> Vec<usize> {
    let n = candidates.len();
    if n > 20 || k > 4 {
        return greedy_portfolio(candidates, net, flow, value, scenarios, k);
    }
    let mut best: Vec<usize> = Vec::new();
    let mut best_cover = 0usize;
    for mask in 0..(1u32 << n) {
        if mask.count_ones() as usize > k {
            continue;
        }
        let subset: Vec<usize> = (0..n).filter(|&i| mask & (1 << i) != 0).collect();
        let sides: Vec<&[bool]> = subset.iter().map(|&i| candidates[i].as_slice()).collect();
        let cover = covered(&sides, net, flow, value, scenarios);
        if cover > best_cover {
            best_cover = cover;
            best = subset;
        }
    }
    best
}
