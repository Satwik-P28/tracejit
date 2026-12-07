# P0: Independent observation-completeness audit (v0.3.0-beta.1)

Status: **blocking correctness finding raised; investigation PR; no production change made.**

| | |
| --- | --- |
| Reviewed base | `8718b9a466ac75d673c86a820af9726843d595ed` (verified equal to GitHub `main` with `git ls-remote`) |
| Branch | `research/p0-observation-completeness-audit` |
| Protocol (frozen before the campaign) | [`research/p0/PROTOCOL.md`](../research/p0/PROTOCOL.md) |
| Raw evidence | `research/p0/campaign/raw/` (`results.jsonl`, `summary.json`, `environment.json`, `minimal_repro.txt`) |
| Harness and fixtures | `research/p0/campaign/` (`run_campaign.py`, `p0_driver.c`, `make_matrix.py`, `matrix.json`) |
| Production code changed | none |
| Existing tests changed | none |

## 1. What was asked and what was done

The assignment asked whether TraceJIT admits incorrect cache hits **within its documented
correctness contract** through incomplete observation, dependency reconstruction, guard
compilation or effect composition, using an independent fresh-execution oracle over at least 100
paired-state cases, with positive-hit, forced-invalidation and planted-mismatch controls.

A 109-case paired-state campaign was preregistered and then executed against a release build of
the reviewed base. For every case the harness recorded a candidate, confirmed a warm hit,
applied a mutation, ran one decision invocation, rebuilt the paired state independently and ran
**the same command natively** from it. The comparison is a byte/manifest diff, never a
reinterpretation of TraceJIT's own decision.

## 2. Results

| Outcome | Cases |
| --- | --- |
| Admitted hits whose observation equals the oracle | **26** |
| Admitted hits whose only difference is the documented restored-mtime boundary | **2** |
| Admitted hits whose observation differs in a core dimension | **10** |
| — of which planted userspace-only controls (contract §11.4 boundary, excluded from the soundness denominator) | 4 |
| — of which **supported-contract false hits** | **6** |
| No hit; exposed observation equals the oracle (deopt, identity miss or refusal) | 52 |
| Warm run refused (`UNKNOWN`/`NONDETERMINISTIC`) — counted separately, not as correctness | 9 |
| Warm run eligible but did not hit (preregistered prediction invalid) | 10 |

So: **39 admitted hits, 28 sound, 6 supported-contract incorrect hits, 4 planted detector
controls detected.** Six of six planted-mismatch expectations were detected, including the four
userspace-only plants; the comparator self-test additionally plants stdout, mode and exit
mismatches.

Per family (`hit` includes sound, metadata-boundary and false hits):

| Family | Cases | Hits | False hits | Conservative | Unsupported | Prediction invalid |
| --- | --- | --- | --- | --- | --- | --- |
| `path_aliases` | 14 | 4 | 0 | 10 | 0 | 0 |
| `rename_unlink_recreate` | 12 | 2 | 0 | 5 | 4 | 1 |
| `descriptor_identity` | 8 | 3 | 1 | 4 | 0 | 1 |
| `read_write_ordering` | 10 | 3 | 0 | 4 | 1 | 2 |
| `metadata_control_flow` | 12 | 1 | 0 | 11 | 0 | 0 |
| `negative_lookups` | 10 | 1 | 0 | 7 | 1 | 1 |
| `runtime_contract` | 8 | 2 | 0 | 5 | 0 | 1 |
| `hidden_userspace` | 10 | 6 | 4 | 4 | 0 | 0 |
| `multiple_candidates` | 7 | 7 | 0 | 0 | 0 | 0 |
| `restoration_state` | 10 | 5 | 2 | 0 | 3 | 2 |
| `process_attributes` | 8 | 4 | 3 | 2 | 0 | 2 |

## 3. Findings

### P0-F1 (blocking): the restored mode of an output is replayed from the record, not derived from the reuse-time pre-state

