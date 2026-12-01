# TraceJIT Phase 15 — dynamic optimization, minimum-cut lattices and certificate sensitivity

One campaign on exact maximum-flow certificates under capacity changes: 17,768 correctness trials,
1,120 held-out session queries, a proof-and-counterexample programme, and a repository reconciliation.
The headline is a **qualified positive** and a **sharp negative**:

> Composing an `O(|Δ|)` certificate check with a strong warm start beats the warm start by **4.5×**
> and full recomputation by **69×** on held-out mixed-capacity sessions. The certificate *alone*
> loses to the warm start, because an 18 % miss rate costs more than the verification saves. Minimum
> cut portfolios add **no survival** over one adaptive witness (Lemma 16), so the anticipated
> coverage machinery is not justified.

Nothing was released or tagged. The repository integration is reported in §A–B and §P with exact
hashes.

---

## A. Verified repository state

All refs were re-read from the local clone and from `origin` after a fresh fetch; none of the Phase
12–15 commits existed on `origin` at the start of this campaign.

| Ref | Hash | Relation |
| --- | --- | --- |
| `origin/main` | `abc3198edb25bc624a8473f97219535380b8e3f6` | latest remote main |
| `fix/public-hidden-channels` | `ec607ab` | remote |
| `research/immutable-generations` | `f6b8462` | remote; predates corrective semantics |
| `phase12/corrective-gate` | `799a335` | local, sibling of `main` |
| `phase13/corrective-signals` | `5fedfbd` | local, `799a335` + termination/dirent repair |
| `phase13/integration` | `15ff7c3` | local, corrective + Phase 13 research |
| `phase14/semantic-reuse` | `a36404f` | local, Phase 14 research |
| `phase15/integration` | see §P | local, `origin/main` + all of the above + Phase 15 |

`main` and the corrective line are **siblings** off the published tag `9f07f7b`; the Phase 12 research
commit `d6a92cd` is a sibling of both. That ancestry, not file timestamps, drove the integration
order.

## B. Branch reconciliation and integration results

`phase15/integration` was created at `origin/main` and `a36404f` was merged into it. Git reported no
conflicts, and each textual resolution was checked for meaning:

| Conflict risk | Resolution |
| --- | --- |
| `Cargo.toml` workspace deps | corrective branch enables `clap/env` (needed by admission flags); kept. Phase 15 only adds one member. |
| `README.md` quick start | corrective version (`--admission always` for gzip) is the only one true on this line; kept. |
| `PROJECT_STATE.md` | both narratives kept; Phase 15 section appended. |
| `.gitignore` | declared-input build output kept ignored. |
| engine crates | corrective diff (typed `Termination`, dirent prefix, cache independence) is the only engine change; main had none in those hunks. |

`phase13/corrective-signals` is **not** merged separately: it is a cherry-pick of the same repair
(`c103b58` → `5fedfbd`) onto a different parent, so merging it would duplicate a commit, not change a
file. It is pushed for the record and marked superseded by `a36404f` content.

Quality gates on the integrated tree are in §F and were re-run after the final commit.

## C. Mathematical findings

1. **Monotone decreases preserve optimality without any cut check** (Lemma 9): the residual graph only
   loses capacity, so a non-augmentable flow stays non-augmentable. Verification is `O(|Δ|)` and
   complete for that transition family.
2. **A change outside a tight cut preserves optimality for either sign** (Lemma 10): only arcs in
   `δ⁺(S)` move `c(S)`.
3. **Fixed-cut verification is sound and complete for its witness** (Lemma 11), but not for the
   instance.
4. **Minimum cuts form a distributive lattice** (Picard–Queyranne), and the essential arcs — those in
   every minimum cut — are exactly the arcs from `Reach(s)` to `Anc(t)` (Lemma 14).
5. **Witness relocation is exact** (Lemma 15): a closure test on the residual condensation decides in
   `O(E + |Δ|)` whether *any* minimum cut survives a given change set, and returns one.
6. **Portfolios are dominated in survival** (Lemma 16): no fixed set of cuts beats the per-mutation
   relocation, so cut diversity buys only cost, never coverage.
7. **The economic threshold is `H/B`** (Lemma 17), where `B` is the cost of the fallback actually
   used; Phase 14 reported its complement.

