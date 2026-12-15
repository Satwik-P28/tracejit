# TJ-E001: eligibility-weighted reuse economics — preregistered protocol

Status: **preregistered, bounded implementation repair complete, execution not cleared; state
`BLOCKED_ON_HOST_QUALIFICATION`** (revision 1.3.27, 2026-12-15). This
file, `protocol.json`, `population.json`, `README.md`, `corpus/` and `harness/` are committed
before the pilot runs. `STATE.md` records that no measurement has been taken. Revision 1.3.27 is
the host-independent-closure revision recorded as amendment A-18: it reconciles one revision
identifier `1.3.27` across the protocol, the record model (`harness/model.py::REVISION`), the
grant and every document; it prepares reviewer-owned public-key registration; it reviews the
measured guard ceiling and makes an unmeasured guard cost INCOMPLETE, never zero; it prepares
amendment A-17 for review without adopting it; and it records input-preparation digests and
competitor availability. It authorises no execution. The only remaining open finding is the host
pin, which is host-dependent. A change of any registered parameter is an amendment in §15; a
measurement taken under an earlier amendment is superseded and never edited.

One revision identifier `1.3.27` is used by the **document and seal revision**
(`protocol.json` -> `revision`), by the **record revision** a clearance grant must name and that
every trial record must carry (`harness/model.py::REVISION`, enforced at
`harness/grant.py::_load` and `harness/verifier.py::verify`), and by the auxiliary revision
documents. Revision 1.3.26 had three inconsistent identifiers; A-18 closes that finding. The
manifest-format revision `1.3.2` in `corpus/input-manifest.json`, `corpus/derived-manifest.json`
and `corpus/pinned-artifacts.json` is a fixture-format revision, not the study revision.

