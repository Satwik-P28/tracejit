# Formal results — Phase 16

Supersedes `FORMAL_RESULTS_PHASE15.md` where the two disagree. Every claim below carries
an evidence class, and the classes are not interchangeable:

| class | meaning |
| --- | --- |
| **proved** | argument written out here, checkable by hand |
| **machine-checked (bounded)** | an SMT solver returned `unsat` for the negation inside stated bounds |
| **bounded-exhaustive** | every instance in a stated finite family was checked |
| **measured** | produced by running this repository's code; true of those runs |
| **conjecture** | stated because it is interesting; not established |

A machine-checked statement about `n ≤ 4` is not a theorem about all `n`, and no row
below is allowed to pretend otherwise. A measurement is not a proof, and a proof is not a
measurement of cost.

---

## 1. Corrections to the Phase 15 record

### Correction A — the top-k indistinguishability witness was invalid

**What was claimed.** Lemma A2 said the repair information
`(top-k with keys, previous outsider boundary as a *lower bound*, Δ)` is insufficient, and
exhibited a pair of instances for `k = 2`.

**What was wrong.** The exhibited lower bound was not a lower bound for its first input:
the value it claimed for the first non-kept entry was above that entry's actual score, so
an algorithm given it would reject an instance consistent with its information. A witness
whose own premise is unsatisfiable establishes nothing.

**Corrected statement (proved).** Let `k = 2`, `X₁ = (10, 10, 9, 8)`, `X₂ = (10, 10, 9, 4)`,
and `Δ = {0 ↦ 0, 2 ↦ 5}`. Both instances give the repair algorithm exactly the same
information: `n = 4`, `k = 2`, `kept = (0, 1)` with keys `(10, 10)`, the *exact* previous
outsider boundary `(key 9, id 2)`, and the same update. After the update,

```
X₁' = (0, 10, 5, 8)   {0,1} ∪ {2} selected → new top-2 = (1, 3)
X₂' = (0, 10, 5, 4)   {0,1} ∪ {2} selected → new top-2 = (1, 2)
```

