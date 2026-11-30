# Phase 10 — corrective release, verified contracts, persistent execution, final consolidation

Working branch: `research/immutable-generations`
Corrective branch: `fix/public-hidden-channels`

Every claim below carries one of: **VERIFIED FACT**, **EMPIRICAL FINDING**, **CONDITIONAL RESULT**,
**UNTESTED HYPOTHESIS**, **UNAVAILABLE EVIDENCE**. Numbers come from the JSON files in
`benchmarks/results/generations10/`; nothing here is estimated.

---

## 1. Track R — the published defect reproduced from a clean checkout

**VERIFIED FACT.** A clean worktree at tag `v0.3.0-beta.1` (`9f07f7b`) was built with
`cargo build --release -p tracejit-cli` and produced

```
5af3330cc48f78c3651564ff540a2128639d3ffc0c5f4e2911b4fb6fe67f4064
```

which is the exact digest Phase 9 recorded, so the binary under test is the published one.

`benchmarks/research/generations10/corrective/reproduce.py` then built the Phase 6 hidden-channel
fixture and ran three ordinary invocations per channel with no policy flags:

| binary | channel | decisions | incorrect reuse |
|---|---|---|---|
| `9f07f7b` | rdtsc | Executed, Reused, Reused | yes |
| `9f07f7b` | auxv | Executed, Reused, Reused | yes |
| `9f07f7b` | addr | Executed, Reused, Reused | yes |
| `v0.2.0-beta.1` | rdtsc / auxv / addr | Executed, Reused, Reused | yes (all three) |
| `8eab2c2` (corrective) | rdtsc / auxv / addr | Skipped, Skipped, Skipped | no |

**VERIFIED FACT.** Both `v0.3.0-beta.1` and `v0.2.0-beta.1` are affected. `v0.2.0-beta.1` was built
from its tag and tested with the same script; its binary digest is recorded in
`benchmarks/results/generations10/corrective/v020.json`.

**UNAVAILABLE EVIDENCE.** `v0.1.0` and `v0.1.1` were not built or executed in this phase. Source
inspection (`crates/tracejit-cli/src/main.rs` at both tags) shows a `run(RunOptions { .. })` call
with no admission or reuse selector, and the cache crate at both tags contains the `Reused`
decision, so an ordinary invocation was not prevented from replaying by policy. That is source
evidence of exposure, not a test result, and is labelled as such in the corrective release note.

## 2. Track R — what the corrective patch is

**VERIFIED FACT.** The corrective branch changes one product default and one dependency feature:

- `crates/tracejit-cli/src/main.rs`: `--admission` default `always` → `never`, with
  `env = "TRACEJIT_ADMISSION"`.
- `Cargo.toml`: `clap` gains the `env` feature.
- Harnesses and tests that exercise reuse opt in explicitly.

**VERIFIED FACT.** Four precedence tests pass on `8eab2c2`
(`tests/phase10_admission_precedence.rs`):

1. an explicit `--admission` beats `TRACEJIT_ADMISSION` in both directions;
2. the environment supplies the policy only when no flag is present;
3. an unparseable value is refused before the command runs;
4. the default mode preserves stdout, stderr and exit status exactly.

**CONDITIONAL RESULT.** This prevents *default* unsafe replay. It does not invalidate legacy
records, detect hidden nondeterminism, or make conditional reuse sound. `--admission always`
restores the old behaviour, including the old exposure — documented in `CACHE_MIGRATION.md`.

**VERIFIED FACT (observed behaviour).** On the corrective branch, `--admission never` still creates
the cache directory and writes one admission-cost row, because the direct path records cost. Native
mode on the research branch does not touch the cache at all. The difference is a harmless side
effect, reported rather than hidden.

## 3. Track X — D1, the parent-side shared-description channel

`crates/tracejit-cli/tests/phase10_descriptor_alias.rs` establishes a genuine pre-mutation hit,
then mutates the open file description from the parent, then checks what the tool exposes.
The fixture (`tests/fixtures/stdin4.c`) uses `read`/`write` only: glibc's tcache `getrandom` makes
every coreutils binary nondeterministic.

