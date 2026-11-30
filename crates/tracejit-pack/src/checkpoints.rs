//! Bounded checkpoint placement — exact dynamic program plus the baselines it is compared with.
//!
//! For a chronological sequence of objects, a stored representation is either a *full* object
//! (cost `F[i]`) or a *delta* against its immediate predecessor (cost `D[i]`). A delta chain may
//! not exceed `K` links, so an object at depth `d` (0 = full) requires `d + 1` stored objects to
//! reconstruct.
//!
//! ## Recurrence
//!
//! Let `best(i, d)` be the minimum cost of objects `0..=i` where object `i` sits at depth `d`.
//!
//! ```text
//! best(0, 0) = F[0]
//! best(i, 0) = F[i] + min_{d <= K} best(i-1, d)
//! best(i, d) = D[i] + best(i-1, d-1)          for 1 <= d <= K, i >= 1
//! ```
//!
//! The answer is `min_d best(n-1, d)`. This is exact because the chain constraint is local: the
//! only information the rest of the sequence needs about object `i` is its depth. It is O(n·K).
//!
//! ## Read cost
//!
//! Reconstruction cost is separate from storage and is *not* additive in a way a single-shot
//! minimum captures: fewer, deeper chains save bytes and cost reads. Rather than pretend a
//! two-objective optimum exists, the planner minimizes
//!
//! ```text
//! stored_bytes + lambda * sum(d_i + 1)
//! ```
//!
//! for a supplied `lambda`, in tenths of a byte per read step. Sweeping `lambda` yields points on
//! the storage/read Pareto frontier; each point is exact for its own objective. No claim is made
//! that these points are globally optimal for any other weighting.

/// One object's chronological costs, in bytes.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct Costs {
    /// Bytes to store object `i` as a full representation.
    pub full: u64,
    /// Bytes to store object `i` as a delta against object `i - 1`. `None` for `i == 0`.
    pub delta: Option<u64>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Plan {
    /// `true` when object `i` is stored in full (a checkpoint).
    pub full: Vec<bool>,
    pub stored_bytes: u64,
    /// Sum of `depth + 1` over all objects: the number of stored objects a full chronological
    /// reconstruction walks.
    pub read_steps: u64,
    pub max_depth: u16,
}

impl Plan {
    pub fn storage_only(stored_bytes: u64) -> Self {
        Self {
            full: Vec::new(),
            stored_bytes,
            read_steps: 0,
            max_depth: 0,
        }
    }
}

const INF: u64 = u64::MAX / 4;

/// Exact minimum-storage placement subject to a maximum chain depth.
pub fn plan_min_storage(costs: &[Costs], max_depth: u16) -> Plan {
    plan_penalized(costs, max_depth, 0)
}

/// Exact placement minimizing `stored_bytes * 10 + lambda_tenths * read_steps`.
pub fn plan_penalized(costs: &[Costs], max_depth: u16, lambda_tenths: u64) -> Plan {
    let n = costs.len();
    if n == 0 {
        return Plan::storage_only(0);
    }
    let k = usize::from(max_depth);
    // `best[i][d]` and the choice that produced it.
    let width = k + 1;
    let mut best = vec![INF; n * width];
    let mut from = vec![u16::MAX; n * width];
    let step = lambda_tenths;
    best[0] = costs[0].full.saturating_mul(10).saturating_add(step);
    for i in 1..n {
        // Full object: cheapest predecessor at any depth.
        let mut cheapest = INF;
        let mut cheapest_depth = u16::MAX;
        for d in 0..=k {
            let value = best[(i - 1) * width + d];
            if value < cheapest {
                cheapest = value;
                cheapest_depth = d as u16;
            }
        }
        if cheapest < INF {
            best[i * width] = cheapest
                .saturating_add(costs[i].full.saturating_mul(10))
                .saturating_add(step);
            from[i * width] = cheapest_depth;
        }
        // Delta at depth d: predecessor must be at depth d - 1.
        if let Some(delta) = costs[i].delta {
            for d in 1..=k {
                let previous = best[(i - 1) * width + (d - 1)];
                if previous >= INF {
                    continue;
                }
                best[i * width + d] = previous
                    .saturating_add(delta.saturating_mul(10))
                    .saturating_add(step.saturating_mul(d as u64 + 1));
                from[i * width + d] = (d - 1) as u16;
            }
        }
    }
    let mut best_depth = 0usize;
    for d in 1..=k {
        if best[(n - 1) * width + d] < best[(n - 1) * width + best_depth] {
            best_depth = d;
        }
    }
    // Reconstruct.
    let mut full = vec![true; n];
    let mut depth = best_depth;
    let mut stored_bytes = 0u64;
    let mut read_steps = 0u64;
    let mut max_depth_seen = 0u16;
    for i in (0..n).rev() {
        full[i] = depth == 0;
        stored_bytes = stored_bytes.saturating_add(if depth == 0 {
            costs[i].full
        } else {
            costs[i].delta.unwrap_or(costs[i].full)
        });
        read_steps = read_steps.saturating_add(depth as u64 + 1);
        max_depth_seen = max_depth_seen.max(depth as u16);
        depth = usize::from(from[i * width + depth]);
    }
    Plan {
        full,
        stored_bytes,
        read_steps,
        max_depth: max_depth_seen,
    }
}