The answers differ, and the difference comes entirely from `X₁[3]` versus `X₂[3]`, which
the information never described. This witness survives the strongest form of the boundary
information (an exact key **and** the entrant's id), which is why it is a genuine repair.

**Scope (important).** This shows that *this* information is insufficient for an exact
repair. It is not an impossibility result for sublinear repair in general: additional
auxiliary state, selective probing of the hidden entries, a maintained partial order, or
restrictions on admissible updates can all change the answer. The Phase 15 text implied
more than the witness supports; that implication is withdrawn.

**Machine check.** `smt.repair_witness_bounds` encodes the question "do two instances with
identical information have different new top-k?" for `n ∈ {2,3,4}`, all `k`, alphabet
`< 4`, `|Δ| ≤ 2`. The rule *a witness exists exactly when `n > k + 1`* held on every row
(`rule_holds = true`), with `unsat` at `n = 2` and at every `n = k + 1`. The satisfying
model at `n = 3, k = 1` is re-checked outside the solver. Evidence:
`research/evidence16/campaign_A.json → smt.repair_witness`.

**Minimal witness size.** The smallest witness consistent with the *exact* boundary form is
`n = 3`, `k = 1`, `|Δ| = 2` (`formal16.minimal_witness_search`). The brief's `n = 4`
witness is the one that also survives an exact boundary *with* the entrant's id.

### Correction B — the false-accept lower bound was false

**What was claimed.** Collisions in a compact summary force a false-accept rate, hence a
lower bound on summary size for soundness.

**What was wrong.** The conclusion is about the wrong quantity. A *sound* verifier that
cannot resolve a cell rejects; it does not accept. Collisions cost false **rejects**.

**Corrected statement (proved + bounded-exhaustive).**

> **B1 (exact identification).** A deterministic summary that must name which of `D`
> patterns occurred needs at least `ceil(log2 D)` bits.
>
> **B2 (soundness).** For any verifier that accepts only when it can *prove* the pattern,
> false accepts are identically `0`; the cost of ambiguity is the mass of legal patterns
> inside mixed cells, which is the false-reject rate.

B2 is why no lower bound on summary size follows from soundness: a one-bit summary that
computes legality first resolves the whole space with `0` false accepts and `0` false
rejects. Over the full pattern space (bounded-exhaustive), the Phase 15 prediction was
`0.984`, while the sound verifier's false-accept rate is `0` and its false-reject rate is
`0.125`; an unsound "accept the whole cell" control reaches `0.125 – 0.875`. The old number
was not loose, it described a verifier nobody should ship.

**Replacement content that does have teeth** (proved, per instance): the identity
`false-reject = mass(legal patterns in mixed cells)` is exact, and
`extra bits to resolve the worst cell = log2(worst cell size)` gives the exchange rate
between state and queries. Those are identities, not asymptotic laws, and they are stated
as such.

### Correction C — the dependency cones were not reflexive

**What was claimed.** For a change set `C` and target `t`,
`S = descendants(C) ∩ ancestors(t)` is exactly what must be recomputed.

**What was wrong.** Both closures omitted their own argument, so a changed target and a
target with no descendants were mishandled: `t` itself could fall outside `S` and the
target's digest would never be recomputed.

**Corrected statement (proved).** With

```
A(C) = C ∪ descendants(C)          (affected closure)
T(t) = {t} ∪ ancestors(t)          (target closure)
S    = A(C) ∩ T(t)
```

the reduced recomputation reproduces the target digest **iff** `T(t) ⊆ A(C)`; when that
condition fails, at least one ancestor of `t` outside `A(C)` was invalidated and the target
must be recomputed from that point. `t ∈ S ∪ {t}` always, and `S = T(t)` under the
condition — which is the useful special case, not the general one.

**Bounded-exhaustive check.** 4306 graph/change/target cases, `0` oracle mismatches, `0`
reflexive-premise violations. The Phase 15 procedure skipped the target in `1432` cases and
accepted a corrupt target digest in every one of them; the reflexive procedure caught
`2874` corrupt-target cases. **Machine check:** with digests as uninterpreted functions on
a three-node chain, recomputing `A(C) ∩ T(t)` with the target included is `unsat` (no
counterexample) and without the target is `sat` (a model exists). Both are in
`campaign_A.json → smt.closure_soundness`.

**Cost accounting.** Traversal (`|A(C)|` edges), intersection construction, and index
maintenance are charged separately; the result is not a claim that the intersection is
cheap, only that it is *complete*.

### Correction D — the top-k economics conflated five different metrics

**What was wrong.** `ceil(log2 n)`, `n.bit_length()`, actual comparison counts and the
implementation's list movement were used interchangeably, and the maintained index was
described as logarithmic even though its implementation moves linear memory.

**Corrected position (measured).** Keep five models apart:

| metric | certificate policy | maintained index |
| --- | --- | --- |
| comparisons | 1 | 11 |
| state examinations | 0 | 12 |
| memory moves | 12 | 0 |

No metric ranks the two policies the same way, so no single number may be reported as "the"
cost. Break-even must be derived per metric; a policy wins on comparisons and loses on
memory movement. The `ceil(log2 n)` model is bookkeeping for an idealised structure, and
`n.bit_length()` is an integer identity that coincides with it — neither is a measurement.

### Correction E — the certificate lattice was scoped too widely

**Corrected statement.** Among **input-closed** dependency sets the backward closure is
minimum (`0` violations in the bounded-exhaustive check; the closure has 8 members where a
semantic certificate has 3). Among *arbitrary* compressed, algebraic or semantic
representations it is **not** minimum: a semantic certificate can be smaller, and one is
exhibited. The theorem is therefore a statement about one family, and says nothing about
"the minimum certificate" in general.

**Predecessor witnesses need more care than the Phase 15 text allowed.** For shortest-path
style local witnesses, a zero-weight cycle breaks "strictly smaller predecessor" arguments,
and disconnected vertices need a separate base case. Over 3468 graphs a lexicographic
witness rule had `0` failures, while `240` arbitrary valid-looking assignments failed —
i.e. validity of each local witness is not sufficient for global correctness unless the
rule is chosen to make it so.

### Correction F — evidence labels

`REPRODUCED_IMPROVEMENT` conflated "it reproduces" with "it is better". A faithfully
reproduced *losing* algorithm was labelled an improvement. The taxonomy is now

```
CORRECT, CORRECT_AND_REPRODUCED, NO_IMPROVEMENT, NEGATIVE_RESULT,
BASELINE_IMPROVEMENT, REPRODUCED_BASELINE_IMPROVEMENT, PROOF_BACKED_RESULT,
NOVELTY_UNRESOLVED
```

Historical labels are **not** rewritten. `evidence.write_default_corrections` appends a
correction entry per affected subject into `research/evolution/corrections/phase15_corrections.jsonl`
(8 entries: Lemma A2, Lemma D1, Lemma D5, N15-1, N15-2, D15-1, D15-2, N15-3) and
`audit_historical_labels` keeps reporting `ok = false` for the committed state until the
retired labels disappear from it. That `false` is the correct output: the record still
contains `VERIFIED`, `EMPIRICAL_IMPROVEMENT` and `REPRODUCED_IMPROVEMENT`, and the
correction log — not a silent rewrite — is what supersedes them.

---

## 2. New results

### R1. Adaptive certificate-guided validation under partial observability

**Model.** Dependencies `X = (x₁…xₙ)`. A previous execution left `(y₀, certificate₀, state₀)`.
At the next execution each dependency may have changed, invisibly to metadata with
probability `ρ`. Observations have costs; a metadata probe is cheap and *sound as a signal
but not as evidence*. A policy chooses one observation at a time and must end in accept,
exact repair, or fallback.

**Accept rule.** `certificate_holds(proven, deps, observations)` accepts only when every
dependency is covered by a **content-sound** observation (digest/hash/validated identity)
or by exact knowledge. A metadata match sets `proven` for nothing.

**Theorem R1 (proved).** Every accept produced under that rule is sound, for any policy —
including a learned one — because the rule is the only path to `accept`. Therefore ML can
order observations and decide when to give up, and cannot turn uncertainty into proof.

**Measured.** On 4-dependency instances with `ρ = 0.35`, the exact dynamic-programming
optimum costs `1.0`; hash-all `1.076`; the metadata-gated sound policy `1.041`;
stat-only — the deliberately unsound control — produces `≈ 0.41` false-accept mass and is
refused. Across the regime sweep (deps ∈ {3,4,5}, change rate ∈ {0.05,0.2,0.5},
execution cost ∈ {40,400,4000}) the gate is up to `1.41×` cheaper than hash-all
(`deps = 5`, change rate `0.5`, execution cost `40`) while remaining `1.58×` above the
optimum, so the gate is a heuristic, not a solution.

**What this is.** A small, exactly solvable model in which a cheap unsound signal is used
safely. It is not a measurement of TraceJIT's filesystem.

### R2. Guard ordering

* **Exchange lemma (proved, machine-checked).** For adjacent guards with costs
  `cᵢ, cⱼ > 0`, detection probabilities `pᵢ, pⱼ` and continuation mass `q ≥ 0`, swapping
  changes the expected cost by exactly `q · (pⱼcᵢ − pᵢcⱼ)`. Ordering `i` first is optimal
  iff `pᵢ/cᵢ ≥ pⱼ/cⱼ`. Z3 returned `unsat` for the negation of both claims over the reals,
  and the finite grid agrees; the identity is `exact`, not sampled.
* **`p/c` is optimal only under independence.** 120 independent instances, `0`
  counterexamples; under correlation a witness exists where the ratio order is beaten by
  an exact DP solution. Smith's rule is the right starting point and the wrong universal.
* **Adaptivity is worthless in the early-rejection model (proved + bounded-exhaustive).**
  Enumerating all 24 strategies with and without observation-dependent choices gives a
  maximum advantage of `8.9 × 10⁻¹⁶` — zero. An "adaptive ordering" claim in this model
  would describe a mechanism that cannot exist. The value of adaptivity appears only in
  R1, where an observation can be informative without terminating.
* **Batching.** When a shared open/read costs less than the sum of individual ones,
  batching strictly helps (`18 → 12` cost units on the instance checked).
* **Two-stage equivalence.** Evaluating a *set* of guards before deciding is equivalent to
  the pairwise rule restricted to the adjacent pair (`7.1 × 10⁻¹⁵` max difference).

### R3. Hierarchical certificates: three regimes, one bound

A group root recomputed from its members carries no more information than the members, so
a hierarchy's advantage is exactly where it avoids touching them:

| regime | saving | measured best ratio to flat |
| --- | --- | --- |
| no trusted snapshot | ≤ `c_open / c_leaf` per group (amortised open cost only) | `0.989` |
| batched | bounded by the sharing factor `β` | `0.985` |
| trusted snapshot | asymptotically unbounded, and rests on an explicit trust assumption | `0.747` |

The Phase 15 text suggested hierarchy could be a general win; it cannot. At change rate
`0.5` even the trusted-snapshot regime gives `1.0` (flat wins), because every group is
invalidated anyway. Greedy merging coincides with the exact optimum on the instances
checked (`m ≤ 6`, exhaustive over set partitions).

### R4. Lower bounds worth stating

* **Repair (machine-checked).** With `kept`, the exact boundary key **and** id, `k`, `n`
  and `Δ`, a witness pair exists **exactly when `n > k + 1`**; for `n = k + 1` the
  information is complete and no witness exists (`unsat`).
* **Communication.** Any change detector that must be resolved exactly against `D`
  alternatives transmits `≥ log2 D` bits; a detector permitted to answer "unknown" does not,
  and the price moves to the false-reject side.
* **Metadata.** No finite sequence of metadata comparisons bounds content change: timestamps,
  sizes and inodes are independent of the bytes under the engine's own threat model. This is
  the assumption that makes R1 non-trivial rather than a re-derivation.

---

## 3. Retained, narrowed, withdrawn

| Phase 15 item | Phase 16 status |
| --- | --- |
| Lemma A2 witness | **withdrawn**, replaced (Correction A); scope narrowed |
| false-accept lower bound | **withdrawn**; replaced by the false-reject identity (B) |
| Lemma D1/D5 cones | **corrected** (reflexive closures); retained in corrected form |
| `guarded` = 4.2× cheaper | **narrowed**: `1.128×` cold / `1.445×` warm against full recomputation, `0.52×` / `0.67×` against lazy reverse verification |
| top-k `log n` economics | **narrowed** to comparisons only; five separate metrics |
| certificate lattice theorem | **narrowed** to input-closed sets; semantic counterexample added |
| predecessor witness rule | **corrected**: lexicographic rule with zero-weight-cycle handling |
| `REPRODUCED_IMPROVEMENT` label | **retired**, replaced by the eight-status taxonomy |
| forward propagation dominated | **retained** (re-measured) |
| `p/c` ordering under independence | **retained**, now also machine-checked |

---

## 4. What is not established

1. Nothing here says anything about filesystems with sub-timestamp-granularity writes; `ρ`
   is a modelled threat parameter, not a measurement.
2. The top-k and dependency results are on synthetic graphs with charged traversals. They
   are not wall-clock measurements of TraceJIT on real workloads.
3. No claim is promoted. `improvements_reproduced = 0`; no independent runner has
   reproduced an improvement, and the supervisor state says so.
4. The partial-observability optimum is computable only for tiny instances; the learned
   policy is compared to it, never identified with it.
5. Lean/Coq are absent here. Everything machine-checked is bounded SMT or bounded
   enumeration, and is labelled that way.

---

## 5. Reproduce

```bash
cd research/evolution
python3 campaigns16.py --campaign A            # corrections, SMT, taxonomy
python3 campaigns16.py --campaign B            # baselines and the headline shrink
python3 campaigns16.py --campaign C            # ordering + partial observability
python3 campaigns16.py --campaign D            # hierarchies
python3 campaigns16.py --campaign all --binary ../../target/release/tracejit
python3 -m unittest tests.test_phase16 -v      # 44 tests, corrected statements only
```

The machine checks need `z3-solver`; without it every SMT row reports
`available: false` and no claim is upgraded.
