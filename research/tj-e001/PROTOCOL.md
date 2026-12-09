# TJ-E001: eligibility-weighted reuse economics — preregistered protocol

Status: **preregistered, implementation complete, execution not cleared** (revision 1.3.0,
2026-12-09). This file, `protocol.json`, `population.json`, `README.md`, `corpus/` and `harness/`
are committed before the pilot runs. `STATE.md` records that no measurement has been taken.
Revision 1.3.0 completes the executable implementation required by review items E001-B3, E001-B4,
E001-B7, E001-B8, E001-B9, E001-B10 and E001-B12. It authorises no execution. A change of any
registered parameter is an amendment in §15; a measurement taken under an earlier amendment is
superseded and never edited.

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
| Execution | **not authorised.** Revision 1.3.0 must pass an independent executable implementation review on the new head with complete artifact hashes; then a 20-workload pilot at `N = 5` needs new clearance; then an independent pilot evidence audit; then the 180 extension specifications |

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
independent direct runs. TJ-E001 keeps every one of those checks. Where a contract-matched fresh arm
cannot be instantiated independently (for example, a runtime build for which no audited profile
exists), the exact audited equivalence procedure must be written into `harness/runner.py` before the
pilot and cited in the evidence; an unmatched native baseline is **never** substituted silently.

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
directory creation or attachment, contract preparation). `t_i,k` is the full wall-clock time of
invocation `k`, from the moment the arm is invoked to the moment its process is reaped, including
every cost actually incurred: cache creation, record write, lookup, guard validation, restoration,
fallback native execution, output delivery, contract preparation and persistent storage writes.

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
| `a_ns` | sequence-level cost `A_i` for this trial |
| `outcome` | one of the seven outcome classes in §6 |
| `eligible` | boolean. The engine can in principle reuse this workload at this pinned build: supported command and class `GUARDED` or `PROVEN`. Frozen from the contract and the classification, never from timing |
| `reused` | boolean. Engine decision `Reused` and delivery passed the oracle |
| `cache_create_ns`, `record_ns`, `lookup_ns`, `validate_ns`, `restore_ns`, `fallback_ns`, `deliver_ns`, `contract_prep_ns`, `storage_ns` | component timings, reported to explain `t_k_ns` |
| `guard_cost_ns` | the part of `validate_ns` that a sound design could remove (`G`) |
| `oracle` | oracle result for this execution, including unresolved observations |
| `experiment_cost_ns` | experiment-only oracle and measurement cost, **excluded** from `T_i` |
| `host_fingerprint`, `raw_sample_index` | provenance of the sample |
| `permission_metadata` | the required stdout, stderr, exit-status and entry permission fields; a missing field is invalid, never a default |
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
whose measured `T_i(N)` is no greater than `B_i(N)`. The population break-even is the smallest `N`
at which measured `S_net(N) >= 1.0`. If no break-even is observed by `N = 100`, the result is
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

Manifest creation and manifest verification are separate operations. `corpus/prepare.py prepare`
regenerates or materialises every input into a clean isolated directory. `corpus/prepare.py verify`
compares the actual bytes and relevant metadata with the committed expected manifest. Verification
**fails on any discrepancy** and never regenerates the expected hashes to accommodate one.

Every registered command has a frozen command-to-fixture mapping in `corpus/command-map.json`, and
`corpus/validate.py` statically checks all 200 mappings against `population.json` and
`corpus/input-manifest.json`. It confirms that every read exists in that specification's frozen
input, every path-like token is a declared read, write or literal argument, every write parent
exists or is declared created, every program is in the pinned toolchain and every derived recipe
resolves. No command is executed by this check.

The 21 derived-fixture specifications are materialised through the frozen recipes in
`corpus/generators.py` by `corpus/prepare.py build-derived`. The untimed preparation compiles
objects, an archive, a shared object and an executable from the frozen generated C sources. Their
hashes, sizes, source provenance and toolchain fingerprint are committed in
`corpus/derived-manifest.json`. Preparation commands are setup, not experimental invocations. A
derived binary without a registered hash is not acceptable at execution clearance.