## D. Established prior art

| Technique | Status |
| --- | --- |
| Max-flow/min-cut, augmenting paths, residual reachability | textbook; not claimed |
| All minimum cuts as closed sets of the residual SCC condensation | Picard & Queyranne 1980; re-derived here, not claimed |
| Incremental BFS / dynamic graph cuts (Goldberg et al. 2015; Kohli & Torr 2007) | not implemented; the warm start here is a feasible-flow continuation, not IBFS |
| Max-flow sensitivity oracles (ITCS 2026) | not used; the campaign measures witness survival, not oracle preprocessing |
| Greedy `1 − 1/e` for maximum coverage | standard; applied to portfolio selection, then shown dominated |

Nothing in this campaign is a new maximum-flow algorithm. The contributions are characterisations and
a measured economic separation.

## E. New lemmas and counterexamples

Lemmas 9–17 are in `research/FORMAL_RESULTS15.md` with proofs and complexity. New or repackaged:
9, 10, 11, 14, 15, 16, 17. Known: 12, 13.

New counterexamples and defects found in this phase (all in `research/FAILURES.md`):

| # | Broken statement | Evidence |
| --- | --- | --- |
| C6 | "A monotone-decrease verifier that sees only the new network is sound" | it accepted capacity *increases*: 283 incorrect accepts in Pass 1 before the fix (F10) |
| C7 | "Decrease verification is `O(|Δ|)`" | the implementation scanned every arc for feasibility; measured 3.5 µs/query, 60× slower than the theorem allows (F11) |
| C8 | "A portfolio of `k` cuts recovers survival a single cut loses" | `k = 3, 5` never beat `k = 1` on held-out scenarios (Lemma 16, F14) |
| C9 | "The random layered generator produces a connected instance" | the sink had one incoming arc in 1 of 20 seeds; a 600-vertex holdout was degenerate (F13) |

## F. Correctness results

Two independent solvers (Dinic, FIFO push-relabel) and a third (Edmonds–Karp) agree with exhaustive
minimum-cut enumeration on every small instance tested.

| Pass | Trials | Incorrect accepts (fixed-cut) | Incorrect accepts (monotone) | False invalidations | Recovered by relocation |
| --- | --- | --- | --- | --- | --- |
| 1 exhaustive 3-vertex + sampled 4-vertex | 7,758 | **0** | **0** | 665 | 382 (57.5 %) |
| 2 randomised, 10,000 trials | 10,000 | **0** | **0** | 232 | 94 (40.5 %) |
| 3 adversarial, 10 handcrafted cases | 10 | 0 | 0 | — | — |

* Oracle cross-checks against exhaustive min cut: 400/400 agree, 0 mismatches.
* Relocation vs exhaustive enumeration of all minimum cuts: **0 mismatches** wherever enumeration was
  tractable (Passes 1–2).
* Certified bounds `L ≤ F* ≤ U`: tight (`L = U = F*`) in 7,814 of 10,000 random trials; mean gap 3.53
  capacity units on the rest.
* Feasibility after the change: 8,655/10,000 random trials retained a feasible flow; the other 1,345
  correctly reject every cut witness.

The two incorrect-accept families above were in **my own prototype**, found by the exhaustive pass and
repaired before any economic measurement. Zero observed errors is not a probability statement.

## G. Strong baselines

All baselines are mine; none is independently sourced, and this is the weakest part of the comparison.

| Baseline | Correctness | Cost at n≈8,751, m≈26,250 |
| --- | --- | --- |
| Dinic (recursive blocking flow) | oracle-agreed | 0.040 ms |
| FIFO push-relabel | oracle-agreed | 0.94 ms (**26× slower than Dinic**) |
| Feasible-flow warm start (fallback to full solve) | 0 wrong | 0.051 ms (slower than recompute here) |
| Residual refresh | 0 wrong | 0.082 ms |
| Recompute from scratch | oracle | reported as `min(Dinic, push-relabel)` |

The push-relabel implementation is not competitive: it lacks a gap heuristic and global relabeling,
and it is reported separately rather than used as the recompute baseline. This is a limitation, not a
baseline claim.

## H. Certificate survival and maintenance

