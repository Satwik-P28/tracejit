# TJ-Q002: bounded permission-model-to-production conformance

This directory contains the TJ-Q002 study. It asks whether the merged TraceJIT implementation
conforms to the bounded permission semantics that TJ-R001 established independently, on a
prespecified representable subset, with model agreement, production decision and correctness recorded
on separate axes.

**Decision: INCOMPLETE.** The integrity gates, the 77-case native sample and all 48 frozen pairs hold,
there are no incorrect hits and no model disagreements, but only **6** model-label cross-state
verified reuses were measured against the frozen threshold of **8**. Five of the six differ only in
the latent process-tree dimension (the command does not fork) and one is a physically instantiated
parent-mode difference. The threshold was not lowered. These are **amended-protocol measurements**
(A-1 and A-2 were applied after outcomes were seen; the superseded executions are kept and compared).
The measured coverage is in `conformance-report.md`; the decision and its exact reason are in
`decision.md`.

| | |
| --- | --- |
| Base | `main` `1fb25453a1cdeb3359d0ee04bb4396725132db92`, tree `fe50619a560a6cd6681c87e220989e8292f90289` |
| Tested binary | `tracejit` release build of that commit, SHA-256 `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770` |
| Model | TJ-R001 revision `4.0.0-post-review-3`, frozen and re-hashed |
| Native sample | 77/77 agree; 0 disagreements; 0 skips |
| Production pairs | 48 of the 96 cap: 14 verified matching reuses (6 cross-state), 19 conservative refusals, 15 correct non-reuses, 0 incorrect hits |
| Verifier | all integrity gates pass; full observation recomputed for all 14 reuses (stdout digest, stderr, exit status, destination presence/mode/content, entries, parent mode; a missing required field is unverified); 26/26 tamper cases rejected; unmodified evidence accepted |

## Files

| File | Content |
| --- | --- |
| `PROTOCOL.md`, `protocol.json` | frozen protocol, pinned inputs and hashes, thresholds, three axes |
| `model-production-correspondence.md` | Phase A correspondence, dimension by dimension, before measurement |
| `representability.json`, `representability.md` | Phase B audit of all 39 sequences |
| `pair-manifest.json` | the 48 frozen pairs, their states, model observations and equivalence class |
| `environment.json` | kernel, filesystem, mount, credential, compiler/runtime, binary and fixture hashes, worktree status |
| `evidence/native/` | the reproduced 77-case sample and its reconciliation |
| `evidence/production/` | raw per-pair records, manifest hash, and the two superseded harness passes |
| `evidence/verification/` | verifier result, tamper tests, and the state-launcher self-check |
| `conformance-report.md` | the full report: accounting on all three axes, refusals, conservatism analysis |
| `claim-ledger.md` | every claim and its status, plus the prohibited claims |
| `decision.md` | the decision, its exact reason, and the resources used |
| `model_production.py`, `representability.py`, `verify.py`, `test_verify.py` | harness, audit, portable verifier, tamper suite |
| `fixture/` | research-only state adapter and launcher (not production code) |

## Reproduce

```sh
# build the tested binary from the pinned commit (detached worktree target/tj-q002-src)
cargo build --release --locked -p tracejit-cli
# the native sample, the audit and the frozen manifest
python3 research/tj-r001/model/native_probe.py --out research/tj-q002/evidence/native
python3 research/tj-q002/representability.py
python3 research/tj-q002/model_production.py --freeze
# the 48 pairs (uses target/tj-q002-fixture/state_adapter and state_launcher; see the build line in
# fixture/*.c), then the verifier and its tamper tests
python3 research/tj-q002/model_production.py --run --binary target/tj-q002-src/target/release/tracejit
python3 research/tj-q002/verify.py --study research/tj-q002 --binary target/tj-q002-src/target/release/tracejit
python3 research/tj-q002/test_verify.py
```

The fixture is built with `cc -O2 -Wall -Wextra -Werror`; `environment.json` records the source and
executable hashes of the exact bytes used.

## Not claimed

Nothing here shows that the production guards are minimal, that the implementation refines the whole
of Linux permission semantics, that execution is universally equivalent, that every model-equivalent
state is reusable, that any observed refusal is unnecessary, or that performance improved. No
production, admission or guard code was changed, and no external human reproduction was performed.
