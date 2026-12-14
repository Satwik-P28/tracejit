# REVIEW-rv99 — independent review of TJ-CACHE-001 (PR #99)

Reviewer: Buffy, independent. I did not write this work and I do not rely on its report.
Review branch `review/rv99-tj-cache-001` off `8d90770`. No experiment, no implementation,
no product change, zero spend. I re-derived the arithmetic of every claim below from
`MODEL.md` and `PROTOCOL.md` with my own implementation of the cost recursion, in a
throwaway file outside the repo, deleted at the end. I did not import `enumerate.py` or
`enumerate_strict.py` for any number in this review.

## 0. The head, read back through the API

| | |
| --- | --- |
| PR | #99, draft, open, `Satwik-P28/tracejit` |
| Head sha | `da1f3ce4ab9a9aa5c9b7444e65c0635c1f896e16` (matches the head I was given) |
| Head branch | `freebuff/a6878335a9a57324c87b56d4` |
| Commits on the branch | **4** |
| Merge base with `main` | `8d90770` (PR base field says `b8ea79c`, the current `main` tip; the branch is based on `8d90770`) |
| Files changed | **11** (+4063 / −0) |

Commits, `8d90770..da1f3ce`:

| sha | subject |
| --- | --- |
| `8a19eadf4b98d42234f3951ebd8a3aff7807df71` | Freeze the TJ-CACHE-001 protocol before any enumeration |
| `298215a29eb8d38016652b85684e457e3164d474` | Add the TJ-CACHE-001 A-1 strict separation amendment before running it |
| `fbf66bbbd77bbfcf442764e9455839edbb327fed` | Record the TJ-CACHE-001 result: a set-aware selector beats the screened rules |
| `da1f3ce4ab9a9aa5c9b7444e65c0635c1f896e16` | Correct the recorded run time in the TJ-CACHE-001 report |

Files at the head, with blob sha (git) and sha256 (bytes):

| file | + | blob sha | sha256 |
| --- | --- | --- | --- |
| `PROJECT_STATE.md` | 41 | `68b5cae1cc60bc13608d3c7d88a84e75ebeecc19` | `c54385c534ac403b6263e026e132d6fd973c16c7d5667bba54e765858c67e0d4` |
| `research/tj-cache-001/MODEL.md` | 152 | `f29d061e081525c98c9d77f4c0e549db3f0d5d86` | `f00afb470fcbfef61ff6e376556b71795581d5d356b04c9d34ca848110ed7cbd` |
| `research/tj-cache-001/PRIOR_ART.md` | 203 | `5e0bbfe5043aed4920f4d7435c64c3d96b5bf4e5` | `b9f0dc2442f3b2e61e75c3ef116c7fcb17e50e34c1ab076ff215a2a5d8141803` |
| `research/tj-cache-001/PROTOCOL.md` | 191 | `c43415a79ab5a0cb9c9ccb5e3dec26b2b9725cbe` | `b788fb8f407f92b59a9725399c3178b3f9da797fbe8bc1b7f79c16430980f5e8` |
| `research/tj-cache-001/README.md` | 49 | `b3dfcb487e45e3ce7a81e07a8c1d6d1cde7a4709` | `7b982e597fa94d715717bbfa1855cd2ee09f2e819e562a4b8dd7eb71b5e08179` |
| `research/tj-cache-001/REPORT.md` | 288 | `b2d3d46178de807d9eb88aa8d2123ffded19fd9c` | `d24b4cbc0328dfef1f3637ad3144c277afffe69d7d8ed7b4cd491b6a2d61539a` |
| `research/tj-cache-001/decision.md` | 84 | `133416ce232c866c523409c1dc494a7c11f22d70` | `0ef62bffb75bf765bc2d64529b090d50460c2e863ff538446d9abb6033d026ba` |
| `research/tj-cache-001/enumerate.py` | 565 | `cacd40a2dfa6663ce92e194bb6f954a808f7208d` | `d7b6e578f108c84f37b501090d16d92723ae8f0d4ffae5c9e13a469f96948778` |
| `research/tj-cache-001/enumerate_strict.py` | 147 | `1b6090514b5920c4b35c5e34427a1e1c40045a22` | `b5e05af3b7b2635392dcde9a1478ef059d1e272c4a0db7660d45271e62487dfa` |
| `research/tj-cache-001/evidence/results-strict.json` | 150 | `a132a20a51a257de730ad00315778bf02364c8f6` | `064765ca791c99bcc5a6d2fc7f5ace89cc96277b1bebfbc200e9cacb39f248d2` |
| `research/tj-cache-001/evidence/results.json` | 2193 | `fe0801742b1e2341705e6558bc32b65280cca526` | `73248196a8056c36166715a5a1ad7cd832fe077d5150a59cb94184bd9a9b3aee` |

