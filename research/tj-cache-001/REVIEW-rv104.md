# REVIEW-rv104 — closing exact-head check of TJ-CACHE-001 (PR #99) at `62bf3032`

Reviewer: Buffy, independent. I did not write this work and I do not rely on its report. Review
branch `rv104-review` off `main` `b8ea79c`, and this file is the only change. No experiment, no
implementation, no product change, zero spend, no paid API. I did not edit the author's files,
did not merge, did not force-push and did not re-run any frozen enumerator.

This is the closing check of the single commit on top of `aef4ded`. The author quotes my rv103
counts and did not recompute them, so I recomputed them here before I judged the sentence.

## 0. The head

| | |
| --- | --- |
| PR | #99, **draft**, open, `Satwik-P28/tracejit` |
| Head sha | `62bf30326c2a6c58d9599dc1d20813b09c2b8626` — matches the head I was given |
| Head branch | `freebuff/a6878335a9a57324c87b56d4` |
| Base | `main` `b8ea79c236f48a5f280fdb55429f22ee3e86b259` |
| Commits | 11; the parent of this head is `aef4ded`, so one commit on top, no amend, no force-push |
| Changed since `aef4ded` | `REPORT.md` only, +7 / −3, one hunk, §12.4 |

The commit message is "Correct the rv102 equality count in §12.4", and the diff is that and
nothing else. The frozen set is byte-identical at `4887a1b`, `aef4ded` and this head:

| file | sha256 |
| --- | --- |
| `PROTOCOL.md` | `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420` |
| `enumerate_charged.py` | `1a023bb15a652f4b1929a44df65648fa666b95829e58f2cf2d8cd1dc3495de16` |
| `evidence/results.json` | `73248196a8056c36166715a5a1ad7cd832fe077d5150a59cb94184bd9a9b3aee` |
| `evidence/results-strict.json` | `064765ca791c99bcc5a6d2fc7f5ace89cc96277b1bebfbc200e9cacb39f248d2` |
| `evidence/results-charged.json` | `a5ccddc0c36576e1eba310778eb77f7aa628244f3fd9e617c57b27b822ce2607` |

The §13 rv102 table matches the bytes at this head: `MODEL.md 42db9e45…`, `README.md
949ee4fc…`, `decision.md 874797b5…`, `PROJECT_STATE.md 2e97433c…`. `REPORT.md` declines to
quote itself; its sha256 at this head is
`411ee544878d0987b8c8371f89909cfbaad28893aeff617621e27d9614ac95cb`.

## 1. The four checks, one line each

1. **Closed.** §12.4 no longer says "4 cases". It gives 2,236 for a node of out-degree ≥ 2 in
   the visited closure and 460 for a node the walk visits twice, both with their definition,
   plus the 67,136 total and both zero counts; the scope line now includes `c ≡ 1`. My recount
   agrees with both numbers. See §2.
2. **Holds.** Only `REPORT.md` §12.4 changed since `aef4ded`, in one hunk. Every evidence file,
   `PROTOCOL.md` and `enumerate_charged.py` are byte-identical to `4887a1b`, and the §13 hash
   table matches the bytes (§0).
3. **Holds.** No study number, lemma, threshold or percentage moved; a single hunk inside §12.4
   cannot move them. The 39.07 % statements keep their label of over-charging cost (§4).
4. **Unchanged and non-blocking.** N1–N7 are still present at this head, and the hunk does not
   touch any of them (§5).

## 2. Check 1 — the corrected §12.4

The new sentence reads:

> It computed the coded `E` and the least cost `L` on 67,136 triples — every DAG on `n ≤ 4`,
> `c ≡ 1`, `h ∈ {0,1}`, every `S`, every target — and found no case with `E < L` and no case
> with out-degree ≤ 1 and `E > L`. Its count of equality cases at a two-path node was wrong.
> The fifth review … recomputed it in this scope: with "two paths" defined as a node of
> out-degree ≥ 2 in the visited closure the count is 2,236, and with "two paths" defined as a
> node the walk visits twice it is 460. The 67,136 total and both zero counts are unchanged.

"4 cases" no longer occurs in `REPORT.md`, `MODEL.md`, `README.md` or `decision.md`, and no
other file of the study mentions the count. Both readings are named, so the sentence is no
longer ambiguous about what "two paths" means, which was the defect in my rv102 wording.

**My own recount of the scope.** I implemented the coded recursion, the walk visit counts and
the least cost again, on every DAG with edges `i→j`, `i<j`, `c ≡ 1`, `h ∈ {0,1}ⁿ`, every `S`,
every target:

| count | `2 ≤ n ≤ 4` | `1 ≤ n ≤ 4` |
| --- | --- | --- |
| triples | **67,136** | 67,140 |
| `E = L` | 65,660 | 65,664 |
| `E < L` | **0** | **0** |
| `E = L` at a node of out-degree ≥ 2 in the visited closure | **2,236** | **2,236** |
| `E = L` where the walk visits a node twice | **460** | **460** |
| out-degree ≤ 1 in the closure and `E > L` | **0** | **0** |

So 2,236 and 460 are right, and both zero counts are right. The four `n = 1` triples are
equalities with no two-path node, which is why the two-path counts do not depend on whether
`n = 1` is in scope. The author did not recompute these numbers; they check out anyway.

## 3. Check 2 — the scope of the change and the hashes

