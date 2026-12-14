# REVIEW-rv103 — exact-head check of TJ-CACHE-001 (PR #99) at `aef4ded`

Reviewer: Buffy, independent. I did not write this work and I do not rely on its report. Review
branch `freebuff/c05184b99ad32e8a45a78c93` off `main` `b8ea79c`, and this file is the only
change. No experiment, no implementation, no product change, zero spend, no paid API. I did not
edit the author's files, did not merge, did not force-push and did not re-run any frozen
enumerator.

This is the exact-head check of the single commit on top of `4887a1b`. I wrote rv101 and rv102;
neither is trusted here.

## 0. The head

| | |
| --- | --- |
| PR | #99, **draft**, open, `Satwik-P28/tracejit` |
| Head sha | `aef4dedb7547a1caf665c27c4f70baceb8680d35` — matches the head I was given |
| Head branch | `freebuff/a6878335a9a57324c87b56d4` |
| Base | `main` `b8ea79c236f48a5f280fdb55429f22ee3e86b259` |
| Commits | 10; the parent of `aef4ded` is `4887a1b`, so one commit on top, no amend, no force-push |
| Changed since `4887a1b` | 5 files, +111 / −48: `PROJECT_STATE.md`, `MODEL.md`, `README.md`, `REPORT.md`, `decision.md` |

The five files are exactly the claimed set. `git diff --name-status b81abb0 aef4ded` is the same
five Markdown files: no source, protocol, enumerator or evidence file changed anywhere in this
round. `PROTOCOL.md`, `enumerate_charged.py` and the three evidence files are byte-identical at
`b5c2440`, `b81abb0`, `4887a1b` and this head:

| file | sha256 (same at all four heads) |
| --- | --- |
| `PROTOCOL.md` | `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420` |
| `enumerate_charged.py` | `1a023bb15a652f4b1929a44df65648fa666b95829e58f2cf2d8cd1dc3495de16` |
| `evidence/results.json` | `73248196a8056c36166715a5a1ad7cd832fe077d5150a59cb94184bd9a9b3aee` |
| `evidence/results-strict.json` | `064765ca791c99bcc5a6d2fc7f5ace89cc96277b1bebfbc200e9cacb39f248d2` |
| `evidence/results-charged.json` | `a5ccddc0c36576e1eba310778eb77f7aa628244f3fd9e617c57b27b822ce2607` |

The new §13 table is right at this head: `MODEL.md 42db9e45…`, `README.md 949ee4fc…`,
`decision.md 874797b5…`, `PROJECT_STATE.md 2e97433c…`. `REPORT.md` declines to quote itself;
its sha256 at this head is `b830519544b8ab3fd041b8c1d5067bf7e7652a933859f9c6bb7735cdc8887d83`.

## 1. The four checks, one line each

1. **Present and correct.** All three text changes are in place and say what the author says;
   no sentence in the five files now contradicts the equality cases, and the corrected lemma
   holds on my own 5,350,476-triple check. See §2.
2. **Study numbers untouched; one new sentence misstates my count.** No number, table,
   threshold or claim about the study's evidence moved, and every frozen file is byte-identical
   (§0). But §12.4 says the rv102 sweep found "4 cases" of `E = L` at a two-path node; the
   same scope gives **2,236**. This is blocker **L2** (§3), text only.
3. **Holds.** The `|E| = 3` percentages still carry their label of over-charging cost, the
   diamond cases still reproduce, and Lemma 1 is still an upper bound. One summary row keeps an
   older unqualified phrase (note N8, §4).
4. **Unchanged and non-blocking.** N1–N7 are still present at this head and none is a blocker
   (§5).

## 2. Check 1 — the three text changes

**(a) The false biconditional is gone.** `MODEL.md` Lemma 1 now defines the walk, keeps the
bound, and gives the exact case:

> A node is paid once per **visit** of the walk … Against the least cost `L(r,S)` … the walk is
> therefore an **upper bound**: `E ≥ L`. The walk is exact, `E = L`, iff every node it visits
> more than once has zero cost there, which can only be a stored node with `h(v) = 0`, because
> `c(v) ≥ 1`. … Every node of `closure(r)` having out-degree ≤ 1 inside it gives `n(x) ≤ 1`
> everywhere and so `E = L`, but the converse fails: a stored node can cut the second path.

The words "exactly when" no longer occur in `MODEL.md`, `README.md`, `decision.md` or
`PROJECT_STATE.md`, and in `REPORT.md` they occur only in §1, where the dropped phrase is being
quoted. The out-degree ≤ 1 direction is kept as sufficient, not necessary.

**(b) `MODEL.md` §2 is softened.** It now says the coded `E` is "**not necessarily** the least
cost" on the `|E| = 3` stratum, that it over-charges "when an over-visited node costs more than
zero", that it "agrees with `L` when a stored node cuts the second path or the extra visit is
free", and that the stratum's numbers are "statements about the coded `E`, and a statement about
the least cost only on those sets".