Protocol at the freeze commit `8a19ead`: sha256
`3b3cf19c1976bf4afbc222bdb4acef098d177c48d753f50c185fd942dbd5e522` — **equals** the
value claimed in the PR body, `REPORT.md`, `README.md` and `PROJECT_STATE.md`. Protocol at
`298215a` and at the head: `b788fb8f…` — **equals** the value `REPORT.md` states for
"A-1". `git log -- PROTOCOL.md` shows only those two commits, so nothing after A-1 touched
the protocol.

Every sha256 that `REPORT.md` quotes (model, prior art, both enumerators, both evidence
files) matches the bytes at the head. No hash claim in this PR is wrong.

## 1. Precedence

Ancestry checked with `git merge-base --is-ancestor`, not with timestamps:

| check | result |
| --- | --- |
| `8a19ead` is an ancestor of the head | **yes** |
| `8a19ead` is an ancestor of `298215a` and of `fbf66bb` (the commit that carries the evidence) | **yes** |
| `298215a` is an ancestor of the head and of `fbf66bb` | **yes** |
| `8d90770` is an ancestor of the head | **yes** |

A "run" is not a commit, so topology is all that can be checked: the protocol and the
amended protocol are both committed before the commit that first contains
`evidence/results*.json`. That holds. The one weakness is that the run is **not** recorded
with any environment or log, so "before the run" means "before the commit that adds the
output", which is one commit of inference. I accept the precedence claim as made.

## 2. The formal statement

`C(S) = Σ_t E(r_t,S) + Σ_{v∈S} m(v) (+Σ_{v∈S} e(v) in the dynamic variant)`, with
`E(r,S)=f(r)` and `f(v)=h(v)` if `v∈S` else `c(v)+Σ_{p∈pred(v)}f(p)`; admissible iff
`Σ_{v∈S} s(v) ≤ B`. The constraints are budget, exactness and causality.

- The objective, the recursion and the admissibility condition **match the words** of the
  PR body, `REPORT.md` §1 and `PROTOCOL.md` §3, and the code implements exactly this
  recursion (`query_cost`). The recursion is well defined and total on a DAG.
- The **`e` term** of `REPORT.md` §1 is the dynamic-variant term, and the static
  enumeration uses `e ≡ 0` as `PROTOCOL.md` §5 says. Consistent.
- **N1 (NOTE).** `MODEL.md` §2 says "under static residency every admissible `S` pays
  `Σ_{v∈S} e(v)` as a constant offset, so `e` does not change the argmin". That is false:
  `Σ_{v∈S} e(v)` depends on `S`. A large `e(v)` changes which set is optimal. Harmless
  here only because `e ≡ 0`.
- **N2 (NOTE).** Lemma 1 says `E(r,S)` is the cost when "each other node of `closure(r)` is
  computed exactly once". False when a materialised node has ancestors inside the closure:
  in the strict witness (`S={1}`, query `0`), node `1` is in `closure(0)` and is not
  computed. The recursion is right; the description is not.
- **N3 (NOTE).** `MODEL.md` §6 lists `c(v)` as "given … from whole-command wall time", but
  §1 and §7 define the model on a fine-grained `c` that excludes predecessor cost. Both
  cannot hold. §7 says which is intended; §6 should say that a measured `c` would have to
  be decomposed before it fits the model.