- `git diff --name-status aef4ded 62bf3032` → `M research/tj-cache-001/REPORT.md`, nothing else.
- `git diff --numstat` → `7 3 research/tj-cache-001/REPORT.md`; one `@@` hunk.
- The hunk replaces the old four-line paragraph in §12.4 and touches no other section.
- `PROTOCOL.md`, `enumerate_charged.py` and the three evidence files are byte-identical to
  `4887a1b` by `git show <sha>:<path> | sha256sum` (§0), and the §13 table that quotes them and
  the four changed docs matches the bytes at this head.

## 4. Check 3 — nothing moved

One hunk inside §12.4 cannot move a number elsewhere, and the diff shows it does not. The
witness tables, the census table, the `F(k,T)` result, every `LB1` value, the §13 tables and
`MODEL.md` Lemma 1 are untouched: `MODEL.md`, `README.md`, `decision.md` and
`PROJECT_STATE.md` are byte-identical to `aef4ded`.

The 39.07 % statements keep their label. §6.1 still says the figure is "measured under an
over-charging cost on some sets" and names the `S = {1}`, `h = [0,5,0]` set where `E = L = 7`;
§10 item 4 still says `E` over-charges "on some sets" and equals the least cost "on others";
`decision.md`'s KILL row still says "measured under the coded `E`". §12.3's K1 row still says
"measured under an over-charging cost" without "on some sets" — note N8 from rv103, unchanged,
wording only.

## 5. Check 4 — N1–N7

All seven are still present at this head, and none is touched by the hunk. None is a blocker:

| id | still at this head |
| --- | --- |
| N1 | `MODEL.md` §5.2 still says the workload `[v,v]` and `{v}` "break the identity by `c(u)`"; the excess is at least `c(u)` and can be larger |
| N2 | `REPORT.md` §12's B1 row still says "With an edge the identity is not an identity" without "in general" |
| N3 | `REPORT.md` §6's lead-in still says "Three things this table can support, and one it cannot" while item 1 is "Measured, with a caveat at the top point" |
| N4 | `README.md` still calls the pass A witness "the smallest fully enumerated witness" |
| N5 | `REPORT.md` §6.4's "force every node to appear exactly once" still depends on `n = 3`, `T = 3` |
| N6 | `reproduces_committed_v1` still reads like a per-set check; §4 documents which field it compares |
| N7 | `REPORT.md` §12.3's K3 row still says "H3's class wording is therefore narrower in the record" |

N8 and N9 from rv103 are also unchanged and also non-blocking.

## 6. N10 — the scope label says `n ≤ 4`, the total says `2 ≤ n ≤ 4` (non-blocking)

The new paragraph keeps the older phrase "every DAG on `n ≤ 4`" with the total 67,136. That
total is the count for `2 ≤ n ≤ 4`; with `n = 1` the same scope has 67,140 triples, because a
one-node DAG adds four triples (two `S`, two `h`, one target). The equality counts are
unaffected: those four triples have no node with two paths, so 2,236 and 460 hold in both
scopes.

This is a scope label, not a count of the study, and it is the wording my own rv102 and rv103
carried ("every DAG on `n ≤ 4` … 67,136 triples"), so it is not a new author error. One clause,
"for `2 ≤ n ≤ 4`", would remove it. I record it and do not block on it: no number, lemma or
percentage depends on it, and the count that the paragraph exists to correct is right.

## 7. What I checked, and what I did not

Checked at this head:

- the head sha, draft state, base, commit count and file count through the GitHub API, and the
  head sha, parent and ancestry through git;
- `git diff --name-status`, `--numstat` and the full diff between `aef4ded` and this head;
- every sha256 in §13, recomputed with `git show <sha>:<path> | sha256sum`, at `4887a1b`,
  `aef4ded` and this head;
- the full §6.1, §10 item 4, §12.3, §12.4 and §13 text at this head;
- the equality counts in §12.4, on 67,140 and 67,136 triples of my own, recomputed for this
  check;
- the two zero counts of §12.4, and the 39.07 % label in §6.1, §10 and `decision.md`;
- N1–N7 at this head.

Not checked:

- I did not re-run `enumerate_charged.py` or any other frozen enumerator (forbidden).
- I did not recompute the census or any percentage under a cost that serves each node once; that
  needs a re-run of the frozen enumerator, which this order forbids.
- I did not verify `REPORT.md`'s own hash from inside `REPORT.md`; it cannot quote itself, so I
  record it in §0.

## 8. Verdict

**ACCEPT AS BOUNDED RECORD** at head `62bf30326c2a6c58d9599dc1d20813b09c2b8626`. No remaining
blockers. No merge clearance: the owner decides with the consultant.

L2 is **closed**. §12.4 no longer says "4 cases", both equality counts are given with their
definitions, the scope now includes `c ≡ 1`, and my own recount of the scope gives 2,236 and
460, with 0 cases of `E < L` and 0 of out-degree ≤ 1 with `E > L`. The paragraph's 67,136 total
is right for `2 ≤ n ≤ 4` (N10, §6: the `n ≤ 4` label is one clause loose; no count changes).

Only `REPORT.md` §12.4 moved, in one hunk. Every frozen file is byte-identical to `4887a1b`,
the §13 hash table matches the bytes, no study number, lemma, threshold or percentage moved,
the 39.07 % statements keep their over-charging label, and N1–N7 are unchanged and non-blocking.

Notes, none blocking: N1–N7 as before; N8, §12.3's K1 row keeps the unqualified "over-charging
cost"; N9, the §13 closing sentence names three of the four tables; N10, §12.4's scope label
says `n ≤ 4` where the 67,136 total is `2 ≤ n ≤ 4`.

Review head sha: `62bf30326c2a6c58d9599dc1d20813b09c2b8626`.