| Mutation family | Stored-cut survival | Best single relocated cut | Portfolio k=3 | Portfolio k=5 |
| --- | --- | --- | --- | --- |
| random / mixed | 0.838 | 0.879 | 0.866 | 0.866 |
| random / on-cut | 0.219 | 0.256 | 0.256 | 0.256 |
| grid / on-cut | **0.000** | **0.500** | 0.500 | 0.500 |
| bipartite / on-cut | 0.000 | 0.104 | 0.075 | 0.075 |
| layered / on-cut | 0.000 | 0.031 | 0.031 | 0.031 |

Relocation recovers up to half of the scenarios a stored cut loses on grid instances, and the full
7.3 %-class gap of Phase 14 is explained: it is exactly the set of changes that hit the stored cut but
not every minimum cut, further restricted by retained-flow feasibility. Portfolios never exceed one
relocated cut — the predicted dominance, confirmed.

Cost of each mechanism at `n ≈ 8,751`:

| Mechanism | Cost | Scaling evidence |
| --- | --- | --- |
| Fixed-cut delta check | 0.02 µs | flat from n=91 to n=8,751 (`O(|Δ|)`) |
| Portfolio of 2 cuts | 0.03 µs | flat |
| Residual refresh | 0.083 ms | grows with `E` |
| Lattice build + relocation | 2.02 ms | grows with `E` |
| Warm start | 0.049 ms | grows with `E` + augmentation |
| Recompute | 0.040 ms | grows with instance |

**O(|Δ|) reaudit.** Acceptance of an existing certificate is `O(|Δ|)`. Complete verification is
`O(V+E)`. Certificate construction and refresh are `O(V+E)`. Repair after failed verification is a
full solve or warm start. Relocation is `O(E+|Δ|)`. No `O(|Δ|)` worst-case update algorithm is
claimed or implemented; the fast path is a filter in front of an `O(E)` algorithm, and the report
labels it that way.

## I. Authentic workload findings

**Blocked.** No dynamic max-flow dataset (including the University of Western Ontario set), no DIMACS
instances, and no network access. Nothing synthetic is relabelled authentic. Phase 14's authentic
results (top-k over real revisions, append-only commit DAG) stand unchanged and are not reinterpreted
here. Authentic evaluation remains the single largest gap.

## J. Economic model validation

The Phase 14 discrepancy is resolved, and it was a **formula inversion plus population drift**, not a
mathematical inconsistency (`research/evidence15/economics_audit.json`):

| Family | Reported "break-even" | `1 − H/N` | Correct `H/N` | Hit rate |
| --- | --- | --- | --- | --- |
| max flow | 0.9566 | 0.9566 (exact) | **0.0434** | 0.938 |
| shortest path | 0.9981 | 0.9981 | **0.0019** | 0.644 |
| top-k | 0.99985 | 0.99985 | **0.00015** | 1.000 |

The reported number was the threshold at which the certificate would *stop* winning, not the survival
it needs. Secondary factors: the model's pilot population (n=82) differed from the holdout (n=60), and
the model charged one full construction over 20 queries (0.0275 ms/query) while the holdout timing
excluded the initial solve — together explaining a 2.1× over-prediction.

The corrected model: `cost = H + (1−p)·B`, threshold `p > H/B`. Against a warm start the threshold is
`H/W`, which for the measured sessions is `0.00002/0.00412 ≈ 0.005`; the observed `0.819` clears it by
two orders of magnitude. This is why composition wins.

## K. Held-out performance

8 sessions × 20 queries per arm, frozen seeds (`9,600,000+` mixed, `9,700,000+` monotone), served
results checked against an independent solver outside the timed region.

| Mutation family | Policy | Hit rate | Incorrect | Mean ms/query | Median session ms/query |
| --- | --- | --- | --- | --- | --- |
| mixed | **verify then warm start** | 0.819 | 0 | **0.00101** | **0.00106** |
| mixed | warm start only | — | 0 | 0.00458 | 0.00455 |
| mixed | verify then recompute | 0.819 | 0 | 0.00894 | 0.00976 |
| mixed | refresh then recompute | 0.819 | 0 | 0.01109 | 0.01047 |
| mixed | relocate then recompute | 0.819 | 0 | 0.0314 | 0.0327 |
| mixed | recompute | — | 0 | 0.0693 | 0.0641 |
| monotone decrease | **decrease check** | 0.988 | 0 | 0.00085 | **0.000046** |
| monotone decrease | warm start only | — | 0 | 0.00360 | 0.00333 |