**(c) `REPORT.md` §6.1 is softened the same way.** It says the 39.07 % is "measured under an
over-charging cost on some sets", adds the `S = {1}`, `h = [0,5,0]` counterexample, and says the
percentages are about the least cost "only on the sets where the walk duplicates no payment".
§10 item 4 and `README.md` carry the same reading.

**The counterexamples are not contradicted.** I recomputed the four relevant cases:

| instance (diamond `0→1, 0→2, 1→2`, target 2) | `E` | `L` | visits | fits the new lemma? |
| --- | --- | --- | --- | --- |
| `S = ∅`, `h = 0` | 4 | 3 | node 0 twice | no — still a counterexample to equality |
| `h(0) = 5`, `S = {0}` | 12 | 7 | node 0 twice | no |
| `S = {1}`, `h = [0,5,0]` | **7** | **7** | each once (walk stops at 1) | yes — no over-visit |
| `S = {0}`, `h = 0` | **2** | **2** | node 0 twice, `h(0) = 0` | yes — over-visit is free |

The last two are the cases rv102 raised against the biconditional. Under the new text they are
equality cases that the lemma explains, so nothing in the record contradicts them. The lemma's
own counterexample paragraph prints both, and `decision.md` item 7 prints the `S = {1}` case.

**The exact condition is true, on my own code.** I ran my own implementation of the coded `E`,
of the walk's visit counts, and of `L` on **5,350,476** triples: every DAG on `n ≤ 4` with edges
`i→j`, `i<j`, `c ∈ {1,2}ⁿ`, `h ∈ {0,1,2}ⁿ`, every `S ⊆ V`, every target.

| test | count |
| --- | --- |
| `E < L` (the bound fails) | **0** |
| `E = L` although an over-visited node has positive cost | **0** |
| `E > L` although every over-visited node is free | **0** |
| out-degree ≤ 1 in the closure but `E > L` | **0** |
| `E = L` | 5,219,076 |
| `E = L` with some node visited twice | 24,552 |
| `E = L` with some visited node of out-degree ≥ 2 | 167,544 |

So the two directions of the new "iff" both hold on this set, and so does the sufficient
direction. The printed `h(0) = 5` case lies outside that `h` range; I checked it separately and
get `E = L = 7` as printed.

## 3. Check 2 — nothing moved, and the one new count

**No study number moved.** The `−U0` diff touches the lemma, the two readings of the `|E| = 3`
stratum, §1's summary, §10 item 4, one pointer in §12.3's K1 row, the new §12.4, the §13 hash
table, and the matching sentences in `README.md`, `decision.md`, `PROJECT_STATE.md`. The witness
tables, the census table, the `F(k,T)` result, the `LB1` values and every comparator count are
untouched. "Three fix rounds" becomes "four fix rounds", which is a count of reviews, not of
evidence. The hash tables are right (§0), and the frozen set is byte-identical (§0).

**L2 — the new §12.4 count is wrong.** §12.4 says the rv102 sweep found "4 cases with `E = L`
at a node that has two paths". That count is mine, from rv102, and it is not reproducible. In
the scope §12.4 describes — every DAG on `n ≤ 4`, `c ≡ 1`, `h ∈ {0,1}ⁿ`, every `S`, every
target, which is exactly **67,136** triples — I get:

| count in that scope | value |
| --- | --- |
| `E = L` at a node with two paths (out-degree ≥ 2 in the visited closure) | **2,236** |
| `E = L` where the walk visits some node twice | **460** |
| `E < L` | 0 |
| out-degree ≤ 1 and `E > L` | 0 |

Two independent implementations of mine agree on 2,236. On the wider sweep of §2 the count is
167,544. The 67,136 figure and the two zero counts in §12.4 are right; only "4 cases" is wrong,
and it understates the defect it is describing. The witnesses §12.4 prints are real. The
scope sentence also omits `c ≡ 1`, which my rv102 states.

This is a text fix, and it is my error, not the author's. No study number, lemma or percentage
depends on it. It still has to be fixed, because the record must not quote a false count as the
basis for closing L1.

## 4. Check 3 — percentages, diamond, bound

**The percentages keep their label.** `REPORT.md` §6.1 says 39.07 % is measured under an
over-charging cost "on some sets"; §10 item 4 says `E` over-charges "on some sets" and equals the
least cost "on others"; `PROJECT_STATE.md` says the over-charging "applies to some sets and not
to others" and the 39.07 % "is not uniformly a statement about the least cost"; `decision.md`'s
KILL row says "measured under the coded `E`". The 60.93 % table cell is unchanged and its
reading is carried by §6.1, as before.