**VERIFIED FACT.** With stdin on a regular file:

1. run 1 from offset 0 → `Executed`, output `ABCD`, parent's description now at 4;
2. rewind to 0, run 2 → `Reused` (a real hit, so the next step is meaningful);
3. parent seeks to 4, run 3 → not `Reused`, output `EFGH`, which is what native execution produces
   from offset 4; the shared description ends at 8.

**VERIFIED FACT.** An inherited descriptor above standard error still refuses reuse.

**UNTESTED HYPOTHESIS (D2–D4).** `CLONE_FILES`, concurrent descriptor aliases, and capture-pipe
replacement were not implemented in this phase. The engine refuses inherited descriptors beyond
stdin outright, which is why the stdin path is the only one with a positive test.

## 4. Track X — persistent session

`Session` in `tracejit-core` owns one `Cache` and is passed to `run_in_session`; `run` is now a
wrapper. The open is lazy, so a session asked only to run native requests never creates a cache
directory. `tracejit batch <manifest>` is a bounded (4096 requests, 8 MiB), versioned interface with
argument vectors only — no shell, no code, no environment overrides.

**EMPIRICAL FINDING** (`session-true.json`, `/bin/true`, every request a hit):

| requests | native p50 | CLI p50 | frozen p50 | session p50 |
|---|---|---|---|---|
| 1 | 0.58 ms | 5.37 ms | 8.54 ms | 2.30 ms |
| 10 | 0.62 ms | 3.89 ms | 5.29 ms | 1.41 ms |
| 100 | 0.70 ms | 5.02 ms | 4.76 ms | 1.28 ms |
| 1000 | 0.58 ms | 4.81 ms | 4.45 ms | 1.08 ms |

Session-specific open cost: 0.4–2.5 ms once per session. All 1111 requests were `Reused`, with zero
batch errors and stdout identical to native.

**EMPIRICAL FINDING.** Amortizing SQLite open and schema validation removes about 77 % of the
per-invocation tool overhead for this workload (4.81 → 1.08 ms). What remains is identity hashing and
guard verification, not database work — so the next credible optimisation is the verifier, not the
lookup.

**EMPIRICAL FINDING (eligibility frontier).** `sha256sum input.bin` is classified
`Nondeterministic` — "process read randomness via getrandom" — even with
`glibc.malloc.tcache_count=0`. No arm can hit for that workload, so a session cannot be measured on
it. This is a real reach limit of the current classifier, not a benchmark defect.

## 5. Track X — describes what a frozen contract is not

**VERIFIED FACT.** The existing test suite covers contract-body integrity (an edited body fails its
digest), version refusal, and per-invocation re-hashing of every declared input.

**CONDITIONAL RESULT.** A frozen contract is a caller declaration plus a consistency digest. It does
not establish dependency completeness, runtime identity beyond the recorded executable digest,
environment equivalence, or deterministic semantics. The per-invocation cost is visible above: the
frozen arm is 4.4–8.5 ms against 3.9–5.4 ms for the same hit without a contract, because every
declared input is re-hashed.

**UNTESTED HYPOTHESIS.** The adversarial contract matrix (undeclared reads, changed shared library,
symlink replacement, same-size mutation between verification and execution, digest rewrite) and
automatic discovery-to-contract generation were not implemented this phase.

## 6. Track X — fair cold construction and complete generation recovery

Both arms start empty and receive the same 20 revisions exported from this repository. Git packs
from the loose repository it just built; it is never asked to repack an already packed one.

| corpus | Git build | Git after `git gc` | Git after `--aggressive` | generation build | generation retained |
|---|---|---|---|---|---|
| `crates` (20 revs, 1.06 MiB tip) | 418 ms | 0.332 MiB | 0.332 MiB | 2014 ms | 0.550 MiB |
| `docs` (20 revs, 1.70 MiB tip) | 518 ms | 0.903 MiB | 0.902 MiB | 1064 ms | 1.586 MiB |