/// Exhaustive placement for small sequences, used to validate the recurrence.
pub fn plan_exhaustive(costs: &[Costs], max_depth: u16) -> Option<Plan> {
    let n = costs.len();
    if n == 0 {
        return Some(Plan::storage_only(0));
    }
    if n > 20 {
        return None;
    }
    let mut best: Option<Plan> = None;
    for mask in 0u32..(1u32 << (n - 1)) {
        let mut full = vec![true; n];
        for (index, entry) in full.iter_mut().enumerate().skip(1) {
            *entry = mask & (1 << (index - 1)) != 0;
        }
        let mut depth = 0u16;
        let mut stored = 0u64;
        let mut reads = 0u64;
        let mut deepest = 0u16;
        let mut feasible = true;
        for i in 0..n {
            if full[i] || i == 0 {
                depth = 0;
            } else {
                depth += 1;
                if depth > max_depth {
                    feasible = false;
                    break;
                }
            }
            stored = stored.saturating_add(if depth == 0 {
                costs[i].full
            } else {
                match costs[i].delta {
                    Some(delta) => delta,
                    None => {
                        feasible = false;
                        break;
                    }
                }
            });
            reads = reads.saturating_add(depth as u64 + 1);
            deepest = deepest.max(depth);
        }
        if !feasible {
            continue;
        }
        let plan = Plan {
            full,
            stored_bytes: stored,
            read_steps: reads,
            max_depth: deepest,
        };
        let better = match &best {
            None => true,
            Some(current) => stored < current.stored_bytes,
        };
        if better {
            best = Some(plan);
        }
    }
    best
}

/// C0: every object stored in full.
pub fn plan_every_full(costs: &[Costs]) -> Plan {
    Plan {
        full: vec![true; costs.len()],
        stored_bytes: costs.iter().map(|cost| cost.full).sum(),
        read_steps: costs.len() as u64,
        max_depth: 0,
    }
}

/// C1: a full representation every `max_depth + 1` objects.
pub fn plan_periodic(costs: &[Costs], max_depth: u16) -> Plan {
    let period = usize::from(max_depth) + 1;
    let mut full = vec![false; costs.len()];
    for (index, entry) in full.iter_mut().enumerate() {
        *entry = index % period == 0;
    }
    evaluate(costs, &full)
}

/// C3: take a delta only when it is smaller than the full object (ignoring depth).
pub fn plan_delta_if_smaller(costs: &[Costs], max_depth: u16) -> Plan {
    let mut full = vec![true; costs.len()];
    let mut depth = 0u16;
    for i in 1..costs.len() {
        let smaller = costs[i]
            .delta
            .is_some_and(|delta| delta < costs[i].full && depth < max_depth);
        full[i] = !smaller;
        depth = if smaller { depth + 1 } else { 0 };
    }
    evaluate(costs, &full)
}