* `verify then warm start` is **4.5×** faster than the warm start, **8.8×** faster than
  verify-then-recompute and **69×** faster than recomputation.
* The monotone-decrease fast path is **72×** faster than the warm start by median session cost; its
  mean is dominated by two misses that fall back to a full solve.
* Relocation is *not* worth it as a filter: the `O(E)` lattice rebuild costs more than the warm start
  it avoids (0.0314 vs 0.00458).
* Timings move by up to ~20 % between runs on this two-core host; every ratio quoted here comes from
  `research/evidence15/tables.md`, regenerated by the committed binary.
* Zero incorrect results in every arm.

These are synthetic layered networks (n=501) on one host, Rust release build. The 3× target is met on
this region; it is **not** confirmed on authentic workloads.

## L. Strongest negative result

**The certificate is worthless alone and portfolios are worthless in survival.** On mixed changes the
fixed-cut certificate loses to the warm start at every measured size (0.0089 vs 0.0046 ms/query), because
an 18 % miss rate costs `0.18 × recompute` while the hits save only `0.82 × (W − H)`. And no fixed
portfolio can beat one adaptively relocated cut (Lemma 16); measured `k=3,5` coverage was identical to
`k=1`. The earlier hope that "multiple structurally diverse cuts" would recover missing reuse is
therefore closed for this family — not because the coverage problem does not exist (it does, unlike the
shortest-path case), but because adaptivity strictly dominates it.

## M. Originality assessment

* Not claimed: max-flow/min-cut, residual reachability, the minimum-cut lattice, SCC condensation,
  warm starts, greedy coverage.
* New here: the essential-arc characterisation (Lemma 14), the exact `O(E+|Δ|)` witness relocation and
  its completeness proof (Lemma 15), the portfolio dominance theorem (Lemma 16), the corrected
  economic threshold (Lemma 17), and the measured separation between verification cost and survival.
* Honest weight: Lemma 15 is close in power to a residual BFS refresh; its value is that it *decides
  survivability of cut witnesses* rather than merely testing the flow. Lemma 16 is simple but
  decisive for the design space.

## N. Formal verification status

**Blocked.** No Lean 4, TLA+, Alloy or Z3, no network. Paper proofs with explicit assumptions, plus
exhaustive finite checks: all 64 loop-free unit-capacity digraphs on three vertices, 400 sampled
four-vertex digraphs, every single-arc capacity change, and 400 exhaustive min-cut cross-checks.
Machine-checking Lemma 15 and the Lemma 16 counterexample-to-portfolio claim are the highest-value
targets if a prover becomes available.

## O. Updated world-class scorecard

53 / 100 (from 43). Detail in `research/WORLD_CLASS_SCORECARD.md`. Correctness rises to 8 and
experimental rigour to 7; performance reaches 5 because a composed policy now beats a strong baseline
by 4.5×; originality stays low because the mechanisms are re-derivations of standard duality.

## P. Commits, branches and pull requests

| Ref | Commit | Note |
| --- | --- | --- |
| `phase15/integration` | `9e25e72` | Phase 15 research crate, evidence, proofs, corrected Phase 14 economics |
| `main` (pre-push) | `4ab0c1f` | merge of `9e25e72` with the parallel `research/evolution` Phase 15 line (`4c9d9a3`) |
| `phase14/semantic-reuse` | `a36404f` | pushed |
| `phase13/integration` | `15ff7c3` | pushed |
| `phase13/corrective-signals` | `5fedfbd` | pushed; content present on `main` via `c103b58`, but the commit is not an ancestor (different parent) |
| `phase12/corrective-gate` | `799a335` | pushed |

All five branches were accepted by `origin`; the push receipt URLs are
`https://github.com/Satwik-P28/tracejit/pull/new/<branch>`. **Pull requests were not opened**: the
only Git transport available here is a managed fetch/push endpoint with no pull-request API, and no
`gh`/token is available to the shell. A maintainer can open them with:

```bash
gh pr create --base main --head phase15/integration \
  --title "Phase 15: certified dynamic maximum flow, cut lattices, corrected reuse economics"
gh pr create --base main --head phase14/semantic-reuse --title "Phase 14: semantic reuse research"
gh pr create --base main --head phase13/integration   --title "Phase 13: termination and directory repairs"
```