- **B5 (BLOCKER).** One assumption carries the strict witness and is **not** in §6–§7: a
  materialised node's **own compute cost is never charged**. `f(v)=h(v)` for `v∈S`, and
  `m(v)` is "the one-off cost of **writing** `v` into the store", so the model takes the
  store as pre-populated (or filling it as free). If each node of `S` is charged its
  compute once — the ordinary reading for a cache that starts empty — the strict witness
  becomes `{1} → 7`, `{0} → 7`, `{2} → 6`, `∅ → 6`, so `OPT = 6 = never` and the instance
  no longer separates. The `k+1` family of §7 survives the same change
  (`T+k+1 < T(k+1)` for `k ≥ 2`, `T ≥ 2`). So the 25 % witness, not the unbounded family,
  rests on the unlisted reading. It must be stated in §6 as a named assumption, or the
  model must charge the fill.
- **N4 (NOTE).** A second assumption that carries weight outside §6–§7 is
  **submodularity of `g`** (see §9 below). `REPORT.md` §8 and §10.1 do mark it unproved;
  §6 does not list it.

## 3. The strict counterexample: recomputed by hand

`n=3`, edges `[[],[0],[]]`, `c=[2,1,1]`, `h=[1,0,0]`, `m=[1,1,0]`, `s=[1,1,1]`, `B=1`,
`W=[0,1,2]`. Admissible sets: `∅, {0}, {1}, {2}` (four, complete).

| `S` | `E(0,S)` | `E(1,S)` | `E(2,S)` | `Σ E` | `Σ m` | `C(S)` |
| --- | --- | --- | --- | --- | --- | --- |
| `∅` | `c0=2` | `c1+c0=3` | `c2=1` | 6 | 0 | **6** |
| `{0}` | `h0=1` | `c1+h0=2` | 1 | 4 | 1 | **5** |
| `{1}` | `c0=2` | `h1=0` | 1 | 3 | 1 | **4** |
| `{2}` | 2 | 3 | `h2=0` | 5 | 0 | **5** |

`OPT = 4` at `{1}`, unique. `uses = [2,1,1]`, so `u = [1,0,1]` (recomputed:
`(2−1)·2−1=1`, `(1−0)·1−1=0`, `(1−0)·1−0=1`).

Comparators from `PROTOCOL.md` §4: `never = ∅ → 6`; `all` fills ids `0,1,2` at `B=1` →
`{0} → 5`; `roots` fills targets `0,1,2` → `{0} → 5`; `density` sorts `u>0` by `u/s` →
`{0} → 5`; `knapsack` maximises `Σu` (`u0=u2=1`, tie to the lower id and fewer items) →
`{0} → 5`, `Σu = 1 > 0 = Σu({1})`; reference string `[0,0,1,2]` at capacity 1 leaves
`lru` with `{2} → 5` and `belady` with `{2} → 5`.

**The claim holds exactly as stated.** `OPT = 4`, every one of the seven comparators pays
5 or more, gap `5/4 = 1.25`, and P4 holds strictly, so no tie-break inside the per-item
class can recover the optimum. The evidence file agrees with every one of these numbers
(`all_admissible_sets`, `comparator_cost`).

## 4. The unbounded family

`F(k,T)`: leaves `l_1..l_k`, root `r` with `pred(r)={l_1..l_k}`, `c=h=1`, `s=1`, `m=0`,
`B=1`, `W = r` repeated `T` times.

- `S={r}`: every query pays `h(r)=1`, so `C = T`. This is optimal: any other admissible
  set is empty or one leaf, and then `f(r) = c(r) + Σ_{p} f(p) = 1 + k` per query.
- `k=2` (`n=3`): admissible sets `∅,{0},{1},{2}` — 4 of 8 subsets.
  `∅ → 1+1+1 = 3` per query, `{leaf} → 1+1+1 = 3`, `{r} → 1`. So `OPT = T`,
  no-store `= 3T = T(k+1)`, ratio `k+1 = 3`. The enum covers every admissible subset
  (`subsets(n)` is all `2^n` masks, then the budget filter), so the k=2 row is complete.
- `k=3` (`n=4`): 5 admissible of 16. `∅ → 1+3 = 4` per query, `{leaf} → 1+1+1+1 = 4`,
  `{r} → 1`. `OPT = T`, no-store `= 4T = T(k+1)`, ratio `4`.
- All 64 rows of `evidence/results.json.family` give `opt = T` and
  `no_store = T(k+1)`; I checked every row, and `best_comparator_cost = T` on every row, so
  `roots`, `lru` and `belady` are optimal there, exactly as `REPORT.md` §7 says. The
  mis-derived `closed_form_opt = k+T` in the frozen evidence is disclosed in `REPORT.md`
  §7 and does not enter any ratio.
