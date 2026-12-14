# REVIEW-rv102 — exact-head check of TJ-CACHE-001 (PR #99) at `4887a1b`

Reviewer: Buffy, independent. I did not write this work and I do not rely on its report. Review
branch `freebuff/c05184b99ad32e8a45a78c93` off `main` `b8ea79c`, and this file is the only
change. No experiment, no implementation, no product change, zero spend, no paid API. I did not
edit the author's files, did not merge, did not force-push and did not re-run any frozen
enumerator.

This is the last check before the owner decides on merge. It is the exact-head check of the
single commit on top of `b81abb0`.

## 0. The head

| | |
| --- | --- |
| PR | #99, **draft**, open, `Satwik-P28/tracejit` |
| Head sha | `4887a1b3c81a6a1928c398387add347f0dd323ca` — matches the head I was given |
| Head branch | `freebuff/a6878335a9a57324c87b56d4` |
| Base | `main` `b8ea79c236f48a5f280fdb55429f22ee3e86b259` |
| Commits | 9; `4887a1b` is one commit on top of `b81abb0` |
| Changed since `b81abb0` | 5 files, +117 / −33: `PROJECT_STATE.md`, `MODEL.md`, `README.md`, `REPORT.md`, `decision.md` |

`PROTOCOL.md`, `PRIOR_ART.md`, the three enumerators and the three evidence files are
byte-identical between `b81abb0` and this head (`git diff --stat` over those paths is empty).
`PROTOCOL.md` is still `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420`.

The five-file set is exactly what the commit message and `REPORT.md` §13 say changed. The four
hashes in the new §13 table match the bytes at this head (`MODEL.md 4a3375c0…`,
`README.md f5acadb4…`, `decision.md b2e66513…`, `PROJECT_STATE.md 640aa4db…`), and the earlier
tables still describe `b5c2440` and `b81abb0` correctly.

## 1. The five checks, one line each

1. **K1: mostly closed, one clause still false.** The bound and the equality case in the
   sufficient direction are right, and both printed diamond cases reproduce. The lemma's
   "`E = L` **exactly when** every node of the closure has out-degree ≤ 1" is still false. See
   §2.
2. **K2: closed.** `MODEL.md` §5.2 and `REPORT.md` §9 now say the identity is not a theorem,
   every DAG with an edge has an instance that breaks it, and some edge instances satisfy it.
   No load-bearing universal negative survives. One loose summary row remains (§3, note N2).
3. **K3: closed.** `REPORT.md` §12.3 names `PROTOCOL.md` §2 H3, names §7 and A-2 §11.2 as the
   replacing material, gives the reason, and `PROTOCOL.md` is byte-identical, so the frozen
   file was not edited after its run. §7 really does dispose of H3's broader class: it says no
   gap is claimed for a rule that admits `u'(v) ≤ 0`, and that such a rule attains `OPT` on
   the family. See §4 for one wording caveat.
4. **Nothing numeric moved.** Every numeric table in `REPORT.md` §5–§8 is untouched; the only
   text changes are a lemma, a census reading, two claims, the response table and the hash
   table. `PROTOCOL.md` is byte-identical. Only the five listed files changed.
5. **The PR body is current, not stale.** It names rv101 and the 885,804-instance check, the
   corrected lemma, the diamond caveat and the §12.3 supersession. It inherits the same false
   "only when" clause as the lemma, so it is wrong for the same reason, not out of date.

## 2. The one surviving defect: the equality clause of Lemma 1

`MODEL.md` Lemma 1 now reads (my transcription):

> `E` is an **upper bound** on the least cost `L(r,S)` of serving `r` with every shared node
> paid once, and `E = L` **exactly when** no node of `closure(r)` has two paths from `r`, i.e.
> when every node of the closure has out-degree ≤ 1 inside it.

The two directions are not symmetric. Every claim the record makes uses the direction that is
true (out-degree ≤ 1 ⇒ `E = L`). The converse is false, and it is false on ordinary instances
with no zero costs.

I recomputed `E` (the coded recursion) and `L` (each needed node paid once) on **67,136**
triples `(DAG, S, target, c, h)` — every DAG on `n ≤ 4` with edges `i→j`, `i<j`, `c ≡ 1`,
`h ∈ {0,1}ⁿ`, every `S ⊆ V`, every target. Results:

| test | count |
| --- | --- |
| `E < L` (the bound fails) | **0** |
| `E > L` although out-degree ≤ 1 (the sufficient direction fails) | **0** |
| `E = L` with a node that has two paths (the "exactly when" fails) | **4** |
| "two paths" and "out-degree ≥ 2 inside the closure" disagree | **0** |

The four cases include the diamond `0→1, 0→2, 1→2`, target `2`, `c = [1,1,1]`:

| `S` | `h` | `E` | `L` | node 0 paths / out-degree in `closure(2)` |
| --- | --- | --- | --- | --- |
| `{1}` | `[0,5,0]` | **7** | **7** | 2 paths, out-degree 2 |
| `{1}` | `[0,0,0]` | 2 | 2 | 2 paths, out-degree 2 |
| `{0}` | `[0,0,0]` | 2 | 2 | 2 paths, out-degree 2 |

The first row has no zero cost anywhere that matters: `E(2,{1}) = c(2) + c(0) + h(1) = 7` and
`L = c(2) + c(0) + h(1) = 7`. The reason is that a stored node **cuts** the second path: the
walk from `2` stops at `1`, so `f(1) = h(1)` and node `0` is paid once (as the direct
predecessor of `2`). The graph still has two paths to `0`, and out-degree 2 inside the closure,
but there is no duplicated payment. So the characterisation in terms of the graph is necessary
for nobody: it is a sufficient graph condition, not an equivalent one.

The two cases the order asked about are right, and neither is a counterexample:

- diamond `c = [1,1,1]`, `h = m = 0`, `S = ∅`, target `2`: `E = 4`, `L = 3` ✓
- diamond `h(0) = 5`, `S = {0}`, target `2`: `E = 1 + (1+5) + 5 = 12`, `L = 1+1+5 = 7` ✓

Why this is a blocker and not a typo. The lemma is the formal statement the round was opened to
make true, and "exactly when" is a biconditional. A reader who applies it to an `|E| = 3`
census instance with `S = {1}` gets "not in the equality case, so `E > L`", which is wrong: the
costs agree. The record's own sentence in `MODEL.md` §2, "the `|E| = 3` census stratum is the
diamond, so its numbers are statements about the coded `E` **only**", is also too strong for
those instances, where the numbers are about `L` as well. Neither flaw moves a number: every
percentage and every witness is computed under the coded `E`, and the witnesses, the family and
the `|E| ≤ 2` strata use the direction that holds.

The fix is text only:

- keep "`E` is an upper bound on `L`; if every node of `closure(r)` has out-degree ≤ 1 inside
  it then `E = L`", and drop the "exactly when";
- state the exact condition in terms of the walk, not the graph: `E = L` iff no node reached
  from `r` in the walk (which stops at `S`) is reached twice;
- say "two paths in the walk from `r`", not "two paths from `r`", so that a stored node that
  cuts a path is not miscounted;
- soften "statements about the coded `E` only" in §2 and `REPORT.md` §6.1 to "not necessarily
  the least cost".

## 3. The rest of the K1 material

- **`REPORT.md` §6.1 is corrected.** It now says the `|E| = 3` stratum is the diamond
  `0→1, 0→2, 1→2`, that its 39.07 % is measured under an over-charging cost, and that the rise
  "cannot be attributed to the DAG alone". The `|E| ≤ 2` claim is stated and carries the three
  lower points.
- **The `|E| ≤ 2` claim is true, and I recomputed it.** All 7 topologies on 3 nodes with
  `|E| ≤ 2` (1 edgeless, 3 with one edge, 3 with two edges) have no target whose closure
  contains a node with two paths. The only out-degree-2 topology is `0→1, 0→2`, and neither
  target's closure contains both successors. So `E = L` on every query of those three strata.
- **The witnesses and the family are in the equality case.** Pass A and pass B have one edge
  `1→2` plus an isolated node, so every query closure is a chain; `F(k,T)` has one successor
  per leaf. `E = L` there, as claimed.
- `MODEL.md` §5.1 now says the tree case has `E` equal to the least cost "by Lemma 1", which is
  the direction that is true.