The pinned zlib 1.3.1 archive is verified by SHA-256 before use. Its two layouts (archive for
`E001-069`, flat source tree for `E001-102` and `E001-109`) and every extracted file are recorded in
`corpus/pinned-artifacts.json` and in the input manifest. The 958 generated entries of revision
1.2.0 are replaced by the complete revision 1.3.0 manifest; generated input bytes stay outside Git
because every byte is verifiable from the committed manifest.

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
| Cache state | empty per trial; one cache root per trial and arm; no cache is shared between arms |
| Environment | kernel, machine, CPU model and count, filesystem and `TMPDIR` filesystem, runtime and tool versions, and the tested binary SHA-256 are recorded in an environment pin whose fingerprint is stored in every raw record |
| Clearance | a registered clearance grant names the scope, revision, workload set and repetition set. A pilot grant admits only the 20 pilot workloads at `N = 5`. An extension workload or `N = 100` under pilot clearance is denied. No grant is registered in revision 1.3.0 |
| Pre-state | the registered input tree is materialised, hashed, and restored from the manifest before each arm; relevant metadata is restored, not only outputs |
| Timeouts | 300 s per invocation and 3600 s per workload-trial; a timeout is a retained outcome, not a retry |
| Retries | **none** for outcome-bearing failures; at most one re-attempt is allowed for a recorded host-level infrastructure fault (for example `ENOSPC`), and the failed attempt is retained |
| Estimator | per trial, `S_net` is the ratio of total measured costs; the reported estimate is the median over the 10 paired trials, with a 95 % interval from a paired bootstrap over trials (10 000 resamples, seed `20261209`) |
| Failures | every failure and incomplete record is retained; none is dropped, imputed or replaced |

A cumulative prefix of one 100-invocation sequence is used only where that is the estimand, which is
`N = 100`; every other `N` uses independently initialised sequences. The runner and these
parameters may not be switched after a result is seen. Any departure must be justified, frozen and
recorded as an amendment before execution. The runner refuses to run unless `protocol.json` records
the pilot clearance that authorises it.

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
registered pre-state, including the affected input, before each fresh arm and before each reuse arm.

Controls are specified, not assumed:

* **Forced-hit controls** are known positive controls: a read-only command and an output-producing
  command that the engine can reuse under their contract. Arbitrary unchanged workloads are not
  required to reuse, because conservative refusal is legitimate.
* **Forced-miss controls** mutate a genuinely observed dependency in a way that makes reuse invalid;
  changing an irrelevant input does not satisfy the requirement.

Any incorrect hit, missing required oracle observation or unexplained contract discrepancy blocks
economic approval. Performance cannot compensate for a correctness failure.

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
runs at `N = 5` only. These conditions are mandatory and none of them itself grants clearance:

1. All 20 registered pilot workloads are accounted for.
2. All required paired timing observations are present.
3. Zero incorrect hits and zero unresolved oracle disagreements.
4. 100 % of claimed reuses are independently verified under their applicable contract.
5. Genuine read-only and output-producing positive reuse controls pass.
6. Dependency-invalidating negative controls produce correct fresh execution or refusal.
7. Corrected full-pilot net speedup `S_net(N)` at `N = 5` is at least 1.00×.
8. The frozen host stability and timing validity criteria pass (a native-arm drift above 10 % between
   arms makes the trial invalid).
9. An independent verifier reconstructs all totals from the original observations.
10. No production, contract, admission or guard change was made, and spend is zero.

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
  interval on `S_net(10)` to clear 1.10×. A strong negative conclusion requires the **upper bound** to
  fall below 1.0×. Intermediate results are MARGINAL or INCONCLUSIVE.
* The interval quantifies measurement uncertainty on the fixed corpus only. It is not a confidence
  statement about all real-world workloads.
* The guard-specific ceiling `Smax,guard` must independently support at least 1.10× improvement over
  current TraceJIT execution cost before guard-order research is justified. Net benefit alone is not
  enough; guard headroom alone is not enough either.

`S_cond` is reported beside these but never decides. A positive result is permission to submit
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

1. Revision 1.3.0 passes an independent executable implementation review on the new head, with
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