**EMPIRICAL FINDING (negative).** Under a fair construction comparison the adaptive generation store
is 1.7× larger and 2–5× slower to build than Git on both corpora. Phase 9's advantage came from
binary-heavy corpora compared against whole-file CAS; it does not generalise to small-text histories
where Git's delta chains and tree compression are strong.

**VERIFIED FACT (recovery).** 40 generations across the two corpora were each verified, restored
into a fresh directory after the source tree was deleted, and compared property-by-property with an
independent re-export of the same revision: 40/40 verified, 0 mismatches. Restore p50 is 13.2 ms and
27.7 ms for the two corpora.

**VERIFIED FACT (refusal).** Corrupting a required object makes `generation verify` exit 1 and
`generation restore` exit 1, and the destination directory is never created.

**CONDITIONAL RESULT.** The supported metadata contract is explicit in every manifest: tree, file
contents, type, permission bits, symlink targets, in-generation hard links, declared outputs and
named certificates. Ownership, timestamps, xattrs, ACLs, labels, inode numbers, file flags, device
nodes, FIFOs, sockets and sparse layout are recorded as unsupported and are not reconstructed.

## 7. Hypothesis status

| # | hypothesis | status |
|---|---|---|
| H1 | corrective branch prevents silent ordinary-mode replay of the known counterexamples | **SUPPORTED** — three channels, three invocations, all `Skipped`; four precedence tests |
| H2 | remaining external descriptor cases are modelled or refused | **PARTIAL** — D1 (stdin offset) refused with native-equivalent output; descriptors above stderr refused; D2–D4 untested |
| H3 | discovery-generated contracts provide useful explicit action descriptions | **NOT TESTED** — generation from discovery artifacts not implemented |
| H4 | a persistent session materially reduces end-to-end invocation overhead | **SUPPORTED** on an overhead-dominated workload (4.4× at N=1000); inapplicable to workloads the classifier refuses |
| H5 | prepared-statement reuse and obligation deduplication improve the hit path | **PARTIAL** — statements were already cached; session removes 77 % of tool overhead; deduplication not implemented |
| H6 | adaptive packing stays competitive under fair construction and reconstruction | **FALSIFIED** on both Phase 10 corpora (1.7× larger, slower); **CONDITIONAL** across all evidence |
| H7 | complete historical generations can be reconstructed exactly under a stated metadata contract | **SUPPORTED** for 40 generations plus the fixture case |
| H8 | exact bounded optimisation improves a measurable storage or verification objective | **NOT TESTED** — no new optimisation this phase; Phase 9's low-rank negative result preserved |
| H9 | TraceJIT has a defensible advantage over declared-input memoisation | **NOT TESTED** — no declared-input baseline was built this phase |
| H10 | expanded restore-fault testing and bounded modelling establish the tested invariants | **NOT TESTED** — the seven-case matrix is unchanged; no model written |

## 8. Remaining blockers

- No hosted CI was executed; every gate below is local, on one Ubuntu 24.04 x86_64 host.
- No Landlock or seccomp: `CapEff=0`, so the enforced tier remains unreachable.
- No external execution baseline (ccache, sccache, Firebuild) was acquired.
- Power-loss durability was not tested; process interruption is not the same thing.
- MSRV (1.85) was not compiled this phase.
- Descriptor D2–D4, the adversarial frozen-contract matrix, automatic contract generation, SQLite
  query-plan profiling, obligation deduplication, the bounded formal model, the certificate mutation
  expansion and the declared-input baseline were not implemented.

## 9. Reproduction

```bash
# defect, published tag
git worktree add /tmp/tag v0.3.0-beta.1
(cd /tmp/tag && cargo build --release -p tracejit-cli)
python3 benchmarks/research/generations10/corrective/reproduce.py \
  --binary /tmp/tag/target/release/tracejit --label published

# session
python3 benchmarks/research/generations10/session/measure.py \
  --binary target/release/tracejit --command /bin/true \
  --out benchmarks/results/generations10/session-true.json

# storage and recovery
python3 benchmarks/research/generations10/storage/fair_construction.py \
  --binary target/release/tracejit --repo . --corpus crates --label A \
  --out benchmarks/results/generations10/fair-construction-A.json
```
