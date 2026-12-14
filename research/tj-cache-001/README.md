# TJ-CACHE-001: budgeted materialisation in an execution DAG

A mathematics and prior-art study, not a build. It asks whether budget-constrained
materialisation can choose what to keep so that total execution plus reuse cost is lower than
established caching and recomputation algorithms achieve, under a fixed storage budget.

**Decision: REVISE.** The optimality half is answered — yes, but only by deciding on sets,
with a 25 % gap on the smallest fully enumerated witness and an unbounded gap against the
whole per-item class. The practical half is a runtime claim about an implemented selector,
which this work order forbids. No candidate was implemented and no runtime was measured.

| | |
| --- | --- |
| Base | `main` `8d9077009672c159029c2bf7d90165c063492e80` |
| Freeze commit | `8a19eadf4b98d42234f3951ebd8a3aff7807df71`, before every enumerated run |
| Amendment A-1 | `298215a29eb8d38016652b85684e457e3164d474`, before its own run |
| Protocol sha256 at freeze | `3b3cf19c1976bf4afbc222bdb4acef098d177c48d753f50c185fd942dbd5e522` |
| Product code | not modified |
| Spend | zero, synthetic integer instances only |

## Files

| file | content |
| --- | --- |
| `PROTOCOL.md` | frozen protocol: question, gates, comparators, search space, caps, decision rules |
| `MODEL.md` | formal statement, four model variants, the four complexity facts, given versus modelled |
| `PRIOR_ART.md` | the prior-art screen with URLs, and the four work-order premises it corrects |
| `enumerate.py` | frozen deterministic enumerator: exact oracle, seven comparators, lexicographic search, census, family |
| `enumerate_strict.py` | amendment A-1: the four stronger predicates, importing the frozen definitions |
| `evidence/results.json` | primary run: search result, census, family table |
| `evidence/results-strict.json` | A-1 run: the strict witness and every admissible set of it |
| `REPORT.md` | the study: statement, prior art, both witnesses, what the enumeration covers, census, bounds, complexity, what is not settled |
| `decision.md` | decision, gate table, why not another label, what a reviewer should check |

## Reproduce

```sh
python3 research/tj-cache-001/enumerate.py --out research/tj-cache-001/evidence
python3 research/tj-cache-001/enumerate_strict.py --out research/tj-cache-001/evidence
```

Deterministic, standard library only; about 25 s and 2 s in this workspace.

## Not claimed

Nothing here is a runtime measurement, a speedup, or a statement about tracejit's engine,
admission rule or performance. No screened system is said to be deficient: all seven are
online by design and none claims optimality. No found instance is claimed to occur in a real
build graph.