- Because every `u(v) = (c−h)·uses − m = 0`, the per-item class admits nothing and pays
  `T(k+1)`. The gap `k+1` is against the per-item class only, and the report says so
  wherever the number appears. **Claim holds.**

## 5. Coverage and minimality

- **Exact `OPT`:** every instance in the search and the census has `OPT` from all `2^n`
  admissible sets (`8` at `n=3`, `16` at `n=4`). Not a sample, not a bound. Correct.
- **What minimality is relative to:** `PROTOCOL.md` §5 and `REPORT.md` §5 both say
  "relative to this key order and to this space". The report says the same thing as the
  protocol. That part is honest.
- **B4 (BLOCKER).** The **enumerated order is not the declared key order.** `PROTOCOL.md`
  §5 declares `(n, |E|, B, T, c, h, m, topology, W)`; `enumerate.py::search` iterates
  `|E| → topology → B → T → c,h,m → W`, i.e. topology before `B`. `instance_key()` is
  defined and never used. The two orders differ, and they disagree on which instance is
  first: under the declared order, the found instance (which has `T=3`) is preceded by all
  `T=2` instances of **all three** one-edge topologies, and the run examined only the first
  topology before the find. So "the smallest separating instance for the frozen key order"
  — index 12,529 for the primary run, 39,097 for A-1 — is **not established**. The
  witnesses themselves are correct; their minimality is a claim about the code's order.
  Fix: either declare the order the code implements, or re-run with `instance_key` as the
  sort key, or delete the minimality sentence. The counts 12,529 and 39,097 are counts of
  covered instances in the code's order and are unaffected.
- **N8 (NOTE).** `REPORT.md` §5 lists the instance space as `n ∈ {3,4}`. No `n = 4`
  instance was examined (stage 4 runs only if stage 3 finds nothing, and the evidence has
  no `stage4` key). Say so where the space is listed, not only in the protocol.

## 6. The census

`161,368 / 200,000 = 0.80684` — the arithmetic of the stated fraction is right, and the
counting rule is right: per instance, `cost(S_k) == OPT` with `OPT` from the exact
enumeration. `exhausted: false` is disclosed. The rule is reproducible.

- **B3 (BLOCKER).** The sample is **not** the space the report describes. Replicating the
  iteration of `census()` with counting only, the first 200,000 covered instances are:
  **104,976 edgeless** (52.49 %) plus **95,024 from the single edge set `{0→1}`**
  (47.51 %), and the last block is cut mid-way (`B=2, T=3`: 1,712 of 69,984 available).
  No instance with `|E| ≥ 2` is in the census at all, although `REPORT.md` §5 declares
  `|E| ≤ 3` and §10.4 says "instances of at most 3 nodes".
- Worse, on edgeless instances the model is exactly additive:
  `C(S) = C(∅) − Σ_{v∈S} u(v)` for every admissible `S` (checked on all 104,976 edgeless
  instances, 0 exceptions). The exact per-item selector therefore **cannot fail** there.
  So the 80.68 % decomposes into 104,976/104,976 = 100 % on the edgeless half and
  **56,392/95,024 = 59.34 %** on the one-edge half. The headline number is dominated by
  the case where the per-item rule is optimal by construction.
- **N5 (NOTE).** `density` and `knapsack` report the identical count (161,368). With
  `s ≡ 1` both rules select the top-`B` items by `u` with the lower-id tie-break, so the
  census screens **six** distinct rules, not seven. `PROTOCOL.md` §10's "the comparators
  are seven" overstates the screen by one, and "the strongest per-item offline selector"
  and "value-density admission" are the same measurement here.
- **N10 (NOTE).** For the same reason the submodularity evidence is weaker than the count
  suggests: on edgeless instances `g(S) = Σ_{v∈S} u(v)` is modular, so those checks are
  equalities by construction. The non-trivial evidence for the 815,088 checks is the
  one-edge block only.
- **N11 (NOTE).** `decision.md` "Resources" says "≈ 17.9 M subset evaluations". That figure
  matches `2,000,000 × 8.95`, i.e. it counts evaluations that never happened: after the
  find, `search()` only increments `examined`. The evaluations actually taken are about
  100 k (primary) + 313 k (A-1) + 1.6 M (census) ≈ 2 M.

