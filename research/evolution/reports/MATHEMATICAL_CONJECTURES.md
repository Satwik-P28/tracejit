# Mathematical conjectures and results

Evidence classes: `proved` (paper proof), `bounded-exhaustive` (all instances in a stated box),
`measured` (experiment), `blocked` (tooling absent). No finite test is called a proof.

| id | status | class | statement | evidence |
| --- | --- | --- | --- | --- |
| A1 | supported after one correction | proved + measured | Certified top-k reuse beats a maintained sorted index iff the result survives at least s* = 1 - |delta|(2ceil(log2 n) - 1) / (n(1 + ceil(log2 n))) of queries. The crossover is decreasing in the change width |delta|, so *wide* updates favour the certificate and narrow ones favour the index. | Lemma A1; the first form of the law was falsified by its own validation (N15-5) and is reported as a correction, not silently replaced |
| A2 | supported | proved + bounded-exhaustive | No scan-free repair policy is exact: the entering element is not determined by (R, phi, delta), so exact repair needs a rescan or an exact order structure. | Lemma A2; 738/3888 exhaustive failures and a minimised witness |
| D1 | supported (original duality conjecture falsified) | proved + bounded-exhaustive | Input-closed certificate states are closed under union AND intersection (a distributive lattice of down-sets), not a meet-semilattice as this phase first conjectured; the minimum sound certificate for a target is its backward closure, which is the least fixed point of an extensive, monotone, idempotent operator. | Lemma D2/D3; exhaustive over every DAG with at most 4 nodes; the falsified form is N15-4 |
| D2 | supported | bounded-exhaustive | Predecessor-set certificates with an existential witness condition form a join-semilattice without meets. | independently re-derives the recovered Phase-14 Lemma 3 on every DAG on at most 4 nodes |
| D4 | supported | proved + measured | Guarded verification costs the intersect of the target cone and the change cone, so its advantage vanishes exactly when the change set lies inside the target's cone. | Lemma D1; limit_D1 shows the vanishing regime on chains |
| L1 | supported | proved (counting) | A b-bit dependency summary cannot distinguish more than 2^b change patterns, so its false-accept rate on a c-bit change space is at least max(0, 1 - 2^b / 2^c). | pigeonhole bound; no experiment needed and none claimed |

## Order-theoretic findings

