//! Independent maximum-flow implementations and an exhaustive oracle.
//!
//! `dinic`, `push_relabel` and `oracle_min_cut` are independent of each other; the tests assert
//! they agree. The oracle enumerates every source-side cut for small graphs.

use crate::graph::Network;
use std::collections::VecDeque;

/// Dinic blocking-flow maximum flow. Returns `(value, flow)`.
pub fn dinic(net: &Network, s: usize, t: usize) -> (u128, Vec<u64>) {
    let mut flow = vec![0u64; net.arc_count()];
    if s == t {
        return (0, flow);
    }
    loop {
        let mut level = vec![-1i32; net.n];
        level[s] = 0;
        let mut queue = VecDeque::new();
        queue.push_back(s);
        while let Some(v) = queue.pop_front() {
            for &e in &net.out[v] {
                let e = e as usize;
                if net.is_self_loop(e) {
                    continue;
                }
                let w = net.head[e] as usize;
                if flow[e] < net.cap[e] && level[w] < 0 {
                    level[w] = level[v] + 1;
                    queue.push_back(w);
                }
            }
            for &e in &net.inc[v] {
                let e = e as usize;
                if net.is_self_loop(e) {
                    continue;
                }
                let w = net.tail[e] as usize;
                if flow[e] > 0 && level[w] < 0 {
                    level[w] = level[v] + 1;
                    queue.push_back(w);
                }
            }
        }
        if level[t] < 0 {
            break;
        }
        let mut it = vec![0usize; net.n];
        loop {
            let pushed = augment(net, &mut flow, &level, &mut it, s, t, u64::MAX);
            if pushed == 0 {
                break;
            }
        }
    }
    (net.value(&flow).max(0) as u128, flow)
}

fn degree(net: &Network, v: usize) -> usize {
    net.out[v].len() + net.inc[v].len()
}

/// One augmenting path in the level graph, iterative over the adjacency index.
fn augment(
    net: &Network,
    flow: &mut [u64],
    level: &[i32],
    it: &mut [usize],
    v: usize,
    t: usize,
    limit: u64,
) -> u64 {
    if v == t {
        return limit;
    }
    while it[v] < degree(net, v) {
        let index = it[v];
        let (arc, forward) = if index < net.out[v].len() {
            (net.out[v][index] as usize, true)
        } else {
            (net.inc[v][index - net.out[v].len()] as usize, false)
        };
        let (w, residual) = if forward {
            (net.head[arc] as usize, net.cap[arc] - flow[arc])
        } else {
            (net.tail[arc] as usize, flow[arc])
        };
        if residual > 0 && level[w] == level[v] + 1 {
            let pushed = augment(net, flow, level, it, w, t, limit.min(residual));
            if pushed > 0 {
                if forward {
                    flow[arc] += pushed;
                } else {
                    flow[arc] -= pushed;
                }
                return pushed;
            }
        }
        it[v] += 1;
    }
    0
}

/// FIFO push-relabel. Iterative, so graph size is not limited by the call stack.
pub fn push_relabel(net: &Network, s: usize, t: usize) -> (u128, Vec<u64>) {
    let n = net.n;
    let mut flow = vec![0u64; net.arc_count()];
    if s == t {
        return (0, flow);
    }
    let mut excess = vec![0i128; n];
    let mut height = vec![0u32; n];
    let mut current = vec![0usize; n];
    let mut adj: Vec<Vec<(usize, bool)>> = vec![Vec::new(); n];
    for e in 0..net.arc_count() {
        if net.is_self_loop(e) {
            continue;
        }
        let u = net.tail[e] as usize;
        let v = net.head[e] as usize;
        adj[u].push((e, true));
        adj[v].push((e, false));
    }
    height[s] = n as u32;
    for e in 0..net.arc_count() {
        if net.is_self_loop(e) || net.tail[e] as usize != s {
            continue;
        }
        let c = net.cap[e];
        if c == 0 {
            continue;
        }
        flow[e] = c;
        excess[s] -= i128::from(c);
        excess[net.head[e] as usize] += i128::from(c);
    }
    let mut queue = VecDeque::new();
    let mut active = vec![false; n];
    for v in 0..n {
        if v != s && v != t && excess[v] > 0 {
            active[v] = true;
            queue.push_back(v);
        }
    }
    while let Some(v) = queue.pop_front() {
        active[v] = false;
        while excess[v] > 0 {
            if current[v] == adj[v].len() {
                // Relabel to one above the lowest neighbour that still has residual capacity.
                let mut best = u32::MAX;
                for &(e, forward) in &adj[v] {
                    let residual = if forward {
                        net.cap[e] - flow[e]
                    } else {
                        flow[e]
                    };
                    if residual > 0 {
                        let w = if forward {
                            net.head[e] as usize
                        } else {
                            net.tail[e] as usize
                        };
                        best = best.min(height[w]);
                    }
                }
                height[v] = if best == u32::MAX {
                    2 * n as u32 + 1
                } else {
                    best + 1
                };
                current[v] = 0;
                if height[v] > 2 * n as u32 {
                    break;
                }
                continue;
            }
            let (e, forward) = adj[v][current[v]];
            let (w, residual) = if forward {
                (net.head[e] as usize, net.cap[e] - flow[e])
            } else {
                (net.tail[e] as usize, flow[e])
            };
            if residual > 0 && height[v] == height[w] + 1 {
                let pushed = excess[v].min(i128::from(residual)) as u64;
                if forward {
                    flow[e] += pushed;
                } else {
                    flow[e] -= pushed;
                }
                excess[v] -= i128::from(pushed);
                excess[w] += i128::from(pushed);
                if w != s && w != t && !active[w] && excess[w] > 0 {
                    active[w] = true;
                    queue.push_back(w);
                }
            } else {
                current[v] += 1;
            }
        }
        if excess[v] > 0 && height[v] <= 2 * n as u32 && !active[v] {
            active[v] = true;
            queue.push_back(v);
        }
    }
    (excess[t].max(0) as u128, flow)
}

