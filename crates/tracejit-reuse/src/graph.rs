//! Compact directed capacitated graph with stable arc identity.
//!
//! Deliberate choices, all exercised by the tests:
//!
//! * parallel arcs are distinct and allowed;
//! * antiparallel arcs are distinct and allowed;
//! * self-loops are recorded with a stable id but carry no flow and never cross a cut;
//! * capacities are `u64`, flow values and cut capacities are accumulated in `u128`, and the
//!   difference of in/out flow is accumulated in `i128`, so no sum can wrap.

/// A directed capacitated multigraph.
#[derive(Clone, Debug)]
pub struct Network {
    pub n: usize,
    pub tail: Vec<u32>,
    pub head: Vec<u32>,
    pub cap: Vec<u64>,
    /// Outgoing arc ids per vertex, including self-loops.
    pub out: Vec<Vec<u32>>,
    /// Incoming arc ids per vertex, including self-loops.
    pub inc: Vec<Vec<u32>>,
}

/// A capacity update: the new capacity of an existing arc.
pub type Update = (usize, u64);

impl Network {
    pub fn new(n: usize) -> Self {
        Self {
            n,
            tail: Vec::new(),
            head: Vec::new(),
            cap: Vec::new(),
            out: vec![Vec::new(); n],
            inc: vec![Vec::new(); n],
        }
    }

    pub fn add_arc(&mut self, tail: u32, head: u32, cap: u64) -> usize {
        assert!((tail as usize) < self.n && (head as usize) < self.n);
        let id = self.cap.len();
        self.tail.push(tail);
        self.head.push(head);
        self.cap.push(cap);
        self.out[tail as usize].push(id as u32);
        self.inc[head as usize].push(id as u32);
        id
    }

    pub fn arc_count(&self) -> usize {
        self.cap.len()
    }

    pub fn is_self_loop(&self, e: usize) -> bool {
        self.tail[e] == self.head[e]
    }

    /// Flow value: net outflow of the source. Self-loops cancel and are skipped.
    pub fn value(&self, flow: &[u64]) -> i128 {
        let mut value: i128 = 0;
        let s = 0usize;
        for &e in &self.out[s] {
            if self.is_self_loop(e as usize) {
                continue;
            }
            value += i128::from(flow[e as usize]);
        }
        for &e in &self.inc[s] {
            if self.is_self_loop(e as usize) {
                continue;
            }
            value -= i128::from(flow[e as usize]);
        }
        value
    }

    /// Capacity of the cut whose source side is `side`.
    pub fn cut_capacity(&self, side: &[bool]) -> u128 {
        let mut total: u128 = 0;
        for e in 0..self.arc_count() {
            if self.is_self_loop(e) {
                continue;
            }
            if side[self.tail[e] as usize] && !side[self.head[e] as usize] {
                total += u128::from(self.cap[e]);
            }
        }
        total
    }

    /// Number of arcs crossing the cut.
    pub fn cut_arcs(&self, side: &[bool]) -> Vec<usize> {
        (0..self.arc_count())
            .filter(|&e| {
                !self.is_self_loop(e) && side[self.tail[e] as usize] && !side[self.head[e] as usize]
            })
            .collect()
    }

    /// Apply a capacity update batch, returning the updated network. Updates are absolute values.
    pub fn apply(&self, updates: &[Update]) -> Network {
        let mut next = self.clone();
        for &(e, cap) in updates {
            next.cap[e] = cap;
        }
        next
    }

    /// A feasible flow respects every capacity and conserves flow at every nonterminal vertex.
    pub fn is_feasible(&self, flow: &[u64], s: usize, t: usize) -> bool {
        if flow.len() != self.arc_count() {
            return false;
        }
        let mut balance = vec![0i128; self.n];
        for (e, &arc_flow) in flow[..self.arc_count()].iter().enumerate() {
            if arc_flow > self.cap[e] {
                return false;
            }
            if self.is_self_loop(e) {
                continue;
            }
            let u = self.tail[e] as usize;
            let v = self.head[e] as usize;
            balance[u] -= i128::from(arc_flow);
            balance[v] += i128::from(arc_flow);
        }
        for (v, &net_flow) in balance.iter().enumerate() {
            if v != s && v != t && net_flow != 0 {
                return false;
            }
        }
        true
    }

    /// The cut induced by the vertices reachable from `s` in the residual graph of `flow`.
    ///
    /// This is the source-minimal minimum cut when `flow` is maximum.
    pub fn residual_reachable(&self, flow: &[u64], s: usize) -> Vec<bool> {
        let mut seen = vec![false; self.n];
        let mut stack = vec![s];
        seen[s] = true;
        while let Some(v) = stack.pop() {
            for &e in &self.out[v] {
                let e = e as usize;
                if self.is_self_loop(e) {
                    continue;
                }
                let w = self.head[e] as usize;
                if !seen[w] && flow[e] < self.cap[e] {
                    seen[w] = true;
                    stack.push(w);
                }
            }
            for &e in &self.inc[v] {
                let e = e as usize;
                if self.is_self_loop(e) {
                    continue;
                }
                let w = self.tail[e] as usize;
                if !seen[w] && flow[e] > 0 {
                    seen[w] = true;
                    stack.push(w);
                }
            }
        }
        seen
    }

    /// Successor lists of the residual graph, self-loops dropped.
    pub fn residual_succ(&self, flow: &[u64]) -> Vec<Vec<u32>> {
        let mut succ = vec![Vec::new(); self.n];
        for (e, &arc_flow) in flow[..self.arc_count()].iter().enumerate() {
            if self.is_self_loop(e) {
                continue;
            }
            let u = self.tail[e] as usize;
            let v = self.head[e] as usize;
            if arc_flow < self.cap[e] {
                succ[u].push(v as u32);
            }
            if arc_flow > 0 {
                succ[v].push(u as u32);
            }
        }
        succ
    }

    pub fn residual_pred(&self, succ: &[Vec<u32>]) -> Vec<Vec<u32>> {
        let mut pred = vec![Vec::new(); self.n];
        for (u, list) in succ.iter().enumerate() {
            for &v in list {
                pred[v as usize].push(u as u32);
            }
        }
        pred
    }
}

/// Deterministic xorshift64* generator: no dependency, reproducible seeds.
#[derive(Clone, Debug)]
pub struct Rng(pub u64);

impl Rng {
    pub fn new(seed: u64) -> Self {
        Self(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1)
    }

    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    pub fn below(&mut self, bound: u64) -> u64 {
        if bound == 0 {
            0
        } else {
            self.next_u64() % bound
        }
    }

    /// Uniform in `lo..=hi`.
    pub fn range(&mut self, lo: u64, hi: u64) -> u64 {
        if hi <= lo {
            lo
        } else {
            lo + self.below(hi - lo + 1)
        }
    }
}