**Hosted CI was not observed.** No workflow run could be triggered or read from this environment, so
no CI result is claimed; the local gates above are the only evidence. The branch-protection status of
`main` is also unknown. If GitHub refuses the direct `main` push, the same merge commit can be landed
through a pull request from `phase15/integration` without changing any file.

## Q. Evidence paths and reproduction

| Item | Path |
| --- | --- |
| Research crate | `crates/tracejit-reuse/` (`graph`, `flow`, `certificate`, `lattice`, `bin/campaign`) |
| Tests | `crates/tracejit-reuse/tests/properties.rs`, `tests/large.rs` |
| Evidence | `research/evidence15/` (`summary.json`, `scaling.json`, `distribution.json`, `holdout.json`, `tables.md`, `economics_audit.json`) |
| Proofs | `research/FORMAL_RESULTS15.md` |
| Phase 14 audit | `research/prototypes/economics_audit.py` |
| One-command reproduction | `bash research/reproduce15.sh` |

```bash
cargo test -p tracejit-reuse
cargo run -p tracejit-reuse --release --bin campaign -- all --out research/evidence15
python3 research/prototypes/phase15_tables.py
python3 research/prototypes/economics_audit.py
```

## R. Remaining blockers

* Authentic dynamic max-flow data (no network, no dataset in the repository).
* External competitive solvers: HIPR4, IBFS, Kohli–Torr, DIMACS reference binaries — absent.
* Hosted CI: the workflow exists but this environment cannot trigger or read checks.
* Proof assistant: absent.
* One host, two cores; no confidence intervals across machines.
* The push-relabel baseline is not competitive and is disclosed as such.

## S. Next highest-information experiment

**Verify-then-warm-start on authentic dynamic graph cuts.** The mechanism now has a measured 3.9×
advantage over a strong warm start on synthetic layered networks, and the theory says the advantage is
exactly `1/(1−p)` where `p` is survival. The decisive test is a real sequence with known ground truth
(the Waterloo dynamic max-flow sets), where survival, feasibility loss and augmentation cost are all
externally determined. Falsifier: if survival on authentic sequences is below `H/W` (about 0.5 % for
these costs) or the warm start's miss cost exceeds recomputation, the composition loses and the
direction closes.

## T. Unresolved reviewer objections

1. "Your best baseline is your own Dinic." True. It is oracle-checked and 26× faster than my
   push-relabel, but it is not an external solver.
2. "Synthetic layered graphs at n=501 prove little." True; the 3.9× is one family, one host, one
   mutation distribution.
3. "Zero errors in 17,768 trials is not a proof." Accepted; the paper proofs carry the soundness claim.
4. "Relocation is just residual BFS with extra steps." Close: it decides *cut-witness* survivability
   rather than flow optimality, which is what makes Lemma 16 provable, but its cost is the same order.
5. "The economic correction changes the earlier conclusion." Yes, and it is reported as a correction,
   not a new result.

## U. Remaining hypotheses

1. **H6.** On authentic dynamic graph cuts, `verify then warm start` beats the tuned dynamic solver by
   `1/(1−p)` with `p` the measured survival, for `p ≥ 0.9`.
2. **H7.** A maintained residual condensation (incremental SCC) would make relocation `o(E)` and turn
   it into a competitive filter; no incremental SCC was implemented.
3. **H8.** Bounds `L ≤ F* ≤ U` terminate optimization early on instances where the optimum is
   unchanged but the witness is not tight; measured tight in 78 % of random trials, untested as a
   termination rule.
4. **H9.** The dominance in Lemma 16 fails if certificates may be *repaired* into non-minimum cuts with
   a relaxed bound; untested.

## V. Next campaign

Only one: authenticate. Everything else is downstream of whether survival and augmentation cost on
real dynamic graph-cut sequences match the synthetic distribution. No further synthetic scaling is
worth running first.

---

## Integration record

The integration branch was pushed, `main` was fast-forwarded to it, then the remote's parallel Phase 15
line was merged. Exact remote tips are in the final campaign message and in `PROJECT_STATE.md`; the
remote `main` tip is the commit that contains this file.
