# REVIEW-rv100 — second-round independent review of TJ-CACHE-001 (PR #99)

Reviewer: Buffy, independent. I did not write this work and I do not rely on its report.
Review branch `freebuff/97defa60ff94a6d4d4591f55` off `main` `b8ea79c`. One file added:
this review. The author's files are untouched, nothing was merged, nothing was force-pushed.
Zero spend, no paid API, no external target, no product change.

I re-derived every number below with **my own** implementation of
`C(S) = Σ_{closure(S)} c(v) + Σ_{v∈S} m(v) + Σ_t E(r_t,S)` and of the seven comparators. I
did not import `enumerate_charged.py`, `enumerate.py` or `enumerate_strict.py` for any number
in this review. My scratch scripts lived in a throwaway directory under this chat and are
deleted. As a separate check I ran the author's frozen `enumerate_charged.py` to a scratch
directory: it wrote `results-charged.json` with sha256
`a5ccddc0c36576e1eba310778eb77f7aa628244f3fd9e617c57b27b822ce2607`, **byte for byte** the
committed file, in 16.6 s. So the evidence file is exactly what the frozen script produces.

## 0. The head, read back through the API

| | |
| --- | --- |
| PR | #99, **draft**, open, `Satwik-P28/tracejit` |
| Head sha | `2065b7af56a2eea4f672319700d438b3b44bb29a` — matches the head I was given |
| Head branch | `freebuff/a6878335a9a57324c87b56d4` |
| Base | `main` `b8ea79c236f48a5f280fdb55429f22ee3e86b259` |
| Commits / files | 7 / 13 (+7905 −0) |
| Previous review | PR #100, head `95d9c51`, file blob `2001d159…`, sha256 `dd0f4818…` — `REPORT.md` §1 quotes both correctly |

Commits, `8d90770..2065b7af`: `8a19ead` (freeze), `298215a` (A-1), `fbf66bb` (v1 result),
`da1f3ce` (v1 time correction), `ec1e118` (A-2), `b5c2440` (charged result), `2065b7a` (hashes).
Ancestry checked with `git merge-base --is-ancestor`, not timestamps: every one of those is an
ancestor of the head, and `ec1e118` is an ancestor of `b5c2440`, the commit that first carries
`evidence/results-charged.json`. `git log -- PROTOCOL.md` shows only `8a19ead`, `298215a`,
`ec1e118`, so A-2 froze the protocol before the charged run, as claimed.

## 1. What I verified as correct, with my own numbers

**The two collapses (B5).** Both revision-1 witnesses recompute exactly as `REPORT.md` §4 says:

Strict witness (`c=[2,1,1]`, `h=[1,0,0]`, `m=[1,1,0]`, edge `0→1`, `B=1`, `W=[0,1,2]`):

| `S` | `∅` | `{0}` | `{1}` | `{2}` |
| --- | --- | --- | --- | --- |
| `C₁` | 6 | 5 | **4** | 5 |
| `C` | **6 (OPT)** | 7 | 7 | **6 (OPT)** |

Primary witness (`c=[1,2,1]`, `h=m=0`, edge `0→1`, `B=1`, `W=[0,1,2]`):

| `S` | `∅` | `{0}` | `{1}` | `{2}` |
| --- | --- | --- | --- | --- |
| `C₁` | 5 | 3 | **2** | 4 |
| `C` | 5 | **4 (OPT)** | 5 | 5 |

Neither separates under `C`: the strict witness has `OPT = 6` at `∅` and `{2}` and `never`
attains it; the primary has `OPT = 4` at `{0}`, attained by `all`, `roots`, `density` and
`knapsack`. The withdrawal of the "smallest separating instance" claim for these two is right.

**The two charged witnesses.** I rebuilt the search from `PROTOCOL.md` §5 with my own code and
got the same two instances first, at the same positions in the declared order:

- Pass A, declared-order position **45,396**: `n=3`, edge `1→2`, `c=[1,2,1]`, `h=m=0`, `s≡1`,
  `B=1`, `W=[2,2,0]`, `uses=[1,2,2]`, `u'=[0,2,1]`. Costs: `∅` 7, `{0}` 7, `{1}` 5,
  `{2}` **4** (unique optimum). `Σu'`: `{2}` 1, `{1}` 2. Comparators: `never` 7, `all` 7,
  `roots` 7, `lru` 7, `belady` 7, `density` 5, `knapsack` 5.