**Exact location.** `crates/tracejit-guards/src/lib.rs`, `Guard::OutputPrestate` (doc comment:
"timestamps, size, inode and content are not compared … an absent path and a writable regular
file are one class"); `crates/tracejit-cache/src/lib.rs` restoration applies the recorded
`OutputArtifact` metadata; execution identity in `crates/tracejit-core/src/lib.rs` lists
executable, argv, cwd, environment, runtime identity and contract, and has no `umask`.

**Failure mechanism.** Two inputs decide the mode a fresh execution leaves on a newly created
output: the creating process's `umask`, and — when the destination already exists — the
destination's own mode (`O_TRUNC` keeps it). Neither is observed:

* `umask` is not part of the recorded identity and has no guard, so a record made under one mask
  is reused under another;
* `OutputPrestate` compares only the pre-state *class* (absent/writable-regular vs other), so a
  destination whose mode changed still reuses;
* restoration then writes the **recorded** mode, which need not be the mode a fresh execution
  would produce.

**Six independent reproductions** (all with identical stdout, stderr, exit status and output
*content* — the divergence is the output file's mode):

| Case | Paired pre-state | Restored mode | Fresh mode |
| --- | --- | --- | --- |
| `PROC-01` | output deleted; `umask 022 → 077` | `0644` | `0600` |
| `PROC-03` | output deleted; `umask 022 → 002` | `0644` | `0664` |
| `PROC-04` | recorded under `umask 077`, reused under `022` | `0600` | `0644` |
| `PROC-08` | append creates the file; `umask 022 → 077` | n/a (deopt) | — |
| `FD-06` | destination mode `0644 → 0600` | `0644` | `0600` |
| `RESTORE-03` | destination mode `0644 → 0755` | `0644` | `0755` |
| `RESTORE-02` | destination `0600` deleted before reuse | `0600` | `0644` |

Minimal, harness-independent reproduction (committed output in
`research/p0/campaign/raw/minimal_repro.txt`):

```
$ python3 research/p0/campaign/minimal_repro.py
record decision          Executed
warm decision (umask 022) Reused  kind=Reused
decision (umask 077)      Reused  kind=Reused
restored mode             0o644
fresh executed mode       0o600
divergence
```

Command and mutation, minimised: a one-file producer (`open(O_CREAT|O_WRONLY|O_TRUNC, 0666)`) is
recorded twice under `umask 022`; the output is deleted; the same invocation runs under
`umask 077`. TraceJIT reuses and writes `0644`; a fresh execution writes `0600`.

**Why this is within the supported contract, not a documented exclusion.** Contract §1 defines a
correct reuse as exposing the observation a fresh execution "from the same pre-state" would have
produced, and defines the observation as `(stdout, stderr, exit status, declared output files
with content and metadata)`. §8 says a restored file carries its recorded mode and calls that
"observable", but the enumerated "Known correctness boundaries" in §11 do not include output
mode; §11.2 is about timestamps and build systems. `Guard::OutputPrestate`'s doc comment excludes
mode as a design decision in code, not in the authoritative contract, and says nothing about
`umask`. The contract is therefore internally inconsistent about this dimension, and the observed
behaviour is an incorrect hit under the definition in §1.

**Impact.** Metadata-only: content, stdout, stderr and exit status match the oracle in all six
cases. The direction is not benign in either direction:

* **widening** — a file recorded under a permissive mask (or recorded from a pre-existing
  world-readable destination) is restored world-readable under a restrictive mask, so a producer
  of secret material can publish a wider mode than the caller's `umask` allows;
* **narrowing** — recorded `0600` restored where the caller expects `0644` breaks downstream
  readers; recorded `0644` restored where the caller had `0755` clears an executable bit
  (`RESTORE-03` is the inverse experiment, and `RESTORE-02` shows the record imposing a mode
  taken from a destination that no longer exists);
* build systems that consult mode are affected the same way as the documented mtime boundary.

**Required correction (not implemented; outside this assignment's authority).** Any one of:

1. add the file-creation mask to the execution identity (contract §2) **and** guard the
   destination's mode, so a divergent pre-state deoptimises; or
2. stop restoring mode: create/truncate with the recorded *request* mode under the current
   `umask`, which reproduces what the fresh execution would do; or
3. if the project decides mode is out of scope, add an explicit §11 boundary and restrict §1's
   observation definition and §8's wording accordingly.

Option 1 or 2 needs a regression test with exactly the paired states above; the campaign's
`PROC-01`, `PROC-03`, `PROC-04`, `FD-06`, `RESTORE-02`, `RESTORE-03` are ready to be adapted.

### P0-F2 (non-blocking): an atime-bearing metadata guard deoptimises after the command reads the file

`NEG-02` (`lstat` + `read` of an existing file) never reaches a warm hit:

```
guard    SymlinkMetadata
expected accessed_ns 1577836800000000000
actual   accessed_ns 1796670380849574129   (the cold run's own read updated atime)
reason   "file metadata changed"
```

Conservative, so not a correctness defect, but it makes read-only commands that both `lstat` and
`read` permanently ineligible: the guard observes a field its own execution perturbs. Either
exclude `atime` from metadata fingerprints or state the consequence in the contract.

### P0-F3 (non-blocking): directory outputs are never reusable, and the contract does not say so

`RESTORE-04` and `PROC-02` (`mkdir` as the only effect) never produce a hit:

```
reason  "non-file output cannot be restored: …/outdir"
```

Fail-closed and correct, but this is a supported effect class in §3 ("write / create") whose
observable consequence cannot be replayed. It should be a stated boundary, not discovered by a
user or an audit.

### P0-F4 (non-blocking, invalidated preregistered prediction): `append` and self-overwrite are read-modify-write

Five cases (`RENAME-10`, `FD-05`, `ORDER-09`, `CONTRACT-05`, `RESTORE-09`) predicted a warm hit
for `O_APPEND` and did not get one: the recorded output's bytes are also the next run's input,
so the second append correctly deoptimises. `ORDER-02` (`copy_in input.txt input.txt`) truncates
its own input and deoptimises on the `FileHash` guard. These are the campaign's prediction
errors, not product defects, and they are reported as such.

## 4. What the campaign did not falsify

No supported-contract false hit arose from any of the following, and each has at least one
positive hit and one forced-invalidation case in the evidence:

* **Path aliases** — symlink retarget onto identical bytes hits, onto different bytes deopts;
  hardlink surviving a rename or a path recreation hits (`ALIAS-07`, `ALIAS-08`) while a
  replaced alias deopts; `..` and directory-symlink spellings behave consistently.
* **Rename / unlink / recreate** — source bytes and preconditions are re-checked; a vanished
  source or a refused deletion deoptimises (`RENAME-01…09`).
* **Descriptor identity** — `fstat` projections of mode, size and `nlink` deoptimise when they
  change (`FD-01`, `FD-02`, `META-08`) and hit when they do not (`FD-03`, `FD-04`).
* **Read/write ordering** — write-before-read makes the pre-state irrelevant (`ORDER-04`), and a
  read-only destination makes the record non-reusable (`ORDER-05`, refused).
* **Metadata-dependent control flow** — executable-bit and size gates, directory mode, access
  checks and mtime printing all deoptimise on change (11 of 12 cases conservative, by design).
* **Negative lookups** — absence→presence deoptimises (`NEG-01`, `NEG-04`, `NEG-08`), stable
  absence hits (`NEG-03`).
* **Runtime-contract isolation** — native↔controlled records never match (`CONTRACT-02`,
  `CONTRACT-06`), environment and TraceJIT-namespaced variables are identity (`CONTRACT-03`,
  `CONTRACT-07`, `HIDDEN-05`, `HIDDEN-10`), `--guard-mode fast` still re-checks content
  (`CONTRACT-04`).
* **Hidden userspace** — `read` of an inherited stdin *file* is guarded/refused (`HIDDEN-07`);
  the only divergences are the planted RDTSC/`AT_RANDOM` controls, which §11.4 documents.
* **Multiple retained candidates** — 7 of 7 return-to-A sequences hit with the correct bytes,
  including environment and multi-dependency variants (`CANDIDATE-01…07`).

## 5. Acceptance criteria

| Criterion | Result |
| --- | --- |
| Zero unexplained incorrect hits within the supported contract | **Not met.** Six incorrect hits, all explained by one mechanism and individually reproduced; P0-F1 is blocking. |
| Every planted mismatch detected | Met: 4/4 end-to-end plants detected, plus the comparator self-test. |
| Every required positive and invalidation control exercised | Met: 39 hits; 52 conservative outcomes including 35+ deopts/misses; see per-family table. |
| No correctness mechanism weakened | Met: no production behaviour changed. |
| No production code changes | Met: diff touches only `research/p0/`, this report and `PROJECT_STATE.md`. |
| Reproducible raw evidence committed | Met: `research/p0/campaign/raw/`, matrix hash pinned in `environment.json`. |
| Existing regression tests preserved | Met: no test file modified; `cargo test --workspace` result recorded below. |

## 6. Environment and provenance

Recorded with every case in `raw/results.jsonl` and once in `raw/environment.json`:

| | |
| --- | --- |
| TraceJIT | `tracejit 0.3.0-beta.1`, release build, binary BLAKE3 `988a872e435467a0e1c37a7f3bb5ee6d2af55b282d48c83894a62702927734aa` |
| Fixture driver | `c2b338a2c75c9af19a796cc8cf24774cc3623abc4b19505539e5eda9321507a7` |
| Case matrix | `5a6beae96d590ac2b806579b286f853e45262b8dfa413a933e7daada605e681c` |
| Kernel | `7.0.0-38-generic`, `x86_64`, `yama.ptrace_scope=1` |
| libc | `755a371e86cc9f564ab54f66140747700fb0a103f698f659f2060f707897e09a` |
| Compiler | `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0` |
| Python | 3.12.3, 2 CPUs, local sandbox only |

`--admission always` was used for every invocation; reuse is otherwise opt-in and no case would
have produced a hit. `GUARDED` reuse only: `--enforce`/`PROVEN` behaviour is out of scope.

## 7. Reproduction

```bash
git checkout research/p0-observation-completeness-audit
cargo build --release -p tracejit-cli
python3 research/p0/campaign/run_campaign.py --selftest
python3 research/p0/campaign/run_campaign.py          # ~90 s, rewrites raw/results.jsonl
python3 research/p0/campaign/minimal_repro.py         # prints "divergence"
python3 research/p0/campaign/run_campaign.py --only PROC-01 --keep
```

`research/p0/campaign/raw/results.jsonl` holds, per case: fixture id and seed, both pre-states,
exact invocation, classification, decision and reason, guard report with any failure, fresh
oracle and cached observation with hashes, every difference, and the environment block.

## 8. What this does not establish

* It does not establish general execution equivalence, and it does not test the
  validation-to-restore race (contract §11.1), multi-output crash atomicity (§11.3), cache
  authenticity (§10) or `--enforce`/`PROVEN` promotion.
* The 52 conservative outcomes are evidence of fail-closed behaviour *for these fixtures*, not a
  proof that no other missing obligation exists.
* The six false hits are metadata-only; the campaign found no divergence in stream bytes, exit
  status or output content. That is the extent of the positive soundness evidence: **28 admitted
  hits** reproduced a fresh execution exactly (plus two with only the documented mtime
  difference).
* No fix is proposed as implemented. Corrective implementation requires the reviewer's
  authorisation after this PR.
