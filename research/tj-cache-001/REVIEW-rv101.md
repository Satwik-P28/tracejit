# REVIEW-rv101 — third-round independent review of TJ-CACHE-001 (PR #99)

Reviewer: Buffy, independent. I did not write this work and I do not rely on its report.
Review branch `freebuff/c05184b99ad32e8a45a78c93` off `main` `b8ea79c`, and this file is the
only change. No experiment, no implementation, no product change, zero spend, no paid API.
I did not edit the author's files, did not merge and did not force-push.

Every number below comes from my own implementation of
`C(S) = Σ_{closure(S)} c(v) + Σ_{v∈S} m(v) + Σ_t E(r_t,S)`, of the printed tree recursion, and
of the census iteration. I did not import `enumerate_charged.py`, `enumerate.py` or
`enumerate_strict.py` for any number here. My scratch scripts lived under `review-scratch/` in
this chat, untracked, and are deleted before this file is committed.

## 0. The head

| | |
| --- | --- |
| PR | #99, **draft**, open, `Satwik-P28/tracejit` |
| Head sha | `b81abb09292f2c8892756eba4e967627365f31f0` — matches the head I was given |
| Head branch | `freebuff/a6878335a9a57324c87b56d4` |
| Base | `main` `b8ea79c236f48a5f280fdb55429f22ee3e86b259` |
| Commits on the branch | 8, from merge base `8d90770` |
| Previous heads | `da1f3ce` (rv99, PR #100), `2065b7a` (rv100, PR #103) |

Commits, `8d90770..b81abb0`: `8a19ead` (freeze), `298215a` (A-1), `fbf66bb` (v1 result),
`da1f3ce` (v1 time correction), `ec1e118` (A-2), `b5c2440` (charged result), `2065b7a` (hashes),
`b81abb0` (this round). Ancestry checked with `git merge-base --is-ancestor`, not timestamps:
`2065b7a` is an ancestor of the head.

`git diff --name-status 2065b7a b81abb0` returns **five** files, all Markdown:
`PROJECT_STATE.md`, `research/tj-cache-001/MODEL.md`, `README.md`, `REPORT.md`,
`decision.md`. No source file, no protocol and no evidence file changed (+202 / −74).

The rv100 file is not on this branch, as the order said; I read it from PR #103
(`28725e9`, blob of `REVIEW-rv100.md`).

## 1. D1 — the tree recurrence

**It holds.** I wrote my own brute force and my own copy of the printed recursion, then
compared them instance by instance.

Scope kept to what `MODEL.md` §5.1 claims: `T = 1`, one target `r`, a closure in which every
node has out-degree ≤ 1 (so `closure(r)` is a rooted in-tree). `OPT` is the minimum of `C(S)`
over **all** admissible `S`, computed from the objective, not from the recursion. The
recursion is transcribed exactly, including the `fill(v)` stored branch, the `s(v) ≤ b` guard,
the split `Σ b_p ≤ b` over parents, and the printed leaf case.

| block | instances | mismatches |
| --- | --- | --- |
| `n = 1`, exhaustive (`c`, `h`, `m`, `s`, `B`) | 108 | 0 |
| `n = 2`, exhaustive | 3,888 | 0 |
| `n = 3`, exhaustive: 3 rooted trees, `c ≤ 3`, `h ≤ c`, `m ∈ {0,1}`, `s ∈ {1,2}`, `B ∈ {1,2,3}` | 419,904 | 0 |
| `n = 4`, exhaustive over all 16 labelled rooted trees, reduced data grid | 419,904 | 0 |
| random `n = 4, 5`, `c ≤ 3`, `h ≤ c`, `m ∈ {0,1}`, `s ∈ {1,2,3}`, `B ∈ {1,2,3}` | 42,000 | 0 |
| **total** | **885,804** | **0** |

So the author's 97,200 / 0 claim is true, and it holds on a larger set: my count is 885,804
instances with 0 mismatches. Because the recursion is exact on every tree instance I tried,
`REPORT.md` §9's `O((|V|+|E|)·B²)` row and the successor question in `decision.md` stand.

The review's chain counterexample reproduces exactly: chain `0→1`, `c = [1,1]`, `h = m = 0`,
`s = [1,1]`, `B = 1`, `W = [1]`. All three admissible sets cost 2
(`∅` 2, `{0}` 2, `{1}` 2); the revision-2 recursion returns 1; the corrected recursion
returns 2. The rv99 single-node instance (`c = 1`, `h = 0`, `m = 5`, `s = 1`, `B = 1`) returns
1 against a true `OPT = 1`, so the earlier fix is intact.

## 2. D2 — the charged counterexample and the identity

**The arithmetic holds. The universal claim does not hold.**

The printed one-query instance (`W = [1]`, `c = [2,3]`, `h = [1,2]`, `m = 0`, `s = [1,1]`,
`B = 1`), recomputed by me: `uses = [1,1]`, `u = [-1,-2]`, `C(∅) = 5`, `C({0}) = 6`,
`C({1}) = 7`. The identity `C(S) = C(∅) − Σ_{v∈S} u(v)` holds on **both** singletons
(`5 − (−1) = 6`, `5 − (−2) = 7`). So the instance is not a counterexample, exactly as the
correction says.

The new two-query chain (`W = [1,1]`, `c = [1,2]`, `h = [0,1]`, `m = 0`): `uses = [2,2]`,
`u = [1,0]`, `C(∅) = 6`, `C({0}) = 5`, `C({1}) = 5`. The identity predicts 6 for `{1}`, so it
over-credits by 1 = `c(0)`. Confirmed.

The general claim was checked on 6,000 random DAGs (`n ≤ 5`, at least one edge, random `c`,
`h ≤ c`, `m`, target `v` with a predecessor, `W = [v,v]`, set `{v}`): the excess was at least
`c(u)` for **every** predecessor `u` in all 6,000 instances, and never below 1. So the property
the order asks about — "the excess is at least the predecessor's cost for any DAG with an
edge" — holds.

The stale `LB2` sentence is gone: `MODEL.md` §6 item 4 now says the saving is "**not used**"
and that `LB2` is withdrawn. No file still says submodularity is used.

**What survives.** `MODEL.md` §5.2 still ends its second bullet with "So no additive per-item
identity holds beyond the edgeless case". The correction printed twelve lines below says the
identity **holds** on the one-query instance with an edge. The two sentences contradict each
other, and the first is false as written. `REPORT.md` §9 keeps the same universal negative in
its "static, any edge" row: "no per-item reduction exists". That is what rv100's D2 item 2
asked to replace with "the identity is not valid in general once a closure has an edge". The
arithmetic was fixed; the quantifier was not. This is blocker **K2**.

## 3. D3 — the census composition

**It holds.** I re-ran the census iteration myself (counting only, no cost evaluation), with
the same declared order: `B` outer, then `T`, then `(c, h, m)`, then topology, then `W`, and
`covers_all` to accept an instance.

| stratum | composition I get | admissible set costs |
| --- | --- | --- |
| `\|E\| = 0` | 34,992 at `B=1, T=3`; 15,008 at `B=2, T=3` | 139,968 + 105,056 = **245,024** |
| `\|E\| = 1` | 34,992 at `B=1, T=2`; 15,008 at `B=1, T=3` | 200,000 |
| `\|E\| = 2` | 50,000 at `B=1, T=2` | 200,000 |
| `\|E\| = 3` | 29,160 at `B=1, T=2`; 20,840 at `B=1, T=3` | 200,000 |

`4·34,992 + 7·15,008 = 139,968 + 105,056 = 245,024`, which equals the committed
`census["edges=0"]["edgeless_additivity_checks"] = 245024` exactly, with 0 violations. The count
is also derivable: edgeless `n = 3` has `729` `(c,h)` pairs (`9³`, since `Σ_{c=1..3}(c+1) = 9`
per node) times `8` `m` vectors times `6` onto workloads of length 3 = `34,992`. `T = 2`
cannot cover three edgeless nodes, so the `B = 1` block ends at 34,992 and the cap of 50,000 is
completed from `B = 2`. The other three strata are entirely at `B = 1`, and `B = 3` is never
sampled: 184,992 of 200,000 instances are at `B = 1`, as the head now says.

## 4. The narrowed wording

**Not complete.** The narrowing is right in `REPORT.md` (abstract, §3, §7 heading and closing
paragraph, §10.6), `README.md`, `decision.md` and `PROJECT_STATE.md`: every one of those says
the gap is claimed against rules that admit a node only when `u'(v) > 0`.

But `PROTOCOL.md` §2 still registers
**"H3 (unbounded gap for the per-item class)** … ratio `best per-item rule / OPT` growing
without bound". On `F(k,T)` every `u'(v) = −1`, so a per-item rule that admits a non-positive
node attains `OPT` — the ratio for the best such rule is 1, not unbounded. H3 as printed is
false for the class it names, A-2 does not amend it, and no artifact says its quantifier is
superseded. The author already uses the right convention elsewhere: `REPORT.md` says
"`PROTOCOL.md` §10's 'seven' is corrected by A-2". H3 needs the same one-sentence treatment.
This is blocker **K3**.

## 5. The two notes

**Both charged witnesses at `T = 3`.** Confirmed. `REPORT.md` §5.3, §12.2 note 1 and
`PROJECT_STATE.md` say `T = 3` and `W = [2,2,0]`; `T = 2` survives only where it is being
named as the old slip, or where it is a different statement (`k = 1, T = 2` in §7).

**`reproduces_committed_v1: false` for the strict witness.** The explanation is accurate. The
instance is `c = [2,1,1]`, `h = [1,0,0]`, `m = [1,1,0]`, `B = 1`, `W = [0,1,2]`; I get
`uses = [2,1,1]` and `u' = [-1,-1,0]`. With `u'` no node is admissible to `density` or
`knapsack`, so both return `∅` and `C₁(∅) = 6`. The committed `results-strict.json` records
`density: 5` and `knapsack: 5` (sets `[0]`), because it uses v1's `u = [1,0,1]`. The per-set
`C₁` costs do match: committed `{[1]: 4, [0]: 5, [2]: 5, []: 6}`, and the charged file's
`cost_v1_by_set` is the same. So the flag measures comparator costs, not per-set costs, and
§4 now says that.

**My decision: the explanation is adequate and no reconciliation is needed.** The committed
file is frozen v1 evidence under `C₁` with v1's `u`; the restatement in the charged file uses
`u'`. They measure different objectives, and the report names which field the flag reads. The
only defect left is the flag's name, which reads like a per-set check; it is documented, so I
record it as a note, not a blocker.

## 6. Unchanged between `2065b7a` and this head

**Confirmed.** No code, protocol or evidence file changed (the five-file diff above, and
`PROTOCOL.md`, `PRIOR_ART.md`, the three enumerators and the three evidence files are
byte-identical at both commits).

The `k+1` family, its proof, both charged witnesses, the census percentages and the `LB1`
values are unchanged in the text: the `-U0` diff touches only the introduction, §3, §4, one
sentence in §5.3, the §6 introduction and item 5, the §7 heading and closing paragraph, the
§8→§9 paragraph, the §12 rows, the new §12.2 and §13. The §5 witness tables, the §6 table and
the §8 bound table are untouched.

I re-derived the values that the tables print: pass A costs `∅ 7, {0} 7, {1} 5, {2} 4`
(`OPT = 4`), pass B `7, 7, 6, 5` (`OPT = 5`), `LB1 = 0, 1, 1`, `F(8,8)` `OPT = 17` against
`no_store = 72`. The census table matches the committed evidence cell for cell
(100.00 / 98.35 / 84.58 / 60.93; `never` 88.51 / 49.16 / 13.09; the rest likewise).

Hashes: `MODEL.md 6a6cda5e…`, `README.md 8d0e2020…`, `decision.md 93fd863e…`,
`PROJECT_STATE.md 31a59ceb…` all match `REPORT.md` §13's head table; `PROTOCOL.md 282008cb…`,
`enumerate_charged.py 1a023bb1…`, `results-charged.json a5ccddc0…` hold, and `REPORT.md` at
`b5c2440` is `5c94ac77…` as §13 says. Head `REPORT.md` is `bda98614…`; the commit message
correctly declines to quote it.

## 7. A new formal defect: `E` charges a shared node more than once

This is not a change at this head; it is in every revision, and neither earlier review found
it. It is a false lemma, so it comes first after the six ordered checks.

`MODEL.md` §2 defines `E(r,S)` by `f(v) = h(v)` if `v ∈ S` else `c(v) + Σ_{p∈pred(v)} f(p)`.
Because `f` is a scalar, a node that reaches `r` by two paths contributes once **per path**.
Lemma 1 says the opposite: that `E(r,S)` is "the least cost … when … each needed node is served
once".

Diamond, `n = 3`, edges `0→1`, `0→2`, `1→2` (`pred(2) = {0,1}`), `c = [1,1,1]`, `h = m = 0`,
`s ≡ 1`, `B = 1`, `W = [2]`:

| set | recursion | least cost, each node once |
| --- | --- | --- |
| `∅` | **4** (`c2 + c0 + (c1 + c0)`) | 3 |
| `{0}` | 3 | 3 |
| `{1}` | 4 | 4 |
| `{2}` | 3 | 3 |

The double count is not only `c`. With `h = [5,0,0]` and `S = {0}`, the recursion gives
`E(2,{0}) = 1 + 5 + (1 + 5) = 12`, but serving `2` once needs `c(2) + c(1) + h(0) = 7`: a single
stored node is charged two hits.

Why this is not cosmetic. `topologies(3,3)` has exactly one member — all three edges — so the
whole `|E| = 3` census stratum (50,000 of the 200,000 instances, and the stratum that carries
the largest reported error, 39.07 %) is exactly this diamond, and its costs are computed with
the per-path recursion. The fill term in `C` charges `closure(S)` once, so the model is also
internally inconsistent: the fill counts a node once and the queries count it per path. The
report's supported claim "the per-item rule's error rate grows with the number of edges … its
error is a property of the DAG" (`REPORT.md` §6, supported item 1) therefore rests on a cost
model that over-charges recomputation in precisely the stratum it uses as its upper end.

No committed number moves relative to the definition as coded, and `OPT` stays exact for that
definition. What is false is the lemma, and the reading in `REPORT.md` §1 and `MODEL.md` §2
("one fill pass … each query then serves from `S` alone"). The fix that needs no re-run is to state `E` for what it is
(a per-path recomputation cost), restrict Lemma 1 to tree closures, and mark the `|E| = 3`
stratum as measured under an over-charging query cost. A model change would need a re-run,
which this order forbids. This is blocker **K1**.

## 8. Findings at this head

| id | severity | finding |
| --- | --- | --- |
| K1 | BLOCKER | `MODEL.md` Lemma 1 is false on any closure where a node has two paths to the target, and the recursion charges a shared node once per path (diamond `0→1, 0→2, 1→2`: `E = 4` against a least cost of 3; with `h(0) = 5` and `S = {0}`, `E = 12` against 7). The `|E| = 3` census stratum is this diamond for all 50,000 instances, so the headline trend's upper end is measured under an over-charging query cost. No number moves under the coded definition; the lemma and the reading move |
| K2 | BLOCKER | rv100 D2 is closed in arithmetic but not in wording: `MODEL.md` §5.2 still says "no additive per-item identity holds beyond the edgeless case", which its own correction refutes twelve lines later, and `REPORT.md` §9 still says "no per-item reduction exists". Both are universal negatives that the record does not establish |
| K3 | BLOCKER | The narrowed wording is not everywhere: `PROTOCOL.md` §2's frozen H3 still claims "unbounded gap for the per-item class" and "`best per-item rule / OPT` growing without bound", which is false for the class it names (a per-item rule that admits a non-positive `u'` attains `OPT` on `F(k,T)`). A-2 does not amend it and no artifact supersedes it |
| N1 | NOTE | "the workload `[v,v]` and the set `{v}` break the identity by `c(u)`" is exact only when `closure(v)` is a chain. In general the excess is `Σ_{closure(v)\{v}} c` counted with path multiplicity, so it is **at least** `c(u)` and can be larger. My 6,000-DAG check found no exception to "at least"; the wording should say so |
| N2 | NOTE | `reproduces_committed_v1` reads like a per-set check. The report now says it compares comparator costs, and the explanation is accurate; the name is still misleading. No reconciliation is possible or needed for a frozen v1 file |
| N3 | NOTE | `README.md` still calls the pass A witness "the smallest fully enumerated witness" (rv100 N5). The body says "first in the declared key order"; one phrase should win |
| N4 | NOTE | `REPORT.md` §6.4's "`covers_all` plus edgeless closures force every node to appear exactly once" holds only because `n = 3` and `T = 3`; rv100 N6 asked for that dependence, and it is still not stated |
| N5 | NOTE | The paragraph after the §8 bound table prints `OPT/LB2` nowhere, so rv99's N9 is discharged; `LB2`'s withdrawal is coherent across `MODEL.md`, `REPORT.md`, `README.md` and `decision.md` |

## 9. What I verified as correct

- D1: the corrected recursion is exact on 885,804 single-query tree instances, 0 mismatches,
  and it reproduces the chain where every admissible set costs 2.
- D2 arithmetic: `C({1}) = 7`, `u = [-1,-2]`, identity holds on the one-query instance; the
  two-query chain over-credits by `c(0) = 1`; excess ≥ `c(u)` on 6,000 random DAGs.
- D3: 34,992 / 15,008 and `245,024`, matching the committed set-cost total; the other strata
  are all at `B = 1`; 184,992 of 200,000 at `B = 1`.
- The `T = 3` note and the `reproduces_committed_v1` explanation.
- No code, protocol or evidence file changed; the family, both witnesses, the census
  percentages and `LB1` are unchanged; every hash in `REPORT.md` §13 is right.

## 10. What I did not check

- The PR body. It is not in the repository and I did not fetch the API copy.
- Whether the v1 evidence files are what `enumerate.py` produces byte for byte. I did not
  re-run the frozen enumerators; I only confirmed that the files are byte-identical between
  `2065b7a` and the head, and that the committed comparator costs are what `REPORT.md` §4 says.
- The build-cache eviction policies in `PRIOR_ART.md` §1 at their current versions, and the
  prior-art references beyond the four corrections the earlier reviews checked. None is
  load-bearing for the claims above.
- How the `|E| = 3` percentages would move under a query cost that serves each node once. That
  needs a re-run, which this order forbids.

## 11. Verdict

**ACCEPT WITH CHANGES** at head `b81abb09292f2c8892756eba4e967627365f31f0`. No merge clearance.

The three blockers from rv100 are answered as asked on their own terms: D1 is fixed and now
verified on a larger set than the author's (885,804 instances, 0 mismatches), D2's arithmetic
is right and its counterexample now works, D3's composition is right and ties to the committed
total. The two notes are recorded correctly, and nothing else in the record moved.

Three blockers remain, all of them text- or derivation-level, none of them removing the
existence result:

- **K1**: Lemma 1 is false whenever a node reaches the target by two paths, and the `|E| = 3`
  census stratum is exactly that shape. State the cost for what it is and caveat that stratum.
- **K2**: the universal negative about the identity survives in `MODEL.md` §5.2 and
  `REPORT.md` §9, and the record's own text refutes it.
- **K3**: `PROTOCOL.md` §2's H3 still claims the gap against "the per-item class" and names
  "the best per-item rule"; one superseding sentence is missing.

## 12. What I ran

Python 3, standard library only, no network, no paid API. Two scratch scripts, both deleted:

- a brute force for D1 (objective by exhaustive enumeration, the printed recursion, 885,804
  instances, 0 mismatches);
- a recomputation for D2 and D3 (both witnesses, the printed and the new chain, 6,000 random
  DAGs, the strict-witness comparator restatement, the `LB1` values, and the census iteration
  with counting only).

Review head sha: `b81abb09292f2c8892756eba4e967627365f31f0`. My counts: **885,804 brute-force
instances, 0 mismatches**.