## 7. References and the four corrections

Checked against primary or publisher records:

1. **"Bounded treewidth does not bound the pebbling number" — right conclusion, one false
   clause. B7 (BLOCKER).** `REPORT.md` §2 and `PRIOR_ART.md` §5.1 justify it with "binary
   tree: `tw = pw = 1`, pebbling `h+2`". `tw = 1` is right and `Peb(T_h) = h + 2` is right
   (Nordström, *New Wine into Old Wineskins*, Thm 4.1, from Lengauer 1979/Meyer 1979), but
   **`pw(T_h) = ⌈h/2⌉`**, not 1 (standard; used as a fact, e.g. Bodlaender–Gilbert–
   Hafsteinsson–Kloks 1995 and later papers). The example is still a refutation, because
   `h+2` is unbounded while the treewidth is 1. Fix: drop "`pw = 1`" or write `pw = ⌈h/2⌉`.
2. **"No Bodlaender–Gilbert pebbling paper" — right.** No such pebbling paper exists. The
   paper people mean is the treewidth/pathwidth approximation. But the substitute citation
   is imprecise: **N6b (NOTE)** the entry cited is the four-author WG'91 abstract (LNCS 570,
   1–12); the citable record is *J. Algorithms* **18**(2):238–255, 1995,
   doi:10.1006/jagm.1995.1009 (Bodlaender, Gilbert, Hafsteinsson, Kloks). Cite that.
3. **"Black-white PSPACE is Hertel–Pitassi, not Gilbert–Lengauer–Tarjan" — right, both
   parts.** Hertel & Pitassi, *SIAM J. Comput.* **39**(6):2622–2682, 2010,
   doi:10.1137/080713513 (FOCS 2007), and the result needs **unbounded fan-in**; bounded
   in-degree is still open. Gilbert, Lengauer & Tarjan, *SIAM J. Comput.* **9**(3):513–524,
   1980, doi:10.1137/0209038, is the **black** pebble game on in-degree ≤ 2. The priority
   in `PRIOR_ART.md` §3 is exactly this.
4. **"No Fiat–Rosen 2012 caching-with-recomputation paper" — right.** The real Fiat–Rosen
   record is *Experimental studies of access graph based heuristics: beating the LRU
   standard?*, SODA 1997, 63–72 — an online access-graph heuristic, as `PRIOR_ART.md` §5.4
   says. I found no 2012 Fiat–Rosen caching-with-recomputation paper.

Other references I checked and accept as cited: Chrobak–Woeginger–Makino–Xu, *Algorithmica*
**63**(4):781–794, 2012 (strong NP-completeness of multi-size caching, four variants);
Folwarczný–Sgall, *Algorithmica* **79**(2):319–339, 2017 (sizes `{1,2,3}`); Sviridenko,
*Oper. Res. Lett.* **32**(1):41–43, 2004 (`1−1/e` for monotone submodular under a knapsack
constraint); Demaine–Liu, SPAA 2018.

- **N1b (NOTE).** `MODEL.md` §5.3 credits Chrobak et al. 2012 with "strongly NP-complete
  already for page sizes `{1,2,3}`". That strengthening is **Folwarczný–Sgall 2017**;
  Chrobak et al.'s proof needs pages larger than half the cache. `PRIOR_ART.md` §4 gets
  this right, so the two files disagree.
- **N6 (NOTE).** The 4-approximation and the local-ratio attribution are right, but the
  venue "J. Algorithms 38, 2001" does not match the records I could check — *J. ACM*
  **48**(5), 2001 (STOC 2000), "A unified approach to approximating resource allocation and
  scheduling". Fix the venue or confirm the J. Algorithms version.

## 8. Hardness

| row | inherited / author's | valid? |
| --- | --- | --- |
| tree closure, `O(|E|·B²)` | author's (standard tree knapsack) | **B2: no, as printed** |
| weak NP-hard by knapsack containment | knapsack inherited, instantiation the author's | **B1: no, the identity is false** |
| strong NP-hard with eviction | Chrobak et al. inherited, mapping the author's | valid |
| working-set feasibility PSPACE | GLT 1980 inherited, mapping is the identity | valid |