/// Edmonds–Karp, used as a third independent implementation on small graphs.
pub fn edmonds_karp(net: &Network, s: usize, t: usize) -> (u128, Vec<u64>) {
    let mut flow = vec![0u64; net.arc_count()];
    if s == t {
        return (0, flow);
    }
    loop {
        let mut parent: Vec<Option<(usize, bool)>> = vec![None; net.n];
        let mut seen = vec![false; net.n];
        seen[s] = true;
        let mut queue = VecDeque::new();
        queue.push_back(s);
        while let Some(v) = queue.pop_front() {
            for &e in &net.out[v] {
                let e = e as usize;
                if net.is_self_loop(e) {
                    continue;
                }
                let w = net.head[e] as usize;
                if !seen[w] && flow[e] < net.cap[e] {
                    seen[w] = true;
                    parent[w] = Some((e, true));
                    queue.push_back(w);
                }
            }
            for &e in &net.inc[v] {
                let e = e as usize;
                if net.is_self_loop(e) {
                    continue;
                }
                let w = net.tail[e] as usize;
                if !seen[w] && flow[e] > 0 {
                    seen[w] = true;
                    parent[w] = Some((e, false));
                    queue.push_back(w);
                }
            }
        }
        if !seen[t] {
            break;
        }
        let mut bottleneck = u64::MAX;
        let mut v = t;
        while v != s {
            let (e, forward) = parent[v].expect("path vertex has a parent");
            let residual = if forward {
                net.cap[e] - flow[e]
            } else {
                flow[e]
            };
            bottleneck = bottleneck.min(residual);
            v = if forward {
                net.tail[e] as usize
            } else {
                net.head[e] as usize
            };
        }
        let mut v = t;
        while v != s {
            let (e, forward) = parent[v].expect("path vertex has a parent");
            if forward {
                flow[e] += bottleneck;
                v = net.tail[e] as usize;
            } else {
                flow[e] -= bottleneck;
                v = net.head[e] as usize;
            }
        }
    }
    (net.value(&flow).max(0) as u128, flow)
}

/// Exhaustive minimum cut over all `2^(n-2)` source-side vertex sets. Small graphs only.
pub fn oracle_min_cut(net: &Network, s: usize, t: usize) -> Option<u128> {
    if net.n < 2 || net.n - 2 > 20 {
        return None;
    }
    let free: Vec<usize> = (0..net.n).filter(|&v| v != s && v != t).collect();
    let mut best = u128::MAX;
    for mask in 0..(1u32 << free.len()) {
        let mut side = vec![false; net.n];
        side[s] = true;
        for (i, &v) in free.iter().enumerate() {
            if mask & (1 << i) != 0 {
                side[v] = true;
            }
        }
        best = best.min(net.cut_capacity(&side));
    }
    Some(best)
}

/// A crude but valid warm start: reuse the old flow if it is feasible on the new capacities,
/// otherwise fall back to a full solve. Continuation from a feasible flow is done with Dinic on
/// the residual, which is exact.
pub fn warm_start(
    net_new: &Network,
    s: usize,
    t: usize,
    old_flow: &[u64],
) -> (u128, Vec<u64>, bool) {
    if net_new.is_feasible(old_flow, s, t) {
        let (value, flow) = continue_from(net_new, s, t, old_flow);
        (value, flow, true)
    } else {
        let (value, flow) = dinic(net_new, s, t);
        (value, flow, false)
    }
}

/// Augment an existing feasible flow to a maximum flow.
pub fn continue_from(net: &Network, s: usize, t: usize, start: &[u64]) -> (u128, Vec<u64>) {
    let mut flow = start.to_vec();
    loop {
        let mut level = vec![-1i32; net.n];
        level[s] = 0;
        let mut queue = VecDeque::new();
        queue.push_back(s);
        while let Some(v) = queue.pop_front() {
            for &e in &net.out[v] {
                let e = e as usize;
                if net.is_self_loop(e) {
                    continue;
                }
                let w = net.head[e] as usize;
                if flow[e] < net.cap[e] && level[w] < 0 {
                    level[w] = level[v] + 1;
                    queue.push_back(w);
                }
            }
            for &e in &net.inc[v] {
                let e = e as usize;
                if net.is_self_loop(e) {
                    continue;
                }
                let w = net.tail[e] as usize;
                if flow[e] > 0 && level[w] < 0 {
                    level[w] = level[v] + 1;
                    queue.push_back(w);
                }
            }
        }
        if level[t] < 0 {
            break;
        }
        let mut it = vec![0usize; net.n];
        loop {
            let pushed = augment(net, &mut flow, &level, &mut it, s, t, u64::MAX);
            if pushed == 0 {
                break;
            }
        }
    }
    (net.value(&flow).max(0) as u128, flow)
}