| | |
| --- | --- |
| Study | TJ-E001, eligibility-weighted reuse economics |
| Issue | `Satwik-P28/tracejit#76` (research priority: measure eligibility-weighted net benefit before guard-order search) |
| Pinned base | `main` `ed18578deda93217b4bb9794b97a0a903f4eb31a`, tree `6b727a6e0b6577014e3131ad05be93edac49f269` (merge of PR #82, TJ-Q002 INCOMPLETE record) |
| Branch | `research/tj-e001-eligibility-weighted-economics` |
| Unit of work | `research/tj-e001/` only |
| Production Rust source | **not modified**. No admission rule, guard, contract or optimisation is changed |
| Historical evidence | read only. Nothing under `research/tj-r001/`, `research/tj-q001/`, `research/tj-q002/` or `benchmarks/` is edited |
| Resources | local host only. No paid compute, no privileged infrastructure, no new dependency, no scheduled-workflow change |
| Execution | **not authorised; state `BLOCKED_ON_HOST_QUALIFICATION`.** Revision 1.3.27 must pass an independent executable implementation review on the new head with
complete artifact hashes; the host must be qualified and pinned; then a 20-workload pilot at `N = 5` needs an independently issued clearance grant; then an independent pilot evidence audit; then the 180 extension specifications |

**Correctness before performance.** This study measures whether reuse is economically viable. It does
not authorise guard optimisation, admission weakening, contract changes or a performance claim. A
positive result is a precondition for a later, separately reviewed proposal; it is not permission.

## 1. Question

At repetition counts that a real developer or CI job performs, what is the net end-to-end benefit of
verified reuse across the whole registered population, with admission eligibility measured and
reported, in full cost terms that include recording, failed validation, refusal and restoration?
Where is the break-even repetition count? What share of baseline demand is eligible, and what are
the separate optimistic ceilings for full eligible reuse and for further guard optimisation? What do
matched competitor comparisons show where observation contracts genuinely agree?

## 2. Execution contracts and baseline arms

Three contracts are kept separate. A contract is a declared, frozen execution environment, not an
outcome. Each workload is assigned **one** applicable contract at freeze time from its declared
inputs and runtime, and that assignment is never changed by an observed outcome.

| Contract id | Meaning | Typical workloads |
| --- | --- | --- |
| `native` | strict native execution: no environment adaptation, no allocator or compiler pinning, no engine contract | text, compression, packaging, hash, file metadata, make drivers |
| `allocator-entropy-v1` | audited engine contract that pins allocator and entropy inputs for managed runtimes | CPython and Node workloads |
| `compiler-runtime-v1` | audited engine contract for the GCC/glibc runtime pair of the pinned compiler | C compile, link and binary-rewrite workloads |

Each workload is measured in three arms, and the arms are never mixed:

* **strict native** — the unmodified execution reference. It is the numerator baseline `B_i`.
* **contract-matched fresh** — a fresh execution that satisfies the workload's applicable contract,
  produced by the same audited preparation the engine records, never by an ad-hoc environment edit.
* **TraceJIT controlled** — the production reuse path under that contract. It is the denominator
  `T_i`.

Rule: **a claimed hit is verified only against a fresh execution under its own applicable
contract.** A comparison across contracts is never a match.

The historical allocator-contract verifier semantics are binding and are preserved, not re-invented.
`benchmarks/realworld/contract_check.py` checks, against several independent native executions: the
first controlled run is `Guarded` and matches a direct run; later controlled runs are `Reused` and
still match; a content change deoptimizes and returns the new bytes; an environment change is a
miss; a native invocation never reuses a controlled entry; and output is compared across several
independent direct runs. TJ-E001 keeps every one of those checks. The contract-matched fresh arm is registered for every contract. `native` uses
`direct-subprocess`. `allocator-entropy-v1` and `compiler-runtime-v1` use
`audited-direct-repeat-v1`: independent direct executions of the frozen argument vector from the
registered pre-state under the controlled arm environment, with the audited build identity from the
approved pin, and repeats that must agree with each other and with the controlled delivery. The
verifier also requires the fresh and native direct observations to agree. Each transition retains
its repeats in its own evidence (`reference_repeats`, `reference_repeat`), each repeat from the
restored pre-state, and the verifier rebuilds every repeat from its stored bytes and compares it
with the first direct reference and with the controlled delivery before it accepts the transition
(revision 1.3.26; before that revision the producer ran one direct execution and this paragraph
was false). An unmatched native
baseline is **never** substituted silently. The procedure is implemented and statically tested; it
has not run against the production binary.

**Registered mixed-contract policy.** The primary estimand is the frozen-mix combined estimate over
all three contract strata, in the registered proportions (140 native, 40 compiler-runtime-v1, 20
allocator-entropy-v1). A claimed hit is compared only with a fresh execution under its own
contract. Cross-contract substitution is prohibited. Each stratum is reported separately, and the
combined estimate is valid only when every stratum is complete and valid; an incomplete stratum
makes the primary result INCOMPLETE. The policy is recorded in `protocol.json` and in
`harness/runner.py` (`MIXED_CONTRACT_POLICY`).

`E001-096`, `E001-097` and `E001-098` invoke Python or Node under the `native` contract on purpose:
they test the common case where no audited runtime contract is available, so their reproducible
number is the conservative refusal. That rationale is recorded in `population.json`. A workload
refused under its contract is never moved to another contract after the refusal.

Each contract is reported separately. A combined estimate is permitted only under the frozen mixed
deployment policy registered in this revision. No other mix is registered.

## 3. Measured quantities

The primary quantity is measured wall-clock cost, not a sum of estimates. Cost is measured
cumulatively for a whole repetition sequence, because a sequence may mix outcomes: a hit, then a
miss, then a refusal, then a hit again.

For workload `i`, one independently initialised sequence of `N` invocations:

```
T_i(N) = A_i + sum_{k=1..N} t_i,k
```

`A_i` is the measured sequence-level cost not attributable to one invocation (session start, cache
directory creation or attachment, contract preparation). It is measured by its own monotonic span
around arm initialisation and is stored once per arm in the trial record. It is **never** copied
from the first invocation's duration, and the first invocation is never charged to both `A_i` and
`t_i,1`. `t_i,k` is the full wall-clock time of invocation `k`, from the moment the arm is invoked
to the moment its process is reaped, including every cost actually incurred: cache creation, record
write, lookup, guard validation, restoration, fallback native execution, output delivery, contract
preparation and persistent storage writes. If a setup step is already inside an invocation's
measured duration, its separately charged value is zero.

Component timings are recorded to explain the total and to compute the guard ceiling. They never
replace the measured total.

The native baseline is not a scalar estimate. Every invocation of every arm is a raw record, and
`B_i(N)` is computed from the strict-native invocation records of the same paired trial and the
same repetition count. `T_i(N)` is computed from the controlled invocation records of that trial.
No baseline value is entered by hand, copied from another trial or modelled.

| Field | Definition |
| --- | --- |
| `trial_id`, `workload_id`, `invocation_index`, `arm`, `N` | identity of one invocation |
| `t_k_ns` | full wall-clock time of invocation `k` (CLOCK_MONOTONIC, ns) |
| `native_setup_ns`, `tracejit_setup_ns`, `fresh_setup_ns` | independently measured sequence-level cost `A_i`, once per arm per trial |
| `outcome` | one of the seven outcome classes in §6 |
| `eligible` | boolean. The engine can in principle reuse this workload at this pinned build: supported command and class `GUARDED` or `PROVEN`. Frozen from the contract and the classification, never from timing |
| `reused` | boolean. Engine decision `Reused` and delivery passed the oracle |
| `cache_create_ns`, `record_ns`, `lookup_ns`, `validate_ns`, `restore_ns`, `fallback_ns`, `deliver_ns`, `contract_prep_ns`, `storage_ns` | component timings, reported to explain `t_k_ns` |
| `guard_cost_ns` | the part of `validate_ns` that a sound design could remove (`G`) |
| `oracle` | oracle result for this execution, including unresolved observations |
| `experiment_cost_ns` | experiment-only oracle and measurement cost, **excluded** from `T_i` |
| `host_fingerprint`, `raw_sample_index` | provenance of the sample |
| `observation`, `reference_observation` | SHA-256 of the delivered and fresh-reference stdout, stderr and complete file tree, plus SHA-256 of the complete mode/owner/group metadata and the entry count; a missing digest is UNRESOLVED, never a default |
| `prestate_sha256`, `reference_prestate_sha256` | digest of the restored pre-state seen by the delivered and fresh-reference invocation |
| `oracle`, `oracle_mismatches` | state recomputed from the stored digests, with the exact differing fields; a claimed state that contradicts the digests is rejected |
| `engine_decision` | the actual production decision: kind, cache decision, reason, classification and eligibility |
| `demand_weight` | `q_i`, frozen before execution; `1` for every workload (equal demand, primary estimand) |

Frozen treatment of each cost. These rules are fixed and may not be revised after a result is seen:

* Cache creation and attachment are production cost: they are paid by the first invocation of a
  sequence and are inside `A_i` or `t_i,1`.
* Recording, persistent storage writes and lookup are production cost inside the invoked process.
* Guard validation, restoration and output delivery are production cost inside the invoked process.
* Fallback execution after a failed validation is production cost.
* Contract preparation is production cost when the engine performs it, and is part of the
  contract-matched arm when the harness performs it; the two are reported separately.
* The output oracle, hashing for the record, harness bookkeeping and experiment sampling are
  **experiment-only** cost. They are measured and reported as `experiment_cost_ns` and excluded from
  every `T_i`. The oracle uses the same bytes it must hash; that hash is not reused as production
  hashing.
No field is estimated from another. Missing raw data is reported as missing, not inferred.

## 4. Cost accounting, repetition counts and trials

Two different quantities are registered and never conflated:

* **Repetition count `N`** is the length of one cumulative sequence, `N ∈ {1, 2, 5, 10, 100}`.
* **An independent timing trial** is one separately initialised sequence at the same `N`, with its
  own cache state, its own `A_i` and its own order. Trials are the replicate unit for uncertainty.

Baseline for the same `N` and the same contract-matched inputs:

```
B_i(N) = measured total cost of N fresh strict-native executions
S_i(N) = B_i(N) / T_i(N)        (per-workload speedup, diagnostic only)
```

Headline aggregate, a ratio of total costs over the **complete** registered population:

```
q_i      = demand weight, frozen before execution; q_i = 1 for every workload
S_net(N) = sum_i q_i * B_i(N) / sum_i q_i * T_i(N)
```

`S_net` is the headline. Every workload has `q_i = 1` and appears in both sums, so an ineligible,
refused or missed workload keeps full weight. Eligibility is measured and reported, but it does not
scale or mask a workload's cost. Example: with equal baseline costs, 20 of 200 workloads eligible at
10× and no added cost on the other 180 gives `S_net = 200 / (180 + 20 / 10) ≈ 1.099`, not 10.0×.

Secondary diagnostic, reported but not controlling:

```
S_cond(N) = mean over i with e_i = 1 of S_i(N)      (conditional performance)
```

`S_cond` describes the eligible subset only. It is labelled "conditional performance", is never used
for the economic decision, and is never reported without the eligible share of workloads and of
baseline cost. No aggregate is ever computed on selected hits alone.

Break-even is derived from cumulative measured cost first. Per workload, `N*_i` is the smallest `N`
whose measured `T_i(N)` is no greater than `B_i(N)`. The population break-even is **sustained**: it
is the smallest `N` at which measured `S_net(N) >= 1.0` holds at that `N` and at every larger
registered `N`. A crossing that is reversed at a larger `N` is reported as **NOT SUSTAINED THROUGH
100**, never as an observed break-even. If no crossing is observed by `N = 100`, the result is
reported as **NOT OBSERVED THROUGH 100**. A break-even inferred from a fitted cost model is reported
separately, labelled **extrapolated**, with its model, fit and justification; it never replaces the
measured result and never enters the decision states.

## 5. Ceilings

### 5.1 Eligibility ceiling

```
p_eligible    = sum_i q_i * e_i * B_i(N) / sum_i q_i * B_i(N)   (baseline-time-weighted eligible share)
Smax,eligible = 1 / (1 - p_eligible)
```

`p_eligible` is computed from the frozen population's baseline cost, the measured eligibility `e_i`
and the baseline cost `B_i(N)` at the reported repetition count. `Smax,eligible` assumes infinitely
fast reuse, zero additional overhead and fixed eligibility. It is an **optimistic bound** on what
reusing all eligible demand could deliver. It is not a prediction and not a target.

Its arithmetic: a 1.10× aggregate speedup needs `p_eligible >= 1 - 1/1.10 = 9.09 %` even under those
optimistic assumptions. Below that share, no reuse speed can reach 1.10× on this population.
Recording overhead does not enter this ceiling; it can only lower the realised speedup.

### 5.2 Guard-optimisation ceiling

Separately, let `G` be the measured synchronous guard cost that a sound design could remove under
the unchanged correctness contract (validation and observation work that could be avoided, measured
from `guard_cost_ns`, never assumed). Then

```
Smax,guard = T_current / (T_current - G)
```

where `T_current` is the measured total TraceJIT cost over the same population and repetition
count. This is the optimistic bound if all removable guard cost could be eliminated with no other
cost change. It answers a different question from `Smax,eligible` and cannot replace it: a positive
guard ceiling says nothing about the eligible share of demand, and a positive eligibility ceiling
says nothing about guard cost.

Both ceilings are host-, build- and population-specific. Neither is an authorisation to optimise
guards, and no result here may be quoted as an expected speedup.

## 6. Outcome classes

Every invocation is classified into exactly one class, and every class keeps its full measured cost
in `T_i`:

| Class | Accounting |
| --- | --- |
| `verified_reuse` | full measured cost; oracle verified under the applicable contract |
| `guard_miss` | full measured cost of the failed attempt **and** the fallback execution it caused |
| `conservative_refusal` | full measured execution cost; refusal reason recorded |
| `ineligible_command` | actual production execution cost; the command was not reusable at this build |
| `missing_tool` | retained as a **missing measurement** — no time is imputed and the workload is not silently dropped |
| `harness_failure` | retained as an **invalid measurement** with the failure evidence |
| `incorrect_hit` | a correctness failure; it blocks economic approval whatever the timing |

A missing executable or a failed harness is not economically equivalent to a successful native
fallback. If the complete population cannot be measured, the primary complete-population economic
decision is **INCOMPLETE**. A measured-subset estimate may be reported as a secondary figure with
its coverage and exclusions stated; it cannot substitute for the registered primary result.

Refusal reasons come from a frozen taxonomy: unsupported class, unknown syscall, nondeterminism,
contract mismatch, tool absent, admission rejected, other with text. Every refusal, miss, missing
tool and negative result is preserved in the raw evidence and in the report. No workload is dropped
after outcomes are seen. A workload that loses money is a result, not an exclusion.

## 7. Population, inputs and provenance

**Approved scope for TJ-E001 only.** "TJ-E001 is a prospective, fixed-population synthetic workload
economics census of 200 registered command specifications across ten descriptive workload families.
Three specifications incorporate a pinned public zlib artifact; the remaining specifications use
constructed inputs. The study estimates end-to-end reuse economics under equal specification demand,
registered execution contracts, and a pinned production implementation and host environment. It does
not estimate the distribution of real-world developer workloads, public CI/build coverage,
production adoption economics, or universal TraceJIT performance. The 20-workload pilot is a
feasibility and measurement-integrity gate. The remaining 180 specifications are an
unseen-specification extension, not an independent family-disjoint confirmation population.
Independent review has approved this narrower scope for TJ-E001 only. The broader public CI/build
evaluation requirement in issue #76 remains outstanding."

The population is `population.json`: exactly **200** distinct safe command/workload instances in
**10** descriptive families of 20, fixed before any execution, with equal demand weights. The
population is **diverse by construction, not representative by demonstrated sampling**.

**Inputs are executable specifications, not prose.** `corpus/generators.py` freezes the generator
implementation, the exact distributions, the source revisions, the preparation commands and the
initial filesystem state for every specification. `corpus/input-manifest.json` freezes the expected
input path, size and SHA-256 for every specification, produced by those generators before execution.
A random seed alone is not a specification: a different generator with the same seed is a different
workload, so the generator code is the registered artifact. Every specification record in
`population.json` names its generator function, its arguments, its preparation command and its
expected manifest entries.

**Provenance.** `corpus/provenance.json` maps each family to the public workload sources and the
historical TraceJIT censuses it draws on (for example `docs/COMPARISONS.md`, `docs/audits/PHASE2_CENSUS_DELTA.md`,
`benchmarks/releases/v0.2.0-beta.1/census/census.json` and the workload classes registered by
`research/tj-r001/`). The study is a **synthetic workload census** unless a workload is backed by a
pinned public artifact with a recorded SHA-256. It does **not** claim coverage of public CI/build
scripts. The three zlib 1.3.1-backed specifications are the only pinned public artifacts; the
provenance file says so per family.

### 7.1 Input creation, verification and command fixtures

Manifest authoring and execution preflight are separate operations with separate modes.
`corpus/prepare.py author --root <dir> --out <path>` is the authoring mode: it materialises every
registered input and writes a candidate manifest to the path the author names. `corpus/prepare.py
preflight --root <dir>` is the execution mode: it takes no manifest path, loads the committed
manifests from fixed paths inside the study tree, and compares every entry's kind, bytes, SHA-256,
mode, owner uid, owner gid, modification time and symlink target. Preflight is strictly read-only
and **fails on any discrepancy**: a changed byte, size, mode, owner, timestamp, symlink target, an
unexpected file within a configuration or an unexpected configuration root. It never writes,
regenerates or repairs a manifest or a hash. The execution entry point runs preflight before any
experimental subprocess.

Every registered command has a frozen command-to-fixture mapping in `corpus/command-map.json`, and
`corpus/validate.py` statically checks all 200 mappings against `population.json` and
`corpus/input-manifest.json`. It confirms that every read exists in that specification's frozen
input, every path-like token is a declared read, write or literal argument, every write parent
exists or is declared created, every program is in the pinned toolchain and every derived recipe
resolves. No command is executed by this check. This is a **static mapping validation only**. It
does not prove command semantics, Makefile target validity, script behaviour or executable success,
and it is not a claim that the 200 workloads are operationally valid before they have executed.

The 21 derived-fixture specifications are materialised through the frozen recipes in
`corpus/generators.py` by `corpus/prepare.py build-derived`. The untimed preparation compiles
objects, an archive, a shared object and an executable from the frozen generated C sources. Their
hashes, sizes, source provenance and toolchain fingerprint are committed in
`corpus/derived-manifest.json`. Preparation commands are setup, not experimental invocations. A
derived binary without a registered hash is not acceptable at execution clearance.

The pinned zlib 1.3.1 archive is verified by SHA-256 before use. Its two layouts (archive for
`E001-069`, flat source tree for `E001-102` and `E001-109`) and every extracted file are recorded in
`corpus/pinned-artifacts.json` and in the input manifest. The complete revision 1.3.1 manifest covers
**76 input configurations** and **3,048 filesystem entries**: 2,854 regular files, 5 symlinks and
189 directories, with 39,415,338 registered regular-file bytes. The 958-entry revision 1.2.0
manifest and the repaired manifest are different fixture definitions; the larger count alone is not
a completeness proof. Generated input bytes stay outside Git because every byte is verifiable from
the committed manifest.

**Confirmation units.** The 20 pilot specifications span all 10 families, so the remaining 180 are
an **UNSEEN-SPECIFICATION EXTENSION**, not a family-disjoint confirmation set. No family-disjoint
claim may be made from this population. A family-disjoint claim requires genuinely unseen families
or a separately frozen independent-runner evaluation, which is the only registered route to it. No
discovery, tuning or optimisation may use confirmation outcomes.

**Pilot selection.** The pilot is frozen as positions 1 and 11 of each family of 20: ids
`E001-001`…`E001-191` with family offsets 1 and 11. The frozen file records the observed
cost-stratum proportions of the full population against the pilot (light 65.5 % / 75 %, medium
31 % / 20 %, heavy 3.5 % / 5 %). The pilot is therefore reproducible but **is not a representative
estimate of full-population economics**; it is a gate, and the full-population estimate comes from
the full run. Pilot ids change only for a genuine specification defect, approved before execution and
recorded as a population amendment.

Other population rules, frozen:

* The population is **never conditioned on eligibility**, reuse, timing or outcome. Eligibility is
  measured after the freeze and reported per family.
* No specification is replaced, reordered or reclassified to obtain a favourable result. Change is
  allowed only through an approved defect repair, recorded before execution.
* Inputs are materialised only by the registered generators or from a pinned archive with a recorded
  SHA-256. No arbitrary downloaded shell script is executed.
* All commands run in a disposable sandbox copy. Destructive workloads stay inside it.

## 8. Measurement runner

`harness/runner.py` is the executable implementation, and its constants are registered in
`protocol.json`. Before any pilot, it freezes:

| Parameter | Registered value |
| --- | --- |
| Binary | production revision, build flags and SHA-256 recorded at run start; the tested binary is built from the pinned base, not from this branch |
| Host | CPU model and count, kernel, filesystem and mount options, runtime and tool versions, `TMPDIR` filesystem; recorded in `environment.json` |
| Clock | `CLOCK_MONOTONIC` per invocation; boundaries are arm invocation to process reap; resolution 1 ns, reported in µs |
| Trials | **10** independently initialised paired trials per workload and repetition count; **32** for short guard-profile controls whose timing noise warrants finer measurement. A decision needs exactly 10 complete trials |
| Randomisation | fixed seed `20261209`; per-trial arm order and workload order produced by a registered permutation algorithm (seeded Fisher–Yates) |
| Cache state | one empty cache root per trial and arm, created by the runner, retained across the repetitions of that arm, removed at the end of the trial; no cache is shared between arms or trials |
| Environment | kernel, machine, CPU model and count, filesystem and `TMPDIR` filesystem, runtime and tool versions, and the tested binary SHA-256 are recorded in an environment pin whose fingerprint is stored in every raw record |
| Clearance | one frozen entry point (`harness/experiment.py`) refuses unless an independently issued grant file names the scope, revision, exact reviewed commit and tree, every frozen artifact digest, the collected environment fingerprint, the tested binary digest, the workload set, the repetition set and exactly 10 trials. A pilot grant admits only the 20 pilot workloads at `N = 5`; an extension workload or another `N` is denied. A test-mode grant cannot activate the production adapter. The grant is authenticated by an Ed25519 signature against the reviewer public key pinned in `corpus/reviewer-key.json`; no environment variable supplies verification material. No grant is registered in revision 1.3.27 |
| Pre-state | the registered pristine input is restored from the committed manifest before **every** invocation, so repetition 2 of a mutating workload sees the same pre-state as repetition 1, while the arm's cache is retained across repetitions |
| Host gate | a fixed 1 MiB non-economic probe is measured before the schedule and after every trial; a drift above 10 % stops the run and retains the evidence |
| Persistence | every completed trial is appended and flushed to disk before the next trial starts; infrastructure faults, controls, host stability and an abort record are written separately |
| Timeouts | 300 s per invocation and 3600 s per workload-trial; a timeout is a retained outcome, not a retry |
| Retries | **none** for outcome-bearing failures; at most one re-attempt is allowed for a recorded host-level infrastructure fault (for example `ENOSPC`), and the failed attempt is retained |
| Estimator | per trial, `S_net` is the ratio of total measured costs; the reported estimate is the **median** over the 10 paired trials, with a 95 % interval from a paired bootstrap that resamples trials and recomputes the median on every resample (10 000 resamples, seed `20261209`). The interval is never widened towards the point estimate |
| Failures | every failure and incomplete record is retained; none is dropped, imputed or replaced |

A cumulative prefix of one 100-invocation sequence is used only where that is the estimand, which is
`N = 100`; every other `N` uses independently initialised sequences. The runner and these
parameters may not be switched after a result is seen. Any departure must be justified, frozen and
recorded as an amendment before execution. The runner refuses to run unless `protocol.json` records
the pilot clearance that authorises it.

**Guard-component measurement is unavailable in this revision.** The unchanged production CLI
exposes aggregate phase timings and, only when `TRACEJIT_PHASE_TIMING_PATH` is set, an aggregate
guard profile. It does not expose the nine protocol components. The adapter therefore refuses to
invent them: an economic controlled record requires an approved research-only instrumentation
procedure, and `protocol.json` registers none. The missing measurement is recorded as a blocking
prerequisite. A proposed procedure is a separate, reviewed research-only patch that reads the
production guard profile and maps each registered component to its own measured counter; it is
**not** authorised here, and no phase value may be relabelled as a protocol component.

## 9. Oracle, controls and pre-states

`harness/oracle.py` is the executable correctness gate. It compares, for every invocation:

* applicable stdout bytes by SHA-256, applicable stderr bytes by SHA-256 and exit status;
* file contents, deletions, directory entries, file types, symlink targets and relevant permission
  metadata;
* any other effectually observable output the applicable contract declares.

The comparison is exact. A required observation that cannot be read makes the result **unresolved**,
which is not a pass. Permission metadata is required on both sides: if the oracle observation or the
delivered observation lacks a required mode, owner or group field, the result is unresolved, not a
pass.

Mutating workloads must start every arm from equivalent relevant pre-states. Resetting only outputs
is inadequate. This explicitly covers `E001-031` (moving an existing input file), `E001-035`
(recursively deleting a directory), `E001-039` (changing file permissions), `E001-126` (modifying a
binary in place) and `E001-137` (removing a member from an archive): the harness restores the
registered pristine input before **every invocation** of every arm, and captures the pre-state after
that restore. The pre-state digest is stored on the invocation record. The intended engine cache is
kept across repetitions; only the working tree is restored.

The runner preserves the actual comparison result. It never rewrites an oracle state. A reused
delivery whose stored observation differs from the fresh reference is recorded as `incorrect_hit`
with `oracle=FAIL`, its exact mismatches and the original digests; a reused delivery with an
unresolved observation is retained as `harness_failure` with the reuse claim preserved. Both block
the economic sample instead of being discarded.

Controls are specified, not assumed:

Controls are registered separately from the 20 economic pilot specifications and use their own
synthetic fixture and cache roots. A control execution is never an economic sample.

* **`forced_hit_readonly`** — `sed -n '1,10p' lines.txt` must reuse on its second invocation, and the
  reused observation must equal the native reference. Arbitrary unchanged workloads are not required
  to reuse, because conservative refusal is legitimate.
* **`forced_hit_output`** — `sed 's/a/b/g' lines.txt > output.txt` must reuse on its second
  invocation, and the restored output must equal the native reference byte for byte and in metadata.
* **`forced_miss_read`** — after the first invocation, the registered observed dependency
  `lines.txt` is mutated. The second invocation must not reuse, and its output must equal a native run
  on the mutated input.
* **`forced_miss_output`** — the same dependency mutation for the output-producing command. A stale
  restored output is an incorrect hit; reuse must not survive.

The read-only control compares selected stdout. The output-producing control compares the content
digest of the registered destination file, because its stdout is redirected. Both validate the
original pre-mutation observation manifest. The original production `explain` record is retained,
bound to the cold execution id, and the verifier reconstructs the dependency set from it. If the
explanation is unavailable, the negative control stays unresolved and the pilot is INCOMPLETE.

Any incorrect hit, missing required oracle observation or unexplained contract discrepancy blocks
economic approval. Performance cannot compensate for a correctness failure. An independently
verified reuse with a failing observation is a correctness failure whatever the outcome label, and
a failed negative control has the same priority.

## 10. Competitor comparison

Native rerun is mandatory and is always reported. Firebuild is a conditional secondary comparison,
not a prerequisite. Before any competitor execution the harness freezes Firebuild's version,
configuration, observation contract, output verification, cache preparation, invocation scope,
supported-workload criteria and resource requirements. A Firebuild cache hit must pass the same
applicable oracle as TraceJIT.

Matched comparison only: same command, same input bytes, same output contract, same host pin.
Unsupported workloads are marked unsupported and are not scored. A comparison that changes the
workload, the output contract or the environment is reported as unmatched and excluded from the
comparison table. If Firebuild cannot be installed or run under the zero-spend constraint, the report
states **COMPETITOR UNAVAILABLE** and claims no superiority over it. No speed claim is made on
selected hits alone; comparison tables carry the full population, including misses and refusals.

## 11. Pilot gate and acceptance

No execution is authorised by this revision (§13). When clearance is given, the 20-workload pilot
runs at `N = 5` only. Amendment A-17, proposing pilot repetitions `(5, 10)`, is prepared for review
but not adopted (`AMENDMENT-A-17.md`). These conditions are mandatory and none of them itself grants
clearance:

1. All 20 registered pilot workloads are accounted for.
2. All required paired timing observations are present.
3. Zero incorrect hits and zero unresolved oracle disagreements.
4. 100 % of claimed reuses are independently verified under their applicable contract.
5. Genuine read-only and output-producing positive reuse controls pass.
6. Dependency-invalidating negative controls produce correct fresh execution or refusal.
7. Corrected full-pilot net speedup `S_net(N)` at `N = 5` is at least 1.00×.
8. The frozen host stability and timing validity criteria pass (a probe drift above 10 % makes the
   trial invalid and stops the run).
9. An independent verifier reconstructs every total and every oracle state from the stored original
   observations, the pre-state digests and the actual engine decisions.
10. No production, contract, admission or guard change was made, and spend is zero.

The pilot gate is evaluated by a **separate** pilot evidence object (`PilotEvidence`, 20 workloads,
`N = 5`, exactly 10 trials) and a separate evaluator (`decide_pilot`). It does not construct the
full-study evidence object and does not apply the full-study economic threshold. A complete, valid
pilot at `N = 5` therefore has a defined result.

There is **no minimum number of eligible workloads** beyond the positive controls: low eligibility is
one of the outcomes this experiment exists to expose. A pilot that fails any condition is reported as
**PILOT STOP** and the full run does not start.

After the pilot passes and an independent pilot evidence audit is complete, the 180 extension
specifications run under the frozen schedule. The full-population accounting includes the original
20 under that schedule, with pilot observations not double-counted.

## 12. Decision states

The decision is exactly one of these states, in priority order. The first state whose condition
holds is the decision:

| Priority | State | Condition |
| --- | --- | --- |
| 1 | **CORRECTNESS FAILURE** | any established incorrect hit |
| 2 | **INCOMPLETE** | missing required evidence, unresolved oracle results or unusable measurements |
| 3 | **PILOT STOP** | a valid pilot failing the frozen economic or positive-reuse gate |
| 4 | **ECONOMICALLY NEGATIVE** | a complete valid study establishing net slowdown at `N = 10`: the upper bound of the 95 % interval below 1.0× |
| 5 | **MARGINAL or INCONCLUSIVE** | results that do not establish the registered practical benefit and do not meet a stronger state |
| 6 | **VIABLE, GUARD HEADROOM INSUFFICIENT** | net benefit established, but the guard-specific ceiling fails its threshold |
| 7 | **SUPPORTS FURTHER RESEARCH** | net benefit and guard-specific headroom both clear their thresholds |

Thresholds, frozen:

* The primary practical-benefit threshold is **1.10× on `S_net` at `N = 10`**.
* An affirmative economic conclusion requires the **lower bound** of the 95 % measurement-uncertainty
  interval on `S_net(10)` to be at least 1.10× (inclusive). A strong negative conclusion requires the
  **upper bound** to fall below 1.0×. Intermediate results are MARGINAL or INCONCLUSIVE.
* The interval quantifies measurement uncertainty on the fixed corpus only. It is not a confidence
  statement about all real-world workloads.
* The guard-specific ceiling `Smax,guard` must independently support at least 1.10× improvement over
  current TraceJIT execution cost before guard-order research is justified. Net benefit alone is not
  enough; guard headroom alone is not enough either. Zero measured guard cost gives a ceiling of
  exactly 1.00×, which is reported as such and never as an undefined value.

`S_cond` is reported beside these but never decides. The decisive quantities are derived only from
the verifier's independently reconstructed evidence. A caller cannot supply an interval, a median, a
ceiling or a coverage flag. A positive result is permission to submit
another research proposal, not permission to implement optimisation. Neither outcome changes the
correctness contract, and neither outcome authorises production work.

## 13. Integrity and authorisation

* The corpus manifest, generators, input manifest, runner, accounting, oracle and decision modules
  are versioned and hashed; `protocol.json` records their SHA-256 values.
* Any edit after the freeze is a new revision that supersedes earlier measurements.
* No reused holdouts, no production promotion, no paid resources, no privileged infrastructure, no
  scheduled-workflow change, no force-push, no self-approval.
* No workload may run before the clearance sequence below is complete.

Execution-authorisation sequence, in order:

1. This revision passes an independent executable implementation review on the new head, with
   complete artifact hashes. It does **not** clear execution.
2. New clearance for a 20-workload pilot at `N = 5`.
3. Independent audit of the pilot evidence.
4. Only then, the remaining 180 extension specifications.

## 14. Threats to validity

Page cache is warm; absolute times are host-specific. One host, one kernel, one compiler build, one
operator. Two audited contracts only; other builds refuse. Ten trials per workload and repetition
count is a small sample; the interval reflects that. Recording overhead is measured on this build and
may change with any implementation change. `S_net` uses equal demand weights (`q_i = 1`) over a
synthetic-census population; an independently sourced demand distribution would change it, and none
is available before execution. `p_eligible` and both ceilings are host-, build- and
population-specific. The population is diverse by construction, not representative by demonstrated
sampling. The 180 extension specifications are not a family-disjoint confirmation set. Competitor availability
(Firebuild) may be absent; absence is reported, not imputed.

## 15. Amendments

**A-1 (2026-12-09, revision 1.1.0).** Preregistration review E001-B1 and E001-B2 corrected two
definitions before any execution. (a) The headline aggregate is the ratio of total costs over the
complete population, `S_net(N)`, with equal frozen demand weights. The earlier `S_w` gave every
ineligible workload zero weight, which contradicted the rule that refusals and ineligible workloads
stay in the headline accounting, and could report a passing aggregate when the population-wide
benefit fails. (b) The ceiling `Smax = 1 / (1 - p)` used recording overhead `p`, which has no
relation to eligible demand and could rise as overhead rose. It is replaced by two separate
ceilings: `Smax,eligible` from the baseline-time-weighted eligible share `p_eligible`, and
`Smax,guard` from the measured removable guard cost `G`.

**A-2 (2026-12-09, revision 1.2.0).** Preregistration review E001-B3 to E001-B12. (a) Cost is
cumulative measured wall-clock over a whole sequence, with component timings only explaining it, and
production cost separated from experiment-only oracle and measurement cost; repetition count is
distinguished from independent timing trial; break-even comes from measured cost, and an unobserved
one is reported NOT OBSERVED THROUGH 100. (b) Inputs are executable specifications frozen in
`corpus/generators.py` and `corpus/input-manifest.json`, with provenance in
`corpus/provenance.json`; the study is a synthetic census and does not claim public CI/build
coverage. (c) The remaining 180 are an unseen-specification extension, not a family-disjoint
confirmation set. (d) Pilot selection is frozen with its rationale and is not representative. (e)
Three baseline arms are separated per contract and the historical allocator-contract verifier
semantics are preserved. (f) The runner, seed, trials, timeouts, retries, estimator and uncertainty
procedure are frozen. (g) The oracle is executable and mutating workloads start from equivalent
pre-states; forced-hit and forced-miss controls are specified. (h) Missing tools and harness failures
are distinct from fallbacks and make the primary decision INCOMPLETE. (i) Competitor criteria are
frozen before any competitor run. (j) Seven decision states in priority order, a 95 % interval rule
and an independent guard-ceiling threshold replace the old support/refute text.

No measurement exists at any revision, so nothing is superseded. The population ids, families,
contracts, counts and repetition counts are unchanged.

**A-4 (2026-12-09, revision 1.3.1).** Review repairs. (a) E001-B3: sequence setup is measured by
its own span and is never taken from the first invocation's duration; sustained break-even replaces
the first local crossing; an integration test reconstructs exact arm totals from known invocation
durations. (b) E001-B4: manifest authoring and read-only execution preflight are separate modes;
preflight loads the committed manifests by fixed path and verifies bytes and all registered
metadata, including mode, owner, group and modification time; unexpected configurations and files
fail; the runner runs preflight before any experimental subprocess. The complete manifest covers 76
configurations and 3,048 filesystem entries. The command-map claim is limited to static mapping
validation. (c) E001-B7: a production-compatible adapter uses `run --json --contract … -- command
arg…`, preserves argument boundaries, separates command output from engine diagnostics, and keeps
separate native and controlled environments. The nine guard components are not exposed by the
unchanged CLI; no procedure is approved, so no component is fabricated and a reviewed research-only
instrumentation procedure is proposed separately. (d) E001-B8: an independently issued grant file
bound to the reviewed commit, tree, artifact digests, environment fingerprint, binary digest and
schedule replaces in-process registration; one frozen entry point constructs the environment,
preflight, sandbox, cache, schedule and adapter; trial evidence is persisted incrementally and an
abort record is retained; the 10 % host probe is enforced; infrastructure retries are implemented;
the filesystem lookup finds the containing mount. (e) E001-B9: the pristine input is restored before
every invocation, the actual oracle status and original digests are preserved, an incorrect hit is
recorded as such, and the four controls are concrete executable read-only, output-producing and
dependency-invalidating controls registered outside the economic pilot. (f) E001-B10: the evidence
stores stdout, stderr, tree and permission digests plus pre-state digests, so the verifier recomputes
correctness instead of trusting a claimed PASS; failed and incomplete trials are preserved and
excluded from the economic sample; the verifier returns a reconstructed decision. (g) E001-B12: the
medians are bootstrapped as medians; a separate pilot evidence and gate evaluator exists; evidence
is issued only by the verifier; the affirmative threshold is inclusive; zero guard cost gives 1.00;
break-even is sustained. No population id, family, contract, count, demand weight, pilot membership
or threshold changed. No measurement exists, so nothing is superseded.

**A-5 (2026-12-09, revision 1.3.2).** Bounded repair of the six remaining findings of the 1.3.1
review. (a) E001-B4.1: preflight now requires `--derived-build`; all six derived files must exist,
match their registered hashes and metadata, and the toolchain fingerprint and retained
`build-log.json` are checked. An absent derived output fails. (b) E001-B4.2: the runtime oracle
records the sandbox root as entry `.` and modification time metadata. Every repetition's restored
pre-state is compared, entry by entry including the root and modification times, with the
registered pristine input. Modification times are not part of delivered-output equality, because
new outputs legitimately carry new times. (c) E001-B7.1: each specification has a frozen argument
vector in `corpus/command-map.json` with an explicit `shell` flag; a shell is present only where
shell interpretation is registered, and no wrapper is added to a direct command. (d) E001-B7.2: a
fresh-reference procedure is registered per contract. Only `native` is implemented; the two
controlled contracts have no approved fresh reference and their workloads are refused. An
environment override is not a contract match. (e) E001-B7.3: explicit Always admission is
registered and labelled; results are not default TraceJIT performance. (f) E001-B7.4: a read-only
instrumentation proposal maps the requested components to the existing production phase interface;
no instrumentation is executed. (g) E001-B8.1: one stable absolute working directory per arm and
trial, restored in place before each invocation, with the cache outside it; an integration test
checks stable production identity inputs. (h) E001-B8.2: the grant is authenticated by a detached
HMAC-SHA256 signature over its canonical payload with a key held outside the repository; an
unauthenticated document is refused and the grant is checked at the execution boundary. (i)
E001-B8.3: the grant binds the exact ordered workload, repetition and schedule; caller-supplied
population, environment, contract and base environment substitutions are refused at the entry
point. (j) E001-B8.4: the run header is written once and never overwritten; every host probe and
attempted invocation is appended; infrastructure faults and experiment defects are distinguished;
the retry limit is enforced; partial observations are preserved. No population id, family,
contract, count, pilot membership, seed, trial count, repetition count or threshold changed. No
measurement exists, so nothing is superseded.

**A-6 (2026-12-09, revision 1.3.2, part two).** Bounded repair of B9, B10 and B12. (a) E001-B9.1:
the output-producing positive control registers `/bin/sh -c` explicitly, because the direct adapter
does not interpret a shell string, and restores the registered pre-state (with `output.txt` absent)
before its second invocation. (b) E001-B9.2: the forced-miss controls replace the first selected
input line, not an appended line. The pre-mutation and post-mutation native references are retained
and must differ. (c) E001-B9.3: controls compare the command's delivered bytes from the production
report, never the engine JSON report. (d) E001-B9.4: observed dependency paths are read from the
production record returned by the pinned CLI's `explain` subcommand; when the record does not name
them, the control records that and does not pass. (e) E001-B10.1: the verifier independently checks
that the embedded fresh reference of item i, trial t, index k equals the fresh-arm observation at
the same coordinate, including its manifest and pre-state digest. (f) E001-B10.2: every observation
stores a structured manifest and the original bytes are kept in a content-addressed blob store; the
verifier reconstructs the seven digests from the manifest before comparing them. (g) E001-B10.3:
every record is bound to the approved environment fingerprint, each invocation to its recorded arm
environment, and the arm order to the exact registered permutation. (h) E001-B10.4: control results
and host stability are reconstructed from their original observations and probe timings, not from
stored summaries. (i) E001-B12.1: an established incorrect hit is preserved even when the rest of
the evidence is malformed, and the final disposition stays CORRECTNESS FAILURE. (j) E001-B12.2: the
pilot gate consumes the reconstructed controls and host evidence. (k) E001-B12.3: `harness/reporting.py`
freezes one aggregation level per quantity (trial-level eligibility and conditional speedup, median
over trials, per-contract and per-family strata, sustained break-even only with every N) so no ratio
mixes levels. No population id, contract, count, seed, trial count, repetition count or threshold
changed. (l) The fourteen mandatory regression tests were added and pass. (m) The instrumentation
feasibility matrix (`INSTRUMENTATION-FEASIBILITY.md`) finds four of nine components unsupported
exactly; no instrumentation was executed and no amendment was applied. (n) Pinned-host preparation
is recorded in `PINNED-HOST-PREPARATION.md`; the materialised inputs could not be re-verified here.
No measurement exists, so nothing is superseded.

**A-7 (2026-12-09, revision 1.3.3).** Bounded repair of the fourteen outstanding findings of the
1.3.2 review. (a) E001-B7.1: shell selection is quote-aware; quoted literals never add a wrapper,
and only six explicit `sh -c` commands remain shell-interpreted. (b) E001-B7.2: both controlled
contracts register `audited-direct-repeat-v1`; the approved pin must name the audited build
identity, and the verifier requires fresh and native direct observations to agree. (c) E001-B7.4:
`INSTRUMENTATION-AMENDMENT.md` prepares the diagnostic-narrowing amendment for independent review;
it is not registered and not applied. (d) E001-B8.2: Ed25519 grant authentication against a pinned
reviewer public key replaces the operator-held HMAC key; the execution boundary requires an
authenticated `Grant` object and the test-only loader accepts only test-mode grants. (e) E001-B8.3:
the instrumentation digest is computed from the actual source, `PATH` comes from the approved pin,
and the signed schedule is the registered seeded permutation and repetition order. (f) E001-B8.4:
the stale retry reference is removed; every arm and attempt is persisted; malformed reports are
experiment defects; host-probe coverage is checked against the frozen schedule. (g) E001-B9.2: the
read-only control compares stdout and the output control compares the destination file content
digest. (h) E001-B9.4: the original production explanation is retained and reconstructed. (i)
E001-B10.2: production verification requires the original blob store and retained pre-state
manifests. (j) E001-B10.3: `verify_run_bundle` loads the grant, header, environment and schedule
together and refuses test-mode evidence. (k) E001-B10.4: controls are reconstructed against their
frozen `ControlSpec` definitions. (l) E001-B12.1: verified reuse with a failing observation and a
failed negative control both have correctness priority. (m) E001-B12.3: conditional speedup is the
registered arithmetic mean within a trial; break-even is reconstructed from raw evidence at every
registered N. No population id, contract, count, seed, trial count, repetition count or threshold
changed. No measurement exists, so nothing is superseded.

**A-15 (2026-12-10, revision 1.3.11).** Cross-file binding. (a) E001-B10.3: every original
contract attempt must match its embedded contract-reference attempt for execution mechanism,
original bytes and parsed report. A healthy raw attempt cannot coexist with a contradictory
embedded transition record. (b) E001-B7.4: a repeated baseline/instrumented attempt pair is
rejected, not only a repeated coordinate. Stage C is still open. No population, threshold, seed,
trial or repetition changed. No measurement exists.

**A-14 (2026-12-10, revision 1.3.10).** Contract integration repair. (a) E001-B8.4: every
contract attempt records `execution` separately from `invoked_contract`. The native separation
run is an engine invocation with a mandatory parsed production report. Direct references compare
process bytes to delivered output. (b) E001-B10.3: contract transitions bind the original run
report decision to the registered reuse outcome. (c) E001-B7.4: paired timing requires matching
correctness observations and unique coordinates. (d) The producer regression feeds generated
attempts through the reconciliation path. No population, threshold, seed, trial or repetition
changed. No measurement exists. Stage C remains open.

**A-13 (2026-12-10, revision 1.3.9).** Producer-first repair. (a) E001-B8.4: the actual
contract-reference producer keeps one typed observation/pre-state/process tuple, retains the
original reference process, emits ten unique attempts keyed by owning study, and separates the
owned study from the invoked contract. The verifier derives the expected attempt set from the
five registered checks. (b) E001-B10.3: native and fresh process streams must equal delivered
streams; contract native attempts are checked the same way. (c) E001-B9.4: the raw explanation
digest is mandatory, the retained environment is reconstructed first and contradictory digests
are rejected. (d) E001-B7.4: paired timing resolves both attempt identities, durations and
observations from retained evidence. (e) E001-B8.3: `harness.timing` is in the sealed inventory.
No population, threshold, seed, trial or repetition changed. No measurement exists.

**A-12 (2026-12-10, revision 1.3.8).** Bounded producer-verifier repair. (a) E001-B8.4:
contract-reference evaluation emits original process attempts and persists them before later
processing; trial, control and contract namespaces reconcile exact coordinates, phase
multiplicities, identities, bytes and cross-file records. (b) E001-B7.2: the reference contract
is read from one schema location; attempts bind cwd, cache and original process bytes. (c)
E001-B9.4: the production environment sequence is decoded; raw and canonical explanation
digests are separate; required identity fields are checked. (d) E001-B10.3: every successful
controlled invocation requires a parseable original production report. (e) E001-B7.4: paired
overhead binds a registered coordinate, attempt identities and observation digests. (f)
E001-B8.3: the dependency inventory is complete for the evidence path and sealed. (g)
E001-B12.1: early correctness uses only trial attempts that reconcile; all control identifiers
are preserved. No population, threshold, seed, trial or repetition changed. No measurement
exists.

**A-11 (2026-12-10, revision 1.3.7).** Bounded evidence-path repair. (a) E001-B8.4: trial,
control and contract-reference attempts reconcile in separate namespaces, each against its own
schedule and exact phases. (b) E001-B7.2: native separation records the native contract; run and
reference pre-states and environment maps are compared; only `TMPDIR` may change. (c) E001-B9.4:
the environment digest is reconstructed from the production key-value map and argv and cwd are
compared. (d) E001-B8.3: a frozen dependency inventory binds every instrumentation module. (e)
E001-B7.4: signed paired differences are retained and partial components are named. (f)
E001-B12.1: an observed incorrect reuse is established before missing explanation evidence. (g)
E001-B12.3: guard measurement is explicit and an aggregate guard ceiling is unavailable unless
every trial measured it. (h) One complete synthetic production-shaped bundle is accepted through
`verify_run_bundle` with a test-only pin and grant; duplicate attempts, control byte
contradictions and contract-reference contradictions are rejected. No population, threshold,
seed, trial or repetition changed. No measurement exists.

**A-10 (2026-12-10, revision 1.3.6).** Integrated evidence-path repair. (a) E001-B7.2: contract
reference checks retain actual working directory, cache identity, environment, contract and
independent pre-state evidence, and the verifier reconstructs the cross-transition relationships.
(b) E001-B7.4: the mapping uses actual PhaseTimings fields, reports guard recheck beside guard
validation without a nesting assumption, and reconstructs overhead from retained paired
observations. (c) E001-B8.3: provider identity binds the entry point, module source and imported
research dependency modules. (d) E001-B8.4: every arm carries an attempt identity; process and
delivered streams are separate; faults name the exact failed attempt; mandatory controls retain
attempts. (e) E001-B9.4: original explanation response bytes are retained and the production
StoredExecution `id`, `command` and identity are used. (f) E001-B10.3: the bundle reconstructs
engine decisions from the original production report and rejects contradictory attempts. (g)
E001-B10.4: the complete after-manifest must equal the actual pre-state and the output path must
be absent regardless of entry kind. (h) E001-B12.1: captured observations survive later
measurement failure and every control correctness identifier is preserved. (i) E001-B12.3:
guard-measurement availability and mandatory control or host failure reach admissibility.
No population, threshold, seed, trial or repetition changed. No measurement exists.

**A-9 (2026-12-10, revision 1.3.5).** Bounded correction of the eleven partly resolved or open
findings of the 1.3.4 review. (a) E001-B7.2: every controlled-contract transition uses one cache
identity and one working directory, and each check retains the original run and reference
observations, manifests and pre-state bytes for independent reconstruction. (b) E001-B7.4: nested
guard work is reported once in total and once as a subdivision, a missing counter is unavailable, a
measured zero is explicit, attribution larger than end-to-end cost is refused, and overhead is
reconstructed from paired observations. (c) E001-B8.2: test-mode isolation covers the production
subprocess invoker and runs before any control invocation. (d) E001-B8.3: the provider identity
binds the entry point and module source as well as the class and effective configuration. (e)
E001-B8.4: every attempt has a unique identity, and the verifier reconstructs each accepted
invocation from its observation attempt, timing, retry, diagnostics, failure and fault records. (f)
E001-B9.4: original cold-report and explanation bytes are retained and the execution id, command
and environment identity are compared; missing identity is unresolved. (g) E001-B10.2: every
required control pre-state manifest is checked against the blob store. (h) E001-B10.3: the bundle
rejects attempts outside the schedule, duplicate or contradictory attempts, timing, diagnostic,
failure and fault disagreements, and it reconstructs each contract-reference check from original
evidence. (i) E001-B10.4: the mutation before-manifest must equal the complete pristine pre-state,
unrelated entries must not change, and the exact registered byte transformation is recomputed from
retained bytes. (j) E001-B12.1: an established incorrect reuse is preserved across harness and
bundle failure paths. (k) E001-B12.3: per-N completeness includes admissibility and reconstructed
correctness. No population id, family, contract, count, seed, trial count, repetition count or
threshold changed. No measurement exists, so nothing is superseded.

**A-8 (2026-12-10, revision 1.3.4).** Bounded repair of the eleven open findings of the 1.3.3
review. (a) E001-B7.2: `harness/contract_reference.py` implements the five controlled-contract
checks (cold guarded, verified reuse, content deoptimisation, environment miss, native separation);
the approved pin must bind each contract to measured executable and runtime files; the verifier
compares fresh and native direct arms on semantically relevant fields, and the claim is limited to
audited empirical agreement. (b) E001-B7.4: the diagnostic-narrowing schema amendment is registered
for review, not applied; `harness/instrumentation.py` implements the exact available phase mapping,
overlap subtraction and A/B overhead treatment; an unmeasured guard ceiling leaves the decision
INCOMPLETE. (c) E001-B8.2: the Ed25519 verifier rejects small-order keys and R points and passes
the RFC 8032 vectors; a test-mode grant is rejected at the production adapter boundary. (d)
E001-B8.3: the instrumentation identity digests the exact class source and effective configuration;
the guard-profile subset is frozen exactly. (e) E001-B8.4: every process result is persisted at the
process boundary with original stdout, stderr and diagnostics bytes before parsing or timing; the
production verifier reconciles those attempts with accepted trials. (f) E001-B9.4: the retained
explanation must name the recorded cold execution, command and environment. (g) E001-B10.2:
original pre-state bytes are stored and verified for trials and controls. (h) E001-B10.3: the run
bundle verifier loads the committed population, approved pin and reviewed artifacts itself and
reconciles trial order, attempt records, fault log, final status and binary identity. (i) E001-B10.4:
the negative output control restores the pristine output-absent state before mutation; cold
correctness is checked against an independent native reference; exact mutation bytes are retained
and reconstructed. (j) E001-B12.1: correctness is reconstructed before a structural disposition;
only observed reuse of a failing result is a correctness failure, and other failed controls are a
pilot gate or incomplete result. (k) E001-B12.3: per-repetition measurements are separate from the
N=10 decision, so break-even can use the whole grid; the unbounded eligibility ceiling is explicit.
No population id, family, contract, count, seed, trial count, repetition count or threshold changed.
No measurement exists, so nothing is superseded.

**A-3 (2026-12-09, revision 1.3.0).** Implementation-completion revision authorised by the
implementation review. (a) E001-B3: the scalar native baseline is replaced by raw paired
invocation records; every total is computed from the strict-native and controlled records of the
same trial. (b) E001-B4: all command-to-fixture mappings are repaired and statically validated
against the frozen population and input manifest; complete input metadata is frozen; derived
toolchain fixtures are materialised through the frozen preparation recipes and their hashes, sizes,
source provenance and toolchain fingerprint are committed; the pinned zlib archive is verified by
SHA-256 and its layouts are recorded. Manifest creation and verification are separated, and
verification fails on discrepancies instead of regenerating expected hashes. (c) E001-B7: the
contract-matched fresh arm is implemented, and the mixed-contract policy is registered. (d) E001-B8:
the runner, environment pin, deterministic scheduler, timing collector and independent verifier are
complete. (e) E001-B9: complete observation capture, required-field validation and concrete
correctness controls are implemented; missing permission metadata is unresolved. (f) E001-B10:
exact registered coverage and the canonical outcome taxonomy are enforced; missing, duplicate and
unregistered records are rejected. (g) E001-B12: the decision takes one validated evidence object
built from raw records, with trial-level uncertainty; a caller-supplied interval is rejected. The
approval scope text in §7 is the reviewer-approved wording for this study only. No measurement
exists, so nothing is superseded. No population id, family, contract, count, demand weight or pilot
membership changed.

**A-18 (2026-12-15, revision 1.3.27).** Host-independent closure for state
`BLOCKED_ON_HOST_QUALIFICATION`. (a) One revision identifier `1.3.27` now agrees across
`protocol.json`, `harness/model.py::REVISION`, the grant and verifier checks and every document;
A-16's mismatch finding is closed. No scientific parameter changed. (b) Reviewer public-key
registration is prepared as reviewer-owned (`REVIEWER-KEY-REGISTRATION.md`); the operator must
not generate or hold a key, and `corpus/reviewer-key.json` stays `UNPINNED`. (c) The
guard-ceiling review (`GUARD-INSTRUMENTATION-REVIEW.md`) confirms the 1.10× threshold, that a
measured zero gives exactly 1.00×, and that an unmeasured guard cost gives INCOMPLETE;
`reporting.trial_row` now requires an explicit `guard_measured` flag and the verifier no longer
reads a missing flag as measured. (d) Amendment A-17 is prepared in full in `AMENDMENT-A-17.md`
for review and is not adopted; the registered pilot repetitions remain `(5,)`. (e) Input
preparation digests (`INPUT-PREPARATION.md`, `INPUT-PREPARATION-RECORD.json`) and competitor
availability (`COMPETITOR-AVAILABILITY.md`) are recorded. No execution occurred. Seal: resealed
for the changed sealed artifacts. No population id, family, contract, count, demand weight, pilot
membership, seed, trial count, repetition count, threshold or decision rule changed.

**A-17 (2026-12-15, revision 1.3.27, PREPARED FOR REVIEW — NOT ADOPTED).** Proposed extension of
the pilot repetition set from `(5,)` to `(5, 10)`. The full text is `AMENDMENT-A-17.md`. It is not
adopted: the registered pilot scope remains `N = 5` only, `harness/grant.py::PILOT_REPETITIONS`
stays `(5,)`, and `protocol.json` -> `pilot.repetitions` stays `5`. Adoption needs separate
approval.

**A-16 (2026-12-15, revision 1.3.26).** Readiness preparation. (a) E001-B10.3: the reviewed
artifact set a grant must name (`harness/grant.py::ARTIFACT_FILES`) now covers every harness and
corpus module the seal registers, including `harness/evidence.py` and `harness/reporting.py`, which
were sealed but unbound. A run produced by an edited evidence writer or reporting module can no
longer authenticate. (b) E001-B7.2: the controlled-contract reference procedure now executes the two
independent direct repeats this protocol registers (`audited-direct-repeat-v1`, `repeats: 2`), each
from the restored pre-state, retains both in the transition evidence, and the verifier rebuilds and
compares both with each other and with the controlled delivery. Before this revision the producer
ran one direct execution, so §2 and `protocol.json` were false. (c) New §16 names the host
specification, the reviewer key and the check for each, and states plainly that neither pin can be
set at zero cost here. (d) The status line now separates the document revision `1.3.26` from the
record revision `1.3.4` that a grant and every trial record must carry. Seal:
`contract_reference_sha256`, `grant_sha256`, `protocol_md_sha256`, `tests_sha256` and
`verifier_sha256` are resealed, and `pins` is registered in `protocol.json`. No population id,
family, contract, count, demand weight, pilot membership, seed, trial count, repetition count,
threshold or decision rule changed. No approval was issued, no workload ran and no measurement
exists.

## 16. Pins: the host and the reviewer key

A clearance grant can only name a pinned host, and it can only be authenticated by a pinned
reviewer key. The specification and the check for each are registered here. The values are not:
both artifacts stay `UNPINNED` (§16.3).

### 16.1 Host specification and how it is checked

Artifact: `corpus/approved-environment.json`, status `APPROVED`.

Required host fields (`harness/environment.py::REQUIRED_FIELDS`, mirrored in
`harness/experiment.py::REQUIRED_APPROVED_KEYS`): `kernel`, `machine`, `cpu_model`, `cpu_count`,
`filesystem` of the binary's containing mount, `tmpdir_filesystem`, `python_version`, `compiler`,
`tool_versions` for `gcc`, `ar`, `ld`, `make`, `python3`, `tar`, `gzip`, `xz`, `jq` and `node`, the
effective `path`, and `binary_sha256` for the tested binary built from pinned base `ed18578`.

Required identity fields (`REQUIRED_IDENTITY_KEYS`): `execution_runtime_identity`,
`runtime_identity_sha256`, `runtime_identity_algorithm` (`blake3`) and `host_fingerprint`.

Required builds: `contract_builds` with one complete entry for `allocator-entropy-v1` and one for
`compiler-runtime-v1`, each naming `build_id`, `executable_path`, `executable_sha256`,
`runtime_path` and `runtime_sha256`, with no `UNPINNED` value.

How the host pin is checked, in order:

1. `harness/environment.py::collect(binary)` measures the host and returns the pin and its
   fingerprint. `harness/experiment.py::verify_environment` compares every required field and every
   identity field with the approved pin and refuses on the first difference.
2. `harness/experiment.py::require_identity_evidence` recomputes the runtime identity digest and
   the host fingerprint from the recorded fields.
3. `harness/experiment.py::_require_contract_pins` re-hashes each named executable and runtime
   file, and refuses a missing file, a digest mismatch, or a `build_id` equal to the tested binary.
4. `harness/verifier.py::authenticate_run_bundle` requires status `APPROVED`, derives the
   environment fingerprint from the run header and re-checks the identity fields, the `PATH`, the
   host fingerprint and the binary digest against the approved pin, and requires the header to name
   the reviewed commit and tree.
5. `harness/verifier.py::_verify_contract_reference` requires every controlled-contract transition
   to carry the approved engine digest, the approved runtime identity and the approved `PATH`.

### 16.2 Reviewer key and how a reviewer verifies it

Artifact: `corpus/reviewer-key.json`, status `APPROVED`, `algorithm` `ed25519`, `key_id` and
`public_key` as 64 lowercase hex characters (32 bytes).

1. The reviewer generates the key pair offline. The secret key never enters this repository, this
   host or the execution environment.
2. The reviewer records `status: APPROVED`, a `key_id` and the public key.
   `harness/grant.py::load_verification_key` refuses any other status, any other algorithm and any
   key that is not 64 lowercase hex characters.
3. The grant is signed over the canonical payload of every `GRANT_KEYS` field except `signature`
   (`harness/grant.py::canonical_payload`, `signed_grant`). `harness/grant.py::_load` requires the
   grant `key_id` to equal the pinned `key_id`, verifies the detached Ed25519 signature with the
   pinned public key, and re-checks the study, record revision `1.3.27`, scope, workload order,
   repetition order, schedule digest, trial count and every frozen artifact digest.
4. `harness/signature.py` rejects small-order keys and small-order `R` points, and the RFC 8032
   vectors are checked. A second reviewer reproduces steps 2 and 3 from the pinned files.

The reviewer-owned registration procedure and checklist are in `REVIEWER-KEY-REGISTRATION.md`.
It prepares every step that belongs to the reviewer and none that belongs to the operator.

### 16.3 What cannot be pinned at zero cost, and what stays open

Plainly: **the host pin and the reviewer key pin cannot be set in this preparation step.**

* Host. The pin needs a tested binary built from the pinned base `ed18578` and two complete
  `contract_builds` entries naming audited allocator and compiler runtime files. No audited build
  exists on this host, the host has no Landlock, and the pinned zlib artifact and the materialised
  inputs are absent (`PINNED-HOST-PREPARATION.md`). Recording an unverified machine as `APPROVED`
  would turn a refusal into a false claim, so the pin is refused instead.
* Reviewer key. The key belongs to the independent reviewer. An operator who writes a public key
  into `corpus/reviewer-key.json` would be approving their own study, which §13 forbids. Only the
  reviewer can perform §16.2 step 2.

Both artifacts therefore stay `UNPINNED`, and every execution path refuses: `load_approved_environment`
raises before any trial, and `load_grant` raises without a pinned key.

The reviewer public-key registration is prepared as a reviewer-owned procedure in
`REVIEWER-KEY-REGISTRATION.md`; the operator must not generate or hold a key. That closes the
preparation finding; the value still stays `UNPINNED` until the independent reviewer records it.

**The only remaining open finding is the host pin, which is host-dependent.** Revision identifiers
are reconciled to `1.3.27` (A-18). Missing audited runtime builds and missing Landlock support
cannot be fixed by a host identity alone, and a cloud-container class is not the registered host
pin: substituting it would change the experimental design and introduce uncontrolled variation
between instances. The study state is therefore `BLOCKED_ON_HOST_QUALIFICATION`. No host approval,
execution grant or host-dependent check is claimed as done.
