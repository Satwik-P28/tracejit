# TJ-CACHE-001: budgeted materialisation in an execution DAG

A mathematics and prior-art study, not a build. It asks whether budget-constrained
materialisation can choose what to keep so that total execution plus reuse cost is lower than
established caching and recomputation algorithms achieve, under a fixed storage budget.

**Decision: REVISE.** The optimality half is answered, under a **charged store**: on the
smallest fully enumerated witness `OPT = 4` where the five non-item comparators pay 7 and the
exact per-item rule pays 5, and the gap against per-item rules that admit a node only when its
charged value `u'(v)` is positive is unbounded. The practical half is a runtime claim about an
implemented selector, which this work order forbids. No candidate was implemented and no
runtime was measured or claimed.

Revision 1's two witnesses do **not** survive the charged store and their
"minimal separating instance" claim is withdrawn (`REPORT.md` §4).

The next fix round answers the second review (rv100, draft PR #103): the single-query tree
recursion of `MODEL.md` §5.1 now charges the closure fill, so it is exact for `T = 1`; the
§5.2 counterexample is recomputed as a two-query chain; and the census budget disclosure is
corrected. No number changed. `REPORT.md` §12.2 is the point-by-point answer.

The third round (rv101, draft PR #105) corrects Lemma 1: `E` pays a node that two paths of the
walk from the target reach once per path, so it is an upper bound on the least cost. The
`|E| = 3` census stratum is the diamond, where that over-charging applies. `REPORT.md` §12.3
answers it and records the supersession of `PROTOCOL.md` §2 H3.

The fourth round (rv102, PR #106) drops the false biconditional: out-degree ≤ 1 inside the
closure implies `E = L`, but it is not necessary, because a stored node can cut one of the two
paths. Lemma 1 now gives the exact case in the walk: `E = L` iff every node the walk visits
more than once has zero cost. `REPORT.md` §12.4 answers it; no number moved.

| | |
| --- | --- |
| Base | `main` `8d9077009672c159029c2bf7d90165c063492e80` |
| Freeze commit (revision 1) | `8a19eadf4b98d42234f3951ebd8a3aff7807df71` |
| Amendment A-1 freeze | `298215a29eb8d38016652b85684e457e3164d474` |
| Amendment A-2 freeze (charged model) | `ec1e118589b2707ae5041aa31dbfae994ca7d1e2` |
| Protocol sha256 at freeze | `3b3cf19c1976bf4afbc222bdb4acef098d177c48d753f50c185fd942dbd5e522` |
| Protocol sha256 after A-2 | `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420` |
| Product code | not modified |
| Spend | zero, synthetic integer instances only |

## Files

| file | content |
| --- | --- |
| `PROTOCOL.md` | frozen protocol: question, gates, comparators, search space, caps, decision rules; §11 holds amendments A-1 and A-2 |
| `MODEL.md` | revision 2: formal statement with the charged objective, four model variants, the complexity facts, the assumptions named, fine-grained scope |
| `PRIOR_ART.md` | the prior-art screen with URLs, and the four work-order premises it corrects |
| `enumerate.py` | frozen revision-1 enumerator (`C₁`): exact oracle, comparators, search, census, family |
| `enumerate_strict.py` | amendment A-1: the four stronger predicates, importing the frozen definitions |
| `enumerate_charged.py` | amendment A-2: the charged objective, the declared key order, the charged per-item value, the stratified census |
| `evidence/results.json` | revision-1 primary run (`C₁`), unchanged |
| `evidence/results-strict.json` | revision-1 A-1 witness (`C₁`), unchanged |
| `evidence/results-charged.json` | revision-2 run: both v1 witnesses under `C`, the two charged witnesses, the stratified census, the family |
| `REPORT.md` | the study, including §12, the point-by-point answer to review rv99 |
| `decision.md` | decision, gate table, why not another label, what a reviewer should check |

## Reproduce

```sh
python3 research/tj-cache-001/enumerate.py --out research/tj-cache-001/evidence
python3 research/tj-cache-001/enumerate_strict.py --out research/tj-cache-001/evidence
python3 research/tj-cache-001/enumerate_charged.py --out research/tj-cache-001/evidence
```

Deterministic, standard library only. No timing is reported.

## Not claimed

Nothing here is a runtime measurement, a speedup, or a statement about tracejit's engine,
admission rule or performance. No screened system is said to be deficient: all seven are
online by design and none claims optimality. No found instance is claimed to occur in a real
build graph. No `LB2` or submodularity claim is made: the probe found no admissible triple,
so `LB2` is withdrawn. The unbounded gap is claimed only against rules that require a
positive charged per-item value, not against the per-item class as a whole. The coded query
cost `E` is not claimed to be the least cost of serving when the walk from the target visits a
node twice: `MODEL.md` Lemma 1 states the bound and the exact condition.