**The diamond statement holds.** `E = 4` against `L = 3`; with `h(0) = 5`, `S = {0}`,
`E = 12` against `L = 7`. Both recomputed by me. They appear in `MODEL.md`, `REPORT.md` §6.1,
§12.3 and `decision.md`, unchanged.

**The `|E| ≤ 2` claim is unchanged and true.** I checked all 7 topologies on 3 nodes with
`|E| ≤ 2` again: no target's closure contains a node with two paths, so `E = L` on those three
strata.

**Lemma 1 as an upper bound holds.** 0 cases of `E < L` on the 5,350,476 triples above; the
printed bound and its proof are unchanged in substance.

**N8 — one summary row keeps the older phrase.** §12.3's K1 row still says the 39.07 % "is
measured under an over-charging cost" without "on some sets". It is not false (the cost function
does over-charge), but it reads as uniform, and §6.1 now says otherwise. Wording note only.

**N9 — the rv102 table in §13 is not named.** The closing sentence names the first three tables
(`b5c2440`, `b81abb0`, `4887a1b`); the fourth is labeled "Values at this head" above it. Harmless,
but one clause would close the gap.

## 5. Check 4 — N1–N7

All seven are still present at this head, unchanged by this round, and none is a blocker:

| id | still at this head |
| --- | --- |
| N1 | `MODEL.md` §5.2 still says the workload `[v,v]` and `{v}` "break the identity by `c(u)`"; the excess is at least `c(u)` and can be larger |
| N2 | `REPORT.md` §12's B1 row still says "With an edge the identity is not an identity" without "in general" |
| N3 | `REPORT.md` §6's lead-in still says "Three things this table can support, and one it cannot" while item 1 is "Measured, with a caveat at the top point" |
| N4 | `README.md` still calls the pass A witness "the smallest fully enumerated witness" |
| N5 | `REPORT.md` §6.4's "force every node to appear exactly once" still depends on `n = 3`, `T = 3` |
| N6 | `reproduces_committed_v1` still reads like a per-set check; §4 still documents which field it compares |
| N7 | `REPORT.md` §12.3's K3 row still says "H3's class wording is therefore narrower in the record" |

## 6. What I checked, and what I did not

Checked at this head:

- the head sha, draft state, base and commit count through the GitHub API, and the head sha,
  parent and ancestry through git;
- `git diff --name-status` and the full `-U3` diff between `4887a1b` and this head;
- every sha256 the round quotes, recomputed with `git cat-file blob <sha>:<path> | sha256sum`,
  at all four heads;
- the full text of the five changed files at this head;
- the corrected lemma and its exact case on 5,350,476 triples of my own;
- the 67,136-triple rv102 scope and the equality counts in §3, with two implementations;
- the four printed witnesses and the `|E| ≤ 2` topology claim;
- every sentence in the five files about two paths, out-degree, equality and the least cost;
- N1–N7 at this head;
- the PR #99 body, which carries the corrected lemma and no count.

Not checked:

- I did not re-run `enumerate_charged.py` or any other frozen enumerator (forbidden).
- I did not re-check the prior-art citations; this commit does not touch them.
- I did not verify `REPORT.md`'s own hash from inside `REPORT.md`; it cannot quote itself, so I
  record it in §0.
- The percentage statements are about the coded `E`; I did not recompute the census under a cost
  that serves each node once, which needs a re-run. This order forbids it.

## 7. Verdict

**ACCEPT WITH CHANGES** at head `aef4dedb7547a1caf665c27c4f70baceb8680d35`. No merge clearance.

L1 is **closed**. The false biconditional is gone, the bound and the sufficient direction stay,
the exact case is stated in the walk with the stops at `S`, and it is true on my sweep of
5,350,476 triples, with 0 violations of either direction. Both readings of the `|E| = 3` stratum
are softened and agree with the counterexamples. No study number, table, threshold or evidence
file moved; every hash checks out.

One blocker remains, and it is text only:

- **L2.** `REPORT.md` §12.4 says the rv102 sweep found "4 cases" of `E = L` at a two-path node.
  In the scope it describes (67,136 triples, `c ≡ 1`, `h ∈ {0,1}`) the count is **2,236**, or
  460 if "two paths" means a repeated visit in the walk. The figure comes from my rv102 and is
  wrong; the record repeats it. Correct the sentence, and add `c ≡ 1` to the scope. Nothing
  else in §12.4 changes: 67,136, `E < L` = 0 and out-degree ≤ 1 with `E > L` = 0 are right.

Notes, none blocking: N1–N7 as before; N8, §12.3's K1 row keeps the unqualified "over-charging
cost"; N9, the §13 closing sentence names three of four tables.

My counts: **5,350,476** triples checked against the corrected lemma, 0 violations; the rv102
scope is **67,136** triples, with **2,236** equality cases at a two-path node, not 4.

Review head sha: `aef4dedb7547a1caf665c27c4f70baceb8680d35`.
