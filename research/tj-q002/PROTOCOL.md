# TJ-Q002: bounded permission-model-to-production conformance — preregistered protocol

Status: **frozen before any production measurement**. This file, `protocol.json`,
`model-production-correspondence.md` and the pair-selection rules in `model_production.py` are
committed before the first TraceJIT conformance run. Amendments are appended to §10; no frozen value
is edited.

| | |
| --- | --- |
| Assignment | TJ-Q002, independent reviewer |
| Repository | `Satwik-P28/tracejit` |
| Pinned base | `main` at `1fb25453a1cdeb3359d0ee04bb4396725132db92`, tree `fe50619a560a6cd6681c87e220989e8292f90289` (merge of PR #81, TJ-Q001) |
| Branch | `research/tj-q002-model-production-conformance` |
| Unit of work | `research/tj-q002/` only |
| Production Rust source | **not modified**; no admission-rule change, no guard weakening, no optimisation |
| Historical evidence | `research/tj-r001/` and `research/tj-q001/` are read only |
| New dependencies | none |
| Budget | at most 96 production pairs, at most 77 original native probes, at most 2 CPU-hours of experimental execution excluding ordinary compilation |

## 1. Question

Does the production implementation conform to the bounded permission semantics that TJ-R001
established independently, when the modeled states and operation sequences can be instantiated under
the actual production observation contract? Which modeled behaviours are supported, conservatively
refused, environmentally unavailable or not representable?

## 2. Falsifiable claim

For every tested representable state-transition instance: the native observation agrees with the
applicable TJ-R001 prediction; every actual production reuse agrees with fresh native execution from
the same target pre-state; every modeled unsafe transition is refused or executed afresh; unsupported
or unrepresentable states are identified explicitly; and conservative refusals are distinguished from
incorrect reuse. Genuine positive reuse controls and genuinely unsafe mutation controls are required,
because a population that refuses everything cannot show conformance.

## 3. Frozen model artifacts

Read only, never edited. Their SHA-256 is in `protocol.json.inputs_sha256` and is re-checked by
`verify.py`.

| Artifact | Role |
| --- | --- |
| `research/tj-r001/PROTOCOL.md` | TJ-R001 revision-4 protocol |
| `research/tj-r001/MODEL.md` | bounded operational model, state space, 39 sequences, observation |
| `research/tj-r001/REPORT.md` | TJ-R001 decision (`FEASIBLE`, bounded) and results |
| `research/tj-r001/model/perm_model.py` | model revision `4.0.0-post-review-3`; state enumeration and observations |
| `research/tj-r001/model/oracle_model.py` | independent model oracle |
| `research/tj-r001/model/native_probe.py` | the fixed 77-run native sample |
| `research/tj-r001/model/contract_compiler.py` | reference contract compilers |
| `research/tj-r001/evidence/native_sample.json` | the frozen 77 native records |

The model is not changed to obtain agreement with production. `verify.py` re-hashes all eight.

## 4. Correspondence

`model-production-correspondence.md` fixes, before measurement, the mapping between the modeled
initial state, the instantiated filesystem and process state, the state TraceJIT observes while
recording, the target state used at reuse, the model's extended observation and the actual native and
cached observations. It covers every modeled dimension: parent directory permissions, inherited umask,
destination existence and mode, parent and forked-child behaviour, descriptor-slot validity, shared
open file descriptions, descriptor access mode, bound versus orphaned descriptor identity. It also
states that a field invisible to the production observation is **not** assumed verified.

## 5. Bounds and populations

| Item | Value |
| --- | --- |
| Modeled sequences | 39 declared (`perm_model.SEQUENCES`); the 1 probe is outside the alphabet and is not used as a conformance sequence |
| Modeled states | 4,266; 166,374 model evaluations. This study claims no coverage of that matrix |
| Representability audit | all 39 sequences, before any test case is chosen |
| Native sample | the original 77, reproduced unchanged; no case added or removed |
| Production pairs | at most **96**, frozen in `pair-manifest.json` before the first TraceJIT run |
| Pair categories | same-state positive controls; model-equivalent cross-state; model-distinguishable mutation controls; the separating descriptor witnesses; production-refused categories |
| Cache isolation | one fresh cache directory per pair; the source record is produced in that cache only |

## 6. Frozen commands

`$SRC` is `target/tj-q002-src`, a clean detached worktree of `1fb2545`; `$BIN` is
`$SRC/target/release/tracejit`.

| Step | Command |
| --- | --- |
| B build | `cargo build --release --locked -p tracejit-cli` in `$SRC` |
| B doctor | `$BIN doctor --json` |
| B native sample | `python3 research/tj-r001/model/native_probe.py --out research/tj-q002/evidence/native` |
| B representability | `python3 research/tj-q002/representability.py` |
| D freeze | `python3 research/tj-q002/model_production.py --freeze` |
| D run | `python3 research/tj-q002/model_production.py --run --binary $BIN` |
| E verify | `python3 research/tj-q002/verify.py --study research/tj-q002 [--binary $BIN]` |
| E tamper | `python3 research/tj-q002/test_verify.py` |
| F style | `cargo fmt --all -- --check`; `cargo clippy --workspace --all-targets --all-features -- -D warnings` |

## 7. Outcome axes (never combined)

1. **Model agreement** (native): agrees, disagrees, model observation not applicable, correspondence
   unestablished.
2. **Production decision**: reused, executed after identity miss, executed after deoptimisation,
   refused or ineligible, environment-dependent skip.
3. **Correctness**: verified matching reuse, supported-contract incorrect hit, conservative refusal of
   a model-equivalent pair, correct non-reuse of a model-distinguishable pair, unverified observation,
   harness failure.

No success percentage is formed by mixing the three axes.

## 8. Gates and decisions

| Decision | Condition |
| --- | --- |
| **FAIL** | a supported-contract incorrect production hit is established. The exact states, fixture, cache record, decision, native observation and model prediction are preserved; production is not repaired |
| **MODEL DISAGREEMENT** | the native oracle contradicts a TJ-R001 prediction inside its declared domain. The discrepancy is preserved |
| **INCOMPLETE** | the source or model artifacts cannot be pinned, the state correspondence cannot be established, the host cannot show genuine positive reuse, too few faithful pairs exist, mandatory evidence is missing, or the resource cap is reached |
| **PASS** | all 39 sequences classified; all 77 native cases accounted for with justified skips; zero unresolved model-versus-native disagreements among verified cases; every frozen pair accounted for; zero supported-contract incorrect hits; at least one genuine read-only and one genuine output-producing reuse control; at least eight genuine cross-state verified reuses spanning three operation families; at least eight modeled-distinguishable mutation controls spanning three operation families with sound non-reuse; every refusal classified without claiming unnecessary conservatism beyond the model domain; verifier integrity and tampering tests pass; formatting and strict workspace Clippy pass; no production, admission or guard changes |

The cross-state threshold is not lowered. If it cannot be reached, the decision is INCOMPLETE with
the measured coverage.

## 9. Artifacts

`README.md`, `PROTOCOL.md`, `protocol.json`, `model-production-correspondence.md`,
`representability.json`, `representability.md`, `pair-manifest.json`, `environment.json`,
`conformance-report.md`, `claim-ledger.md`, `decision.md`, `verify.py`, `test_verify.py`,
`model_production.py`, `representability.py`, the research-only fixture under `fixture/`, and
`evidence/native/`, `evidence/production/`, `evidence/verification/`.

## 10. Amendments

**A-1 (harness correction before any accepted result).** The first production pass produced 48
records, and every one was `Ineligible` with the reason `unmodeled successful syscall 5: descriptor
metadata on fd 1 has no private named object`: the C fixture used stdio, and glibc's `printf` calls
`fstat(1)` to choose its buffering. The same pass also could not place the declared descriptors on
fds 3 and 4, because CPython's `preexec_fn` error pipe occupies fd 3 in the child. Both are harness
defects, not production behaviour. No pair produced a `Reused` decision, so no pair selection or
expectation depended on the result.

The fixture now writes its event JSON with `write(1)` and no stdio, and a small research-only
launcher (`fixture/state_launcher.c`) constructs the umask and the inherited slots before it execs the
command, so the traced process starts with the declared state and no harness fd is in the way. The
same 48 pairs were re-frozen with the corrected fixture hashes and re-run. The superseded records are
preserved unchanged at `evidence/production/superseded-v1-harness-defect/`. This amendment changes no
pair, no state, no sequence and no threshold.

**A-2 (state reconstruction correction before any accepted result).** The A-1 run restored the
destination by unlinking and re-creating it between the source record and the reuse attempt. That
changed the destination's inode, a field the model does not carry but the production record does
observe, and it deoptimised the same-state read-only controls (`stat`, `open_r`) for that reason. The
frozen correspondence requires the target pre-state to be instantiated exactly, and the production
observation includes the destination's identity, so the reconstruction now restores presence, content
and mode in place and keeps the existing inode whenever the destination exists on both sides. Pairs,
states, sequences, expectations and thresholds are unchanged; all 48 pairs were re-run from scratch.
The A-1 records are preserved at `evidence/production/superseded-v2-inode-recreation/`, and their
contrast is reported as evidence about the production observation requirement. The reconstruction is
also idempotent: it does not call `chmod` when the mode already matches, because `chmod` updates
ctime even when the mode is unchanged, and ctime is another production-visible field the model does
not carry. A reconstruction that always chmods would deoptimise a same-state read-only pair for a
reason created by the harness.