- **B1 (BLOCKER).** `MODEL.md` §5.2 claims `C(S) = C(∅) − Σ_{v∈S}(uses(v)·u(v) − m(v))`
  for disjoint chains with `h = c − u`. That identity is false for a chain of length ≥ 2,
  because materialising `v` also removes its un-materialised prefix from the cost.
  Counterexample: chain `0→1`, `c=[2,3]`, `h=[1,2]` (`u=[1,1]`), `m=0`, one target `1`,
  `B=1`. `C(∅) = 5`, `C({0}) = 4` — the true saving is 2, the formula gives
  `uses(0)·u(0) − 0 = 1`. Materialising both: `C({0,1}) = 2`, saving 3, formula 2. So
  "`BMD-opt` is 0/1 knapsack with values `uses·u − m`" is not established, and the row in
  `REPORT.md` §9 carries the error. The *conclusion* (NP-hard) survives through
  single-node closures, but that is the edgeless case of §5.3, so the honest statement is
  that the static problem is NP-hard because it contains general caching — not a separate
  weak reduction. As written, the row must be repaired or removed.
- **B2 (BLOCKER).** `MODEL.md` §5.1 states `OPT = min(K(r,B), h(r))` and calls the
  recursion exact on trees. The second term is not attainable on its own: serving `r` from
  the store requires having written it, and the branch also ignores `s(r) ≤ B`. One node,
  `T=1`, `c=1`, `h=0`, `m=5`, `s=1`, `B=1`: the true `C(∅) = 1`, `C({r}) = 5`,
  `OPT = 1`, while the stated formula returns `min(1, 0) = 0`. Exactness fails whenever
  `m(r) > 0`. `REPORT.md` §9's "exact in `O(|E|·B²)`" row and `decision.md`'s successor
  work order both rest on this formula.
- §5.3 (edgeless `D`, `s` = page size, `c` = fault cost, `h=m=e=0`, one query per request,
  `B` = cache size): `C` is then exactly the fault cost with free reconfiguration, so the
  mapping is valid. §5.4: with recomputation forbidden and live values sharing the budget,
  the question is the black pebble game with `B` pebbles; GLT is stated for single-sink,
  in-degree ≤ 2. Valid, and correctly labelled as inherited.

## 9. Bounds

- `UB1 = C(∅)` and `UB2` are feasible-set values. Correct.
- `LB1 = max_t min_S [E(r_t,S) + Σ_{v∈S} m(v)]` is valid: for the optimal `S*`,
  `OPT = Σ_t E + Σ m ≥ E(r_t,S*) + Σ m ≥ min_S[…]`. Verified by hand on the strict
  witness (2, 1, 0 → `LB1 = 2`) and the primary witness (`LB1 = 0`). Weak, as claimed.
- `LB2 = C(∅) − FK(Δ)` with `Δ_v = C(∅) − C({v})` rests on submodularity of `g`.
  Recomputed: strict `Δ = [1,2,1] → FK = 2 → LB2 = 4 = OPT`; primary `Δ = [2,3,1] →
  FK = 3 → LB2 = 2 = OPT`. The numbers are right.
- **Submodularity is not asserted as proved anywhere.** `REPORT.md` §8 marks the row
  "if `g` is submodular (checked, not proved)"; §10.1 says "0 violations in 815,088 checks;
  no proof"; `PROJECT_STATE.md` and `README.md` say the same. The check itself is the right
  diminishing-return test on admissible `S ⊂ T` with both extensions admissible. This
  requirement is **met**; the only gap is that the table prints `OPT/LB2 = 1.00` without the
  caveat next to the number (**N9, NOTE**), and that `MODEL.md` §6 does not list
  submodularity among the modelled assumptions (**N4, NOTE** — see §2 above).

## 10. Honesty

- **F1 (FIXED-BEFORE-HEAD).** The first frozen witness fails the author's own H1 gate, and
  this is disclosed before the head: `REPORT.md` §3 records the `u` tie, "satisfies H2 but
  not H1", and the possibility that another tie-break removes it; `PROTOCOL.md` §11 A-1 is
  committed at `298215a`, before the strict run; `decision.md` carries the row
  "Primary witness exhibits H1 — **no** (tie in `u`; disclosed before A-1)". Correct
  disclosure of an unfavourable result.
