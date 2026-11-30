# Research synthesis, Phases 1–10

Every major hypothesis and its final status. Negative findings are kept, not reframed.

| # | hypothesis | status | evidence |
|---|---|---|---|
| 1 | A syscall-level tracer can identify a process's observable inputs well enough to reuse its result | SUPPORTED | Phase 1–3; guards and classifications in `tracejit-guards` |
| 2 | Strict per-invocation hashing is fast enough for a warm hit | FALSIFIED as stated | verification dominates every hit (Phase 8, Phase 10 session: 1.08 ms floor) |
| 3 | Parallel hashing improves the verifier | FALSIFIED | slower; retained as a negative result |
| 4 | Eliminating bytecode-cache writes makes Python workloads eligible | FALSIFIED | eligibility did not follow |
| 5 | Packed delta storage can beat whole-file CAS | SUPPORTED | Phases 6–9: always smaller than whole-file CAS |
| 6 | Packed delta storage can beat `git gc` | CONDITIONAL | Phase 9 yes on binary-heavy corpora; Phase 10 no on two small-text corpora |
| 7 | Checkpoint optimisation materially reduces storage | FALSIFIED as "material" | small storage benefit at real reconstruction cost |
| 8 | Low-rank structure predicts reuse value better than simple heuristics | FALSIFIED | Phase 9: precision@k 0.308/0.212/0.189 versus best low-rank 0.324/0.212/0.144 |
| 9 | Verifier micro-optimisations move the warm path | FALSIFIED | several inside the noise floor |
| 10 | A safe default (opt-in reuse) avoids the hidden-nondeterminism defect | SUPPORTED | Phase 8; Phase 10 corrective release reproduces and closes the published case |
| 11 | Descriptor reuse can be modelled rather than refused | PARTIAL | Phase 9: three admitted cases match native; two refused. Phase 10: parent-side stdin offset mutation refused with native-equivalent output |
| 12 | A caller-declared frozen contract is a useful, honest artifact | SUPPORTED, bounded | Phase 9–10; explicitly not completeness or determinism |
| 13 | Discovery artifacts can be promoted automatically into contracts | NOT TESTED | not implemented; remains the largest open product question |
| 14 | A persistent session materially cuts invocation overhead | SUPPORTED (overhead-dominated) | Phase 10: 4.81 → 1.08 ms per hit at 1000 requests |
| 15 | SQLite lookup is the hit-path bottleneck | FALSIFIED | statements already cached; connection open is 0.4 ms; verification is the floor |
| 16 | Complete historical generations can be reconstructed exactly | SUPPORTED within a stated metadata contract | Phase 10: 40/40 generations, 0 mismatches |
| 17 | Adaptive storage is a general win over Git | FALSIFIED | Phase 10 fair construction: 1.7× larger, 2–5× slower |
| 18 | Economic admission beats always-cache | CONDITIONAL | Phase 2H/8: wins when traces cannot repay themselves, loses when they can |
| 19 | Enforced execution can be established on this host | BLOCKED | no Landlock/seccomp, `CapEff=0` |
| 20 | Immutable runtime generations can be established | BLOCKED | no fs-verity; content-addressed names are not immutability |
| 21 | Exact bounded optimisation improves a storage or verification objective | NOT TESTED | Phase 10 ran no new optimisation |
| 22 | TraceJIT beats declared-input memoisation on economics | NOT TESTED | no declared-input baseline built |

## What survived

1. **The contract and the guards.** Reuse is authorized only by a passing guard set under a named
   tier; the safe default refuses rather than guesses.
2. **Adaptive packed storage as a storage format** — smaller than whole-file CAS everywhere measured,
   competitive with Git on binary-heavy histories, worse on small-text ones.
3. **Exact generation recovery** under an explicitly bounded metadata contract.
4. **A negative-result discipline** that has repeatedly removed attractive but unsupported claims
   (low-rank prediction, parallel hashing, checkpoint optimism, universal storage superiority).

## What did not survive

- Any claim that verification is cheap.
- Any claim of universal determinism, proven native equivalence, or complete dependency discovery.
- Any claim that TraceJIT is faster than native on short commands. It is not, and the honest
  contribution is correctness-qualified reuse for commands expensive enough to repay 1 ms of guards.
- The assumption that a persistent connection was the remaining bottleneck.

## The open question that matters most

The classifier refuses common tools (`sha256sum`, `gzip`, coreutils generally) because glibc observes
`getrandom` at startup. A session, a faster verifier and a better packer all become irrelevant for a
workload that can never be admitted. Turning discovery into a reviewable contract — and deciding
which startup observations are legitimately controllable — is the only path from "careful prototype"
to "useful cache".