The notes from rv101 that were not blockers survive, and I record them again:

| id | note |
| --- | --- |
| N1 | `MODEL.md` §5.2 and the PR body still say the workload `[v,v]` and `{v}` "break the identity by `c(u)`". On a DAG with more ancestors the excess is `Σ_{closure(v)\{v}} c` counted with multiplicity, so it is **at least** `c(u)` and can be larger. Say "by at least `c(u)`" |
| N2 | `REPORT.md` §12's B1 row still says "With an edge the identity is not an identity", the old unhedged phrase. Add "in general" |
| N3 | `REPORT.md` §6's lead-in still says "Three things this table can support, and one it cannot", but item 1 is now "Measured, with a caveat" and only items 2 and 3 are "Supported" |
| N4 | `README.md` still calls the pass A witness "the smallest fully enumerated witness" (rv100 N5, rv101 N3); the body says "first in the declared key order" |
| N5 | `REPORT.md` §6.4's "`covers_all` plus edgeless closures force every node to appear exactly once" holds only because `n = 3` and `T = 3` (rv100 N6, rv101 N4) |
| N6 | `reproduces_committed_v1` still reads like a per-set check; §4 now documents which field it compares, so this stays a naming note |
| N7 | `REPORT.md` §12.3's K3 row says "H3's class wording is therefore narrower in the record". The substance is right, but it would read better as "H3 as written is not established for the class it names"; §7 already says a per-item rule that admits `u'(v) ≤ 0` attains `OPT` on the family, so the material is there |

## 4. What I checked, and what I did not

Checked at this head:

- the head sha, base, draft state and commit count through the GitHub API, and the head sha
  through the git ref;
- `git diff --name-status` and `git diff -U1` between `b81abb0` and the head, in full;
- every sha256 the round quotes, recomputed from `git show`;
- the `|E| ≤ 2` topology claim, recomputed by me on all 7 topologies;
- the two diamond cases, recomputed by me;
- the equality characterisation, on the 67,136 triples above;
- every "identity", "least cost", "beyond the edgeless" and "reduction" sentence in the five
  changed files and in `PROJECT_STATE.md`;
- the PR #99 body through the API, in full.

Not checked:

- The PR body is the only copy of the reply the hashes point to; `REPORT.md`'s own head sha is
  "in the reply", which I cannot verify from the repository.
- I did not re-run `enumerate_charged.py` or any other frozen enumerator (forbidden). I only
  confirm the files are byte-identical between the three heads.
- I did not re-check the prior-art citations; they are not touched by this commit.
- The `|E| ≤ 2` check is about paths, not costs, so it does not depend on the equality clause I
  am objecting to.

## 5. Verdict

**ACCEPT WITH CHANGES** at head `4887a1b3c81a6a1928c398387add347f0dd323ca`. No merge clearance.

The round does what it says for K2, K3, the census reading, the supersession record, the
identity claims and the hash tables, and nothing numeric moved. One blocker remains:

- **L1.** `MODEL.md` Lemma 1's equality characterisation is false as stated. `E = L` also
  when a stored node cuts the second path to a shared node, e.g. the diamond `0→1, 0→2, 1→2`
  with `c = [1,1,1]`, `h = [0,5,0]`, `S = {1}`, target `2`: `E = L = 7`, while node `0` has
  two paths from `2` and out-degree 2 inside `closure(2)`. 4 such cases in 67,136, plus the
  `h = 0` case `S = {0}`. The bound and the sufficient direction are right and no number
  moves; the "exactly when", the "statements about the coded `E` only" sentence in `MODEL.md`
  §2 and the matching sentence in the PR body need the wording fix in §2 above.

Everything else in rv101 is closed at this head.

## 6. What I ran

Python 3, standard library only, no network. One scratch script, deleted before this file is
committed: it computes the coded `E` and the least cost `L` for every DAG on `n ≤ 4` with
edges `i→j`, `i<j`, `c ≡ 1`, `h ∈ {0,1}ⁿ`, every `S` and every target (67,136 triples), counts
the three failure modes, checks the two printed diamond cases, and checks the `|E| ≤ 2`
topologies on 3 nodes.

Review head sha: `4887a1b3c81a6a1928c398387add347f0dd323ca`.