- **F2 (FIXED-BEFORE-HEAD, disclosure only).** The primary enumerator's missing early exit
  is disclosed in `REPORT.md` §3 and was not "fixed", because the file is frozen. Correct
  handling.
- **B6 (BLOCKER).** The gate row "Runtime measured or claimed | none | none | pass"
  (`decision.md`) is **false at this head**. `REPORT.md` §12 states "finished in 20.9 s and
  2 s here", `README.md` states "about 25 s and 2 s", `decision.md` states "≈ 21 s and
  ≈ 2 s", and the head commit `da1f3ce` changes the report from "about 25 s" to "20.9 s"
  with the message "The measured wall time … was 20.9 s, not 'about 25 s'". The frozen
  `PROTOCOL.md` table says "Runtime: **none measured**. No timing of anything is taken or
  claimed". So the protocol's own statement is contradicted by three of its own artifacts,
  and the changed number has no committed log or command behind it. This is a timing of the
  enumerator, not of product code, and no speedup is claimed — but the order's condition
  "no runtime was measured and none is claimed" is **not** met at this head. Fix: remove the
  wall times, or record them as an environment note and correct the gate row and the
  protocol table.
- **Limits list: incomplete.** `REPORT.md` §10 has five honest items, but it does not
  contain the census composition (B3), the `density ≡ knapsack` collapse (N5), the
  unlisted store assumption (B5) or the order mismatch (B4).
- **No product code changed.** Confirmed: 11 paths, all under `research/tj-cache-001/` plus
  one new `PROJECT_STATE.md` section. No crate, guard, classifier or default is touched.
- **No merge, no release, no spend claim that I can contradict.** The PR is a draft and the
  body says the merge needs this review.

## 11. What I could not check

- The seven build-cache eviction policies in `PRIOR_ART.md` §1 (ccache, sccache, Bazel,
  BuildXL, Firebuild, Nix, Buck2/DICE). Not re-read at the head's versions; I take the
  screen as reported and it is not load-bearing for any mathematical claim.
- Naumann 2008/2009, Aupy et al. 2016, Grimm et al. 1996, Checkmate (MLSys 2020),
  Moccasin (ICML 2023), Kumar et al. (NeurIPS 2019), Toueg–Babaoglu 1984,
  Robert–Vivien–Zaidouni 2012, Irani 1997, Albers–Arora–Khanna 1999, Berger et al. 2018,
  Chan–Lauria–Nordström–Vinyals 2015, Austrin–Pitassi–Wu, Hopcroft–Paul–Valiant 1977,
  Paul–Tarjan–Celoni 1976, Lengauer–Tarjan 1982, Sethi 1975, Hong–Kung 1981,
  Mattson et al. 1970, Belady 1966, Sleator–Tarjan 1985, Bodlaender 1998. Out of scope for
  this review; none of them carries §5.1, §5.2 or the two witnesses.
- Whether the author's `enumerate.py` produces the committed evidence byte for byte. I did
  not re-run it (no experiment). I recomputed the two witnesses, the family and the
  edgeless identity independently, and they agree with the committed evidence.
- Whether a separating instance exists for `T = 2` or for `n = 4`; that needs a re-run,
  which this order forbids.

## 12. Findings, numbered