/// C4: take a delta only when it saves more than its extra read step costs.
pub fn plan_read_cost_threshold(costs: &[Costs], max_depth: u16, lambda_tenths: u64) -> Plan {
    let mut full = vec![true; costs.len()];
    let mut depth = 0u16;
    for i in 1..costs.len() {
        let worth = costs[i].delta.is_some_and(|delta| {
            (costs[i].full.saturating_sub(delta)).saturating_mul(10) > lambda_tenths
                && depth < max_depth
        });
        full[i] = !worth;
        depth = if worth { depth + 1 } else { 0 };
    }
    evaluate(costs, &full)
}

/// Sum a placement's real costs, so every planner is compared through the same accounting.
pub fn evaluate(costs: &[Costs], full: &[bool]) -> Plan {
    let mut depth = 0u16;
    let mut stored = 0u64;
    let mut reads = 0u64;
    let mut deepest = 0u16;
    for (i, is_full) in full.iter().enumerate() {
        if *is_full || i == 0 {
            depth = 0;
        } else {
            depth += 1;
        }
        stored = stored.saturating_add(if depth == 0 {
            costs[i].full
        } else {
            costs[i].delta.unwrap_or(costs[i].full)
        });
        reads = reads.saturating_add(depth as u64 + 1);
        deepest = deepest.max(depth);
    }
    Plan {
        full: full.to_vec(),
        stored_bytes: stored,
        read_steps: reads,
        max_depth: deepest,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Deterministic LCG: no external dependency, and failures reproduce by seed.
    struct Lcg(u64);

    impl Lcg {
        fn next(&mut self) -> u64 {
            self.0 = self
                .0
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            self.0 >> 33
        }
    }

    fn random_costs(seed: u64, n: usize) -> Vec<Costs> {
        let mut rng = Lcg(seed);
        let mut costs = Vec::new();
        for index in 0..n {
            let full = 200 + rng.next() % 2000;
            let delta = if index == 0 {
                None
            } else {
                Some(20 + rng.next() % full)
            };
            costs.push(Costs { full, delta });
        }
        costs
    }

    #[test]
    fn the_recurrence_matches_exhaustive_enumeration() {
        for seed in 1..40u64 {
            for n in 0..=10usize {
                let costs = random_costs(seed, n);
                for max_depth in 1..=4u16 {
                    let dp = plan_min_storage(&costs, max_depth);
                    let brute = plan_exhaustive(&costs, max_depth).expect("small enough");
                    assert_eq!(
                        dp.stored_bytes, brute.stored_bytes,
                        "seed {seed} n {n} depth {max_depth}: dp {} vs brute {}",
                        dp.stored_bytes, brute.stored_bytes
                    );
                    assert!(dp.max_depth <= max_depth);
                }
            }
        }
    }

    #[test]
    fn the_plan_reconstructs_every_object_within_the_depth_bound() {
        let costs = random_costs(9, 120);
        for max_depth in 1..=8u16 {
            let plan = plan_min_storage(&costs, max_depth);
            assert_eq!(plan.full.len(), costs.len());
            let mut depth = 0u16;
            for (index, is_full) in plan.full.iter().enumerate() {
                depth = if *is_full || index == 0 { 0 } else { depth + 1 };
                assert!(depth <= max_depth, "depth {depth} exceeds {max_depth}");
            }
            assert_eq!(plan, evaluate(&costs, &plan.full));
        }
    }

    #[test]
    fn a_read_penalty_never_increases_the_measured_read_cost() {
        let costs = random_costs(11, 60);
        let mut previous_reads = u64::MAX;
        for lambda in [0u64, 5, 20, 80, 400] {
            let plan = plan_penalized(&costs, 6, lambda);
            assert!(
                plan.read_steps <= previous_reads,
                "lambda {lambda}: reads {} did not improve on {previous_reads}",
                plan.read_steps
            );
            previous_reads = plan.read_steps;
        }
    }

    #[test]
    fn a_cheap_delta_is_always_taken_by_the_storage_optimum() {
        let costs: Vec<Costs> = (0..10)
            .map(|index| Costs {
                full: 1000,
                delta: (index > 0).then_some(10),
            })
            .collect();
        let plan = plan_min_storage(&costs, 16);
        assert!(plan.full[0]);
        assert!(plan.full[1..].iter().all(|full| !full));
        assert_eq!(plan.stored_bytes, 1000 + 9 * 10);
    }
}