- Pass B, position **45,504**: `m=[0,1,1]`, `u'=[0,1,0]`. Costs `∅` 7, `{0}` 7, `{1}` 6,
  `{2}` **5**; comparators 7, 7, 7, 7, 7, 6, 6; `u'(2) = 0` inside the optimum.

Q1–Q4 hold strictly in both, including `Σu'` knapsack 2 > 1 and 1 > 0. `cap_hit` is false and
`examined = 45,396 / 45,504`, so the claims are indeed "first in the declared order".

**The census table (all 24 cells).** I regenerated all four strata, 50,000 covered instances
each, in the declared order, with my own code. Every percentage in `REPORT.md` §6 reproduces:

| stratum | per-item | `never` | `belady` | `lru` | `all` | `roots` |
| --- | --- | --- | --- | --- | --- | --- |
| `|E|=0` | 100.00 | 100.00 | 12.64 | 12.71 | 12.79 | 12.79 |
| `|E|=1` | 98.35 | 88.51 | 22.48 | 22.48 | 21.92 | 23.18 |
| `|E|=2` | 84.58 | 49.16 | 38.35 | 38.35 | 33.39 | 54.15 |
| `|E|=3` | 60.93 | 13.09 | 52.59 | 52.59 | 35.60 | 55.77 |

`density` and `knapsack` have identical counts in every stratum (six distinct rules, not seven).
The edgeless additivity check is **245,024 set costs, 0 violations** — exactly the number
claimed, and the only set of that size consistent with the two budgets that occur there. The
submodularity probe is **0 checks, 0 violations**, so the null result and the `LB2` withdrawal
are correctly reported.

**The family.** I enumerated all 64 rows (`k ≤ 8`, `T ≤ 8`) myself: `OPT = T+k+1` on every row
with `T ≥ 2` (and the `k=1,T=2` row is a tie at 4), `OPT = k+1` at `T = 1`, `no_store = T(k+1)`
on every row, `roots`/`lru`/`belady` equal to `OPT` on every row, the per-item rules equal to
`no_store` on every row, and `u' = −1` for every node. The 8 `closed_form_opt` mismatches are
exactly the `T = 1` rows, as `REPORT.md` §7 says.

**Bounds.** `LB1` recomputes to 0 (pass A), 1 (pass B) and 1 on `F(8,8)`, so `OPT/LB1` is
undefined, 5.00 and 17.0 as printed. `LB1` is valid under `C`, because
`C(S) = fill + Σm + Σ_t E ≥ E(r_t,S) + Σm` for every `t`.

**Hashes (see §7 below).** All ten sha256 values in `REPORT.md` §13 reproduce at `b5c2440`, the
three quoted in the `ec1e118` message reproduce, and no recorded hash is wrong.

**Removals and corrections.** No wall time survives in `REPORT.md`, `README.md` or
`decision.md`; only sentences recording the removal. `pw(T_h) = ⌈h/2⌉` is right in
`PRIOR_ART.md` §5.1, `REPORT.md` §2 and `PROJECT_STATE.md`, and the four prior-art corrections
(venue *J. ACM* 48(5), Folwarczný–Sgall for sizes `{1,2,3}`, Hertel–Pitassi, Bodlaender et al.
1995) are in place.

## 2. The eight questions

### 1. B5 (charged fill) — **closed**

`MODEL.md` revision 2 makes `C` primary and `C₁` a labelled variant; the cost of a materialised
node is defined, through the fill of `closure(S)`, as `c(v)` (fill) `+ m(v)` (write) `+ uses·h(v)`;
`enumerate_charged.py::total` implements exactly that, and `fill_cost` closes over `closure(S)`,
not over `S`. Every empirical outcome is recomputed under it and I reproduced all of them
(collapses, both witnesses, the census, the family). Two *formal* statements were not recomputed
under `C` — the tree DP (§5.1) and the chain example (§5.2). Those are the residuals in
questions 2 and 3 below, not a failure of B5's own requirement.

### 2. B1 (saving identity) — **partly closed**