| id | severity | finding |
| --- | --- | --- |
| B1 | BLOCKER | `MODEL.md` §5.2's saving identity is false for chains of length ≥ 2; the weak-hardness mapping and the matching `REPORT.md` §9 row do not follow |
| B2 | BLOCKER | `MODEL.md` §5.1's `OPT = min(K(r,B), h(r))` is not exact when `m(r) > 0` (returns 0 against a true `OPT = 1`) and ignores `s(r) ≤ B` |
| B3 | BLOCKER | The 200,000-instance census is 104,976 edgeless + 95,024 from the single edge set `{0→1}`, with the last block truncated; no `|E| ≥ 2` instance is in it, and on edgeless instances the per-item rule is optimal by construction (100 %), so 80.68 % overall means 59.34 % on the one edge set |
| B4 | BLOCKER | `enumerate.py::search` iterates topology before `B`, not the declared key order; the "smallest separating instance for the frozen key order" at indices 12,529 / 39,097 is not established |
| B5 | BLOCKER | A materialised node's own compute is never charged (store assumed pre-populated); this assumption is absent from §6–§7 and the strict witness stops separating if the fill is charged |
| B6 | BLOCKER | "Runtime measured or claimed: none → pass" is false: 20.9 s / 2 s appear in `REPORT.md` §12, ~25 s in `README.md`, ≈21 s in `decision.md`, and the head commit changes that number; the frozen protocol says no timing is claimed |
| B7 | BLOCKER | Correction 1's justification "binary tree: `tw = pw = 1`" is false: `pw(T_h) = ⌈h/2⌉`. The refutation still works with `tw = 1` alone |
| N1 | NOTE | `MODEL.md` §2's "`Σ_S e(v)` is a constant offset" is false; `e` can change the argmin (harmless at `e ≡ 0`) |
| N2 | NOTE | Lemma 1's "each node of `closure(r)` is computed exactly once" is false when a materialised node has ancestors in the closure |
| N3 | NOTE | `MODEL.md` §6 calls `c(v)` "given from whole-command wall time", contradicting §1/§7's fine-grained `c` |
| N4 | NOTE | Submodularity of `g` is a weight-bearing assumption not listed in §6–§7 (it is disclosed in §8/§10.1) |
| N5 | NOTE | `density` and `knapsack` are the same rule at `s ≡ 1` (identical counts); six distinct comparators, not seven |
| N6 | NOTE | Bar-Noy et al.'s 4-approximation is cited to *J. Algorithms* 38; the records I checked give *J. ACM* 48(5), 2001 |
| N1b | NOTE | `MODEL.md` §5.3 credits the page-size `{1,2,3}` strengthening to Chrobak et al. 2012; it is Folwarczný–Sgall 2017 (`PRIOR_ART.md` §4 has it right) |
| N6b | NOTE | The "Bodlaender–Gilbert" substitute citation should be *J. Algorithms* 18(2):238–255, 1995, not only the four-author WG'91 abstract |
| N7 | NOTE | "Smallest separating instance" has no meaning beyond the key index; say "first in the enumerated order" once B4 is settled |
| N8 | NOTE | `REPORT.md` §5 lists `n ∈ {3,4}` as the space; no `n = 4` instance was examined (no `stage4` in the evidence) |
| N9 | NOTE | `LB2`'s `OPT/LB2 = 1.00` is printed without the "unproved submodularity" caveat beside it |
| N10 | NOTE | Most of the 815,088 submodularity checks are on edgeless instances where `g` is modular, so they are equalities by construction |
| N11 | NOTE | `decision.md`'s "≈ 17.9 M subset evaluations" counts instances that were never evaluated; the real figure is ≈ 2 M |
| F1 | FIXED-BEFORE-HEAD | The first frozen witness's H1-gate failure and its `u` tie are disclosed in `REPORT.md` §3, `PROTOCOL.md` §11 A-1 (`298215a`) and `decision.md`, before the head |
| F2 | FIXED-BEFORE-HEAD | The primary enumerator's missing early exit is disclosed, and the frozen file was correctly left alone |

## 13. Verdict

**ACCEPT WITH CHANGES** at head `da1f3ce4ab9a9aa5c9b7444e65c0635c1f896e16`.

What I verified as correct and stands: the protocol precedence by ancestry; every sha256 in
the PR; the strict witness (`OPT = 4` at `{1}`, all seven comparators ≥ 5, strict per-item
inferiority); the unbounded `k+1` family with complete subset coverage at `k = 2, 3`; the
exactness of `OPT` per instance; the counting rule of the census; `LB1`'s validity; `LB2`'s
numbers with submodularity correctly left unproved; the strong-hardness and PSPACE mappings;
three of the four corrections, and the substance of the fourth.

What must change before this can be accepted as a formal record: B1 and B2 (two stated
theorems are false as printed), B5 (the assumption that carries the headline witness must be
named in `MODEL.md` §6), B3 (the census must state what it actually sampled), B4 (the
minimality claim relative to the declared key order), B6 (the runtime claim and the false
gate row) and B7 (the pathwidth clause). All seven are text- or derivation-level; none
removes the existence result, which I reproduced by hand.