Closed: the identity `C(S) = C(∅) − Σ_{v∈S} u'(v)` is now stated and proved **for edgeless
instances only**, the proof is correct (I re-derived it: `C(∅) = Σ_v uses(v)c(v)`, moving `v`
in removes `uses·c` and adds `uses·h + c + m`), the 245,024-check claim reproduces with 0
violations, and the `REPORT.md` §9 weak-hardness row now says "static, **edgeless**", with
§10.1 saying the hardness comes through that sub-case. The reduction is sound: with `uses = 2`,
`h = 0` one gets `u' = c − m`, so arbitrary integer values are realisable, and sizes are free.

Still open, three items:

1. **The charged counterexample is arithmetically wrong.** `MODEL.md` §5.2 prints, for chain
   `0→1`, `T=1`, `W=[1]`, `B=1`, `s=[1,1]`, `m=0`, `c=[2,3]`, `h=[1,2]`:
   `C({1}) = 3 + 2 = 5`. Under its own `C`, `C({1}) = fill(closure{1}) + h(1) = (2+3) + 2 = 7`.
   It charges the fill of `{1}` and not of `closure({1})`, which is the revision-1 error that
   B5 was about. The same paragraph quotes `u(0) = 1` and `u(1) = 1`; under its own charged
   definition `u'(0) = −1` and `u'(1) = −2` (`1` and `1` are revision 1's values). So the
   sentence "the formula predicts a saving of 1 for `{0}` where the truth is a loss of 1, and a
   saving of 1 for `{1}` where the truth is 0" is wrong twice. Recomputed correctly, the
   charged identity **holds** on this example for both singletons
   (`C(∅) − C({0}) = −1 = u'(0)`, `C(∅) − C({1}) = −2 = u'(1)`). A genuine failure needs
   `uses ≥ 2`, e.g. the same chain with `c=[1,1]`, `h=m=0`, `T=2`, `W=[1,1]`, where the true
   saving of `{1}` is 2 against `u'(1) = 1`.
2. **"No additive per-item identity exists beyond the edgeless case"** (`MODEL.md` §5.2) is a
   universal negative supported by one (mis-computed) example. As just shown the identity does
   hold on some edge instances. The supportable statement is "the identity is not valid in
   general once a closure has an edge", with a correct counterexample.
3. `REPORT.md` §9's row "static, any edge … **no per-item reduction exists**" repeats the
   universal. Also unproved as written.

### 3. B2 (tree DP) — **partly closed in wording, open in substance**

Closed: the standalone `h(r)` term is gone; the materialised branch now reads
`c(v) + m(v) + h(v)` and is guarded by `s(v) ≤ B`; the review's counterexample returns 1
(my implementation of the stated recursion: `min(1, 6) = 1`, true `OPT = 1`); the `O(|E|·B²)`
row and `MODEL.md` §5.1 are limited to `T = 1`, with §5.1 explaining why `T ≥ 2` needs a
set-valued state.

Open: **the recursion is still not exact under the charged objective.** The materialised branch
charges `c(v) + m(v) + h(v)` but charges nothing for computing `v`'s predecessors, while §2 says
the fill pass computes `closure(S)`. The DP therefore charges `Σ_{v∈S} c(v)` where `C` charges
`Σ_{v∈closure(S)} c(v)`.

Counterexample (`T = 1`, tree closure, inside the stated scope): chain `0→1`,
`c = [1,1]`, `h = [0,0]`, `m = [0,0]`, `s = [1,1]`, `B = 1`, `W = [1]`. The truth:
`C(∅) = C({0}) = C({1}) = 2`, so `OPT = 2`. The stated recursion returns **1**, which is not
the cost of any admissible set. Over the tree-closure instances I enumerated
(`n ≤ 4`, `c ≤ 3`, `h ≤ c`, `m ∈ {0,1}`, `B ∈ {1,2}`, 279,040 instances, chain and
one-sink-in-degree-2 shapes) the recursion differs from `OPT_C` on 277,836 of them, always
below. It is not the `C₁` DP either: on the same instance `OPT_{C₁} = 0` (`S = {1}`) and the
recursion returns 1, so it over-reports under `C₁` and mismatches on 279,028 instances. It
charges the fill of `S`, so it is correct for neither objective.

Consequences that must change with it: the `REPORT.md` §9 row "one target, tree closure, `T = 1`
| exact `O(|E|·B²)`", the same sentence in the PR body, and `decision.md`'s successor work order,
which proposes a selector built on this DP. The fix is not cosmetic: the materialised branch
must pay for the predecessors too, e.g. by carrying a second state "`v` is filled" and charging
`Σ c` over the union of the filled nodes' closures. None of the empirical results move — `OPT`
is computed by exhaustive enumeration everywhere — so this is a statement-level defect, but it
is a false theorem in the record.

### 4. B3 (census) — **closed on its three asks; one new defect in the same section**

Closed: four strata by edge count, 50,000 each, all capped; the per-stratum table reproduces
cell for cell from `evidence/results-charged.json` (mine, §1 above); the 80.68 % headline appears
only as revision 1's withdrawn number (`REPORT.md` §3, §6.4) — no document presents it as a
current result. The frozen v1 evidence file still records `0.80684` and `815088`; that is correct
for an unchanged frozen file and the record labels it.

New defect (see question 6): the stated **composition** of the sample is wrong.

### 5. The withdrawn `LB2`, the weaker `LB1`, and the 815,088 checks — **essentially closed, one stale sentence**

No document treats the 815,088 checks as evidence. `REPORT.md` §6 calls them "not evidence" and
withdraws `LB2`; §8 marks the row withdrawn; `README.md`, `decision.md` and `PROJECT_STATE.md`
say the same; the count survives only in the frozen v1 evidence file. `LB1` is valid and weak,
with the values 0 / 1 / 1 reproduced above.

One sentence is stale: `MODEL.md` §6 item 4 still says submodularity "**is used** for `LB2`
(`REPORT.md` §8) and checked by exhaustive diminishing-return tests", in the present tense,
while §8 withdraws `LB2` and `REPORT.md` §1 says "no longer used". It should say it *was* used
and is now unavailable.

### 6. The `B = 1` sample and the missing `n = 4` search — **stated, but the `B = 1` statement is false**

`n = 4`: correctly stated as a limit in `REPORT.md` §5.3, §8 (`EXACT`) and §10.5, and no `n = 4`
instance was examined (the evidence has no `stage4` key). Nothing in the record depends on
`n ≥ 4`, so no claim is undermined.

`B = 1`: stated as a limit in §6.5 and §10.5, but the statement "**every one of the 200,000
sampled instances has `B = 1`**, because each stratum's cap is reached inside the first budget
block" is **false**. I recounted the composition:

| stratum | composition |
| --- | --- |
| `|E|=0` | 34,992 at `B=1, T=3`; **15,008 at `B=2, T=3`** |
| `|E|=1` | 34,992 at `B=1, T=2`; 15,008 at `B=1, T=3` |
| `|E|=2` | 50,000 at `B=1, T=2` |
| `|E|=3` | 29,160 at `B=1, T=2`; 20,840 at `B=1, T=3` |

The edgeless stratum cannot reach 50,000 inside `B = 1`: with `T ∈ {2,3}` only `T = 3` covers
three nodes, so that block has `729 · 8 · 6 = 34,992` instances, not 50,000. The file's own
additivity count confirms it: `34,992 · 4 + 15,008 · 7 = 245,024`, exactly the number reported
(4 admissible sets at `B=1`, 7 at `B=2`).

This does not undermine the percentages or the claims they support. The 15,008 `B=2` instances
are edgeless, so `uses ≡ 1`, `u' ≤ 0`, and `never` is still optimal by construction; the stratum
stays degenerate and its 100 % remains evidence about nothing but the identity. The three
`|E| ≥ 1` strata are all `B = 1`, so the submodularity null ("no admissible triple with `s ≡ 1`
and `B = 1`") is correctly explained, and the substance of §10.5 ("nothing here is a statement
about `B ≥ 2`") survives. What is wrong is the disclosure, in the very section that was added
to fix B3, and the `decision.md` gate row "Census composition declared … pass" that rests on it.

### 7. The wrong hash in `b5c2440` and the file table — **closed**

`b5c2440` quotes `c62a0e4b31b03d3e6d9b6e4a1e4c3a3b1e8e9e0a` for `REPORT.md`. That value is not
the hash of any version of the file: the file at `b5c2440` is
`5c94ac77b8ae763bc44e901baed3f79b428ebace624da4ee216c9a28e1d8ea46`, and at the head
`2065b7a` it is `a7fd12afc8234d6e1fd8924207fe17262cf96033d22a5a5d27c167d2786cdaba`.
`REPORT.md` §13 records `5c94ac77…` for `b5c2440`, names `c62a0e4b…` as the wrong value, and
states that the later commit cannot quote itself. That handling is correct.

I recomputed **every** hash in the table from the bytes at `b5c2440`:

| file | sha256 at `b5c2440` | matches §13 |
| --- | --- | --- |
| `MODEL.md` | `82e3ed047f71940fa8b90c2c5bb4d1f678de736473e99ce87be53a30f8ba820e` | yes |
| `PROTOCOL.md` | `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420` | yes |
| `enumerate_charged.py` | `1a023bb15a652f4b1929a44df65648fa666b95829e58f2cf2d8cd1dc3495de16` | yes |
| `evidence/results-charged.json` | `a5ccddc0c36576e1eba310778eb77f7aa628244f3fd9e617c57b27b822ce2607` | yes |
| `evidence/results.json` | `73248196a8056c36166715a5a1ad7cd832fe077d5150a59cb94184bd9a9b3aee` | yes |
| `evidence/results-strict.json` | `064765ca791c99bcc5a6d2fc7f5ace89cc96277b1bebfbc200e9cacb39f248d2` | yes |
| `README.md` | `46b703335378e2224b76f8aba2c065c51a401237a0e99cfb46bab303a446bef7` | yes |
| `decision.md` | `0ebe1d0627c75095a9da795f0a3dc688a953fc311fcd8a35d48bd7c88c721691` | yes |
| `PRIOR_ART.md` | `e40b846ecb2bc9c430a02dbe799bb88c9d360f9af579641cd6508e96151d61b0` | yes |
| `REPORT.md` | `5c94ac77b8ae763bc44e901baed3f79b428ebace624da4ee216c9a28e1d8ea46` | yes |

The same values hold at the head for every file except `REPORT.md`. The three hashes quoted in
the `ec1e118` message (`MODEL.md`, `PROTOCOL.md`, `enumerate_charged.py`) also match. **No
file's recorded hash is wrong.**

### 8. Is the `k+1` family claim proved for the charged model? — **yes, established, not merely illustrated**

The claim is: for `F(k,T)` (leaves `l₁..l_k`, root `r` with `pred(r) = {l₁..l_k}`, `c = h = 1`,
`s = 1`, `m = 0`, `B = 1`, `W = r` repeated `T` times), `OPT = T+k+1` for `k, T ≥ 2`, the
no-cache and per-item-class cost is `T(k+1)`, and the ratio `T(k+1)/(T+k+1)` is unbounded.

It is a proof, not an illustration, and I checked it independently:

- `s ≡ 1` and `B = 1` make the admissible sets exactly `∅` and the singletons. This step is
  implicit in `REPORT.md` §7 but immediate.
- `∅` pays `c(r) + Σ c(leaf) = k+1` per query, so `T(k+1)`. A singleton `{leaf}` pays the same
  query cost plus a fill of 1, so `T(k+1)+1`. A singleton `{r}` pays the fill of
  `closure(r) = V` once, `k+1`, plus `T·h(r) = T`, so `T+k+1`.
- `T+k+1 ≤ T(k+1) ⟺ k+1 ≤ Tk`, true for `k ≥ 2, T ≥ 2`. So `OPT = T+k+1`, and the ratio
  `T(k+1)/(T+k+1) → ∞` along `T = k`, where it is `k(k+1)/(2k+1) ~ k/2`.
- `u'(v) = (1−1)·T − 1 − 0 = −1` for every node, so `density` and `knapsack` select `∅` and pay
  `T(k+1)`. All 64 enumerated rows agree (`k ≤ 8`, `T ≤ 8`), including the `T = 1` boundary,
  where `OPT = k+1` and the two costs tie at `k = 1, T = 2` (ratio exactly 1).

So the family claim is **established for the charged model**, with the boundary cases stated
correctly. One wording caveat: the abstract says "against the whole **per-item class** the gap is
still unbounded". That quantifier is not what the proof gives. It gives the gap against rules
that admit a node only when `u'(v) > 0` (§7 says so precisely). On this family all `k+1` nodes
have identical own statistics, so a per-item rule with a different tie-break can pick the root
and attain `OPT`. The scoped statement in §7 ("against the per-item class only", with
`roots`/`lru`/`belady` optimal) is right; the "whole per-item class" phrasing is not.

## 3. Findings at this head

| id | severity | finding |
| --- | --- | --- |
| D1 | BLOCKER | `MODEL.md` §5.1's recursion is not exact under the charged objective: the materialised branch never pays for its predecessors' compute, so it charges `Σ_S c` instead of `Σ_{closure(S)} c`. On chain `0→1`, `c=[1,1]`, `h=m=0`, `B=1`, `T=1`, `W=[1]` it returns 1 where every admissible set costs 2. Mismatches on 277,836 of 279,040 tree-closure instances (below `OPT_C`); also mismatches `C₁` (279,028). `REPORT.md` §9's "exact `O(|E|·B²)`" row, the PR body and `decision.md`'s successor question rest on it |
| D2 | BLOCKER | `MODEL.md` §5.2's charged counterexample is mis-computed: it prints `C({1}) = 3+2 = 5` where `C` gives 7 (fill of `{1}`, not of `closure({1})`), and quotes `u = 1, 1` where its own charged `u' = −1, −2`. Recomputed correctly, the charged identity holds on that instance for both singletons. The universal "no additive per-item identity exists beyond the edgeless case" (and `REPORT.md` §9 "no per-item reduction exists") is unproved |
| D3 | BLOCKER | `REPORT.md` §6.5's "every one of the 200,000 sampled instances has `B = 1`" is false: the edgeless stratum's cap is not reached inside `B = 1`, and 15,008 of its instances are `B = 2` (confirmed by the file's own 245,024 = 34,992·4 + 15,008·7). The percentages and the submodularity null are unaffected; the declared composition is wrong, and `decision.md`'s "Census composition declared — pass" row rests on it |
| N1 | NOTE | `REPORT.md` §5.3 says both charged witnesses sit at `T = 2`; `W = [2,2,0]` is three queries, so `T = 3` |
| N2 | NOTE | `MODEL.md` §6 item 4 still says submodularity "is used for `LB2`", while `LB2` is withdrawn |
| N3 | NOTE | The evidence records `reproduces_committed_v1: false` for the strict witness, because the recomputed comparators now use `u'`. `REPORT.md` §4 says the v1 branch "reproduces the committed v1 costs … set by set", which is true for `cost_v1_by_set` and false for the comparators. Say which one the flag measures |
| N4 | NOTE | "Against the whole per-item class" (abstract) is stronger than the proof (rules that admit only positive `u'`) |
| N5 | NOTE | `README.md` calls the pass A witness "the smallest fully enumerated witness"; the body correctly says "first in the declared key order", and B4 was about exactly that distinction. Prefer one phrase |
| N6 | NOTE | `REPORT.md` §6.4's reason "`covers_all` plus edgeless closures force every node to appear exactly once" holds only because `n = 3` and `T = 3`; state the dependence, since it is not true for larger `T` |

## 4. What I did not check

- Whether the seven build-cache eviction policies in `PRIOR_ART.md` §1 are described correctly
  at their current versions. Not load-bearing for any mathematical claim.
- The remaining save/restore, checkpointing and pebbling references beyond the four corrections
  the earlier review checked. I re-read the corrected venue and page-size attributions only.
- Whether the v1 evidence files are what `enumerate.py` produces byte for byte. I did not re-run
  the v1 scripts; the charged script I did re-run, and it reproduces its file exactly.

## 5. Verdict

**ACCEPT WITH CHANGES** at head `2065b7af56a2eea4f672319700d438b3b44bb29a`.

The empirical core of revision 2 is sound and independently reproducible: the two collapses, the
two charged witnesses at the declared-order positions 45,396 and 45,504, the four-stratum census
table cell for cell, the 245,024-check edgeless identity, the submodularity null and `LB2`'s
withdrawal, the 64-row family, `LB1`, every hash, and the removal of every wall time. B3's three
asks, B5's requirement, B4's order, B6 and B7 are met. B1 and B2 are met in wording but not in
substance: `MODEL.md` §5.2 still carries revision-1 arithmetic under a charged label, and
`MODEL.md` §5.1's DP is exact for neither objective. The census disclosed one composition fact
that is false.

Remaining blockers: **D1** (tree DP not exact under `C`), **D2** (`MODEL.md` §5.2 example and
the universal claim), **D3** (the `B = 1` composition claim). All three are text- or
derivation-level; none of them removes the existence result, and none changes a census
percentage, a witness or the family. D1 must be fixed before the `O(|E|·B²)` row, the PR body
and `decision.md`'s successor work order can stand.
