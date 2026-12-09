# TJ-E001: eligibility-weighted reuse economics — preregistered protocol

Status: **frozen before any execution** (revision 1.1.0, 2026-12-09). This file, `population.json`,
`protocol.json` and `README.md` are committed before the pilot runs. `STATE.md` records that no
measurement has been taken. If a parameter must change, an amendment is appended to §12 with the
reason, and every measurement taken under the earlier parameter is superseded, never edited.

| | |
| --- | --- |
| Study | TJ-E001, eligibility-weighted reuse economics |
| Issue | `Satwik-P28/tracejit#76` (research priority: measure eligibility-weighted net benefit before guard-order search) |
| Pinned base | `main` `ed18578deda93217b4bb9794b97a0a903f4eb31a`, tree `6b727a6e0b6577014e3131ad05be93edac49f269` (merge of PR #82, TJ-Q002 INCOMPLETE record) |
| Branch | `research/tj-e001-eligibility-weighted-economics` |
| Unit of work | `research/tj-e001/` only |
| Production Rust source | **not modified**. No admission rule, guard, contract or optimisation is changed |
| Historical evidence | read only. Nothing under `research/economics/…`, `research/tj-r001/`, `research/tj-q001/` or `research/tj-q002/` is edited |
| Resources | local host only. No paid compute, no privileged infrastructure, no new dependency, no scheduled-workflow change |
| Budget | pilot cap 20 workloads. Full run only after the pilot gate in §9 passes |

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

## 2. Execution contracts

Three contracts are kept separate. A contract is a declared, frozen execution environment, not an
outcome. Each workload is assigned **one** applicable contract at freeze time from its declared
inputs and runtime (see §7). The assignment is never made from observed eligibility, reuse or timing.

| Contract id | Meaning | Typical workloads |
| --- | --- | --- |
| `native` | strict native execution: no environment adaptation, no allocator or compiler pinning, no engine contract | text, compression, packaging, hash, file metadata, make drivers |
| `allocator-entropy-v1` | audited engine contract that pins allocator and entropy inputs for managed runtimes | CPython and Node workloads |
| `compiler-runtime-v1` | audited engine contract for the GCC/glibc runtime pair of the pinned compiler | C compile, link and binary-rewrite workloads |

Rule: **a claimed hit is verified only against a fresh execution under its own applicable
contract.** A comparison across contracts is never a match. Native execution is always measured as
the baseline, under the same input bytes and the same host.

## 3. Recorded quantities

Each execution record carries, per workload and repetition:

| Field | Definition |
| --- | --- |
| `native_s` | wall-clock time of the fresh native execution on the same inputs |
| `eligible` | boolean. The engine can in principle reuse this workload at this pinned build: the command is supported and its class is `GUARDED` or `PROVEN` |
| `reused` | boolean. The engine's own decision was `Reused` and the delivery passed the oracle |
| `recording_s` | cost of the first execution beyond native: tracing, hashing, record write |
| `hit_verify_s` | guard validation cost per reuse attempt |
| `restore_s` | restoration or delivery cost per reuse (materialising outputs) |
| `miss_s` | total cost of an attempted reuse that failed validation and fell back to native |
| `refusal_s` | cost of an execution that was refused before any reuse attempt |
| `end_to_end_s` | measured wall clock from invocation to process exit, including all of the above |
| `raw_samples` | every raw sample, with order, host fingerprint and timestamp |
| `oracle` | exact output oracle result for that execution |
| `demand_weight` | `q_i`, frozen before execution; `1` for every workload (equal demand, primary estimand) |

No field is estimated from another. Missing raw data is reported as missing, not inferred.

## 4. Net cost and repetition counts

Repetitions `N ∈ {1, 2, 5, 10, 100}` of the same command in one session on unchanged inputs. For
workload `i`:

```
C_native(N) = N * C_native_i
C_reuse(N)  = C_setup + C_record + C_native_i + (N - 1) * C_hit
C_hit       = C_hit_verify + C_restore + C_deliver
C_miss(N)   = C_setup + C_record + C_native_i + (N - 1) * (C_hit + C_miss_penalty)
C_refuse(N) = N * C_native_i + C_refusal

B_i(N) = C_native(N)          (baseline: total cost of N fresh native executions)
T_i(N) = observed total TraceJIT cost (reuse, miss, refusal or ineligible; never removed)
S_i(N) = B_i(N) / T_i(N)      (per-workload speedup, diagnostic only)
```

`C_setup` is the one-off session cost (cold cache directory, engine start). A workload whose actual
outcome is a miss or a refusal is costed under `C_miss` or `C_refuse`, never removed. Misses and
refusals stay in every aggregate.

Aggregate (headline), a ratio of total costs over the **complete** registered population:

```
q_i      = demand weight, frozen before execution; q_i = 1 for every workload (equal demand)
S_net(N) = sum_i q_i * B_i(N) / sum_i q_i * T_i(N)
```

`S_net` is the headline. Every workload has `q_i = 1` and appears in both sums, so an ineligible,
refused or missed workload keeps full weight. Eligibility is measured and reported, but it does not
scale or mask a workload's cost. Example: with equal baseline costs, 20 of 200 workloads eligible
at 10× and no added cost on the other 180 gives `S_net = 200 / (180 + 20 / 10) ≈ 1.099`, not 10.0×.

Secondary diagnostic, reported but not controlling:

```
S_cond(N) = mean over i with e_i = 1 of S_i(N)      (conditional performance)
```

`S_cond` describes the eligible subset only. It is labelled "conditional performance", is never used
for the economic decision, and is never reported without the eligible share of workloads and of
baseline cost. No aggregate is ever computed on selected hits alone.

## 5. Break-even and ceiling

Per workload, with `C_hit < C_native`:

```
N*_i = ceil( (C_setup + C_record + C_native - C_hit) / (C_native - C_hit) )
```

If `C_hit >= C_native_i` the workload has no break-even and is reported as such. The population
break-even is the smallest `N` at which `S_net(N) >= 1.0`, reported beside each `N*_i`.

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
the unchanged correctness contract (validation and observation work that could be avoided, measured,
never assumed). Then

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

## 6. Refusals, misses and negative results

Every execution is classified as one of: `verified_hit`, `miss`, `refused`, `ineligible`,
`missing_tool`, `harness_failure`. The refusal reason is recorded from a frozen taxonomy
(unsupported class, unknown syscall, nondeterminism, contract mismatch, tool absent, admission
rejected, other with text). Every refusal, miss, missing tool and negative result is preserved in
the raw evidence and in the report. No workload is dropped after outcomes are seen. A workload that
loses money is a result, not an exclusion.

## 7. Population

The population is `population.json`: exactly **200** distinct safe command/workload instances in
**10** disjoint families of 20, fixed before any execution. Rules:

* Families are the holdout unit. Confirmation units are family-level, and no family is split between
  discovery and confirmation in a way that reuses a holdout.
* Stratified by family and by cost class (light, medium, heavy); 2 pilot workloads per family, 20 in
  total, marked `"pilot": true` and frozen before the pilot runs.
* Inputs are pinned: deterministic generated corpora with a recorded seed, or a pinned upstream
  archive with a SHA-256. No arbitrary downloaded shell script is executed.
* The population is **never conditioned on eligibility**, reuse, timing or outcome. Eligibility is
  measured after the freeze and reported per family.
* All commands run in a disposable sandbox copy. Destructive workloads stay inside it.

## 8. Competitor comparison

Matched comparison only: native rerun and Firebuild, on workloads where both observation contracts
genuinely agree (same command, same input bytes, same output contract, same host pin). Unsupported
workloads are marked unsupported and are not scored. A comparison that changes the workload, the
output contract or the environment is reported as unmatched and excluded from the comparison table.
No speed claim is made on selected hits alone; comparison tables carry the full population,
including misses and refusals.

## 9. Pilot gate

The 20-workload pilot runs first, in one session, with 5 repetitions per workload. Stop and report
without a full run if any of these holds:

1. No workload reaches a verified hit under its contract.
2. The full-population net speedup `S_net(N)` of the pilot is below 1.0 at `N = 5`.
3. Any incorrect hit, or any oracle disagreement that cannot be explained without a code change.
4. Host instability that makes paired timing unusable (for example, a load average that changes the
   native baseline by more than 10 % between arms).

Only a pilot that passes all four gates may proceed to the full 200-workload run.

## 10. Integrity

* Exact output oracle: stdout bytes with SHA-256, stderr, exit status, destination presence, mode and
  content, workspace entry set, parent mode. The delivered observation is bound to the recorded one.
* Forced-hit and forced-miss controls are included in every run: a workload with unchanged inputs
  must be reusable, and a workload with changed inputs must not be a verified hit.
* The corpus manifest is versioned and hashed; `protocol.json` records the manifest and protocol
  hashes. Any edit after the freeze is a new revision that supersedes earlier measurements.
* No reused holdouts, no production promotion, no paid resources, no privileged infrastructure, no
  scheduled-workflow change, no force-push, no self-approval.

## 11. Threats to validity

Page cache is warm; absolute times are host-specific. One host, one kernel, one compiler build. Two
audited contracts only; other builds refuse. Small samples per workload at high `N`. Recording
overhead is measured on this build and may change with any implementation change. The
`S_net` aggregate uses equal demand weights (`q_i = 1`) over the frozen population; an independently
sourced demand distribution would change it, and none is available before execution. `p_eligible`
and both ceilings are host-, build- and population-specific, and the population is representative by
construction only, not by sampling. Competitor availability (Firebuild) may be absent; absence is
reported, not imputed.

## 12. Amendments

**A-1 (2026-12-09, revision 1.1.0).** Preregistration review E001-B1 and E001-B2 corrected two
definitions before any execution. (a) The headline aggregate is now the ratio of total costs over
the complete population, `S_net(N)`, with equal frozen demand weights. The earlier `S_w` gave every
ineligible workload zero weight, which contradicted the rule that refusals and ineligible workloads
stay in the headline accounting, and could report a passing aggregate when the population-wide
benefit fails. (b) The ceiling `Smax = 1 / (1 - p)` used recording overhead `p`, which has no
relation to eligible demand and could rise as overhead rose. It is replaced by two separate
ceilings: `Smax,eligible` from the baseline-time-weighted eligible share `p_eligible`, and
`Smax,guard` from the measured removable guard cost `G`. No measurement existed at either
revision, so nothing is superseded; the population, contracts and counts are unchanged.

The protocol is frozen at revision 1.1.0 before execution.

## 13. Decision rule

The study **supports** a later, separately reviewed guard-optimisation proposal only if all hold:
pilot gates pass; the full run reports a full-population net speedup `S_net(N)` at `N = 10` of at
least **1.10×**; `Smax,eligible` is above that 1.10×, so the result is not already at the inherent
ceiling; `Smax,guard` is reported separately and is large enough to be worth a later review; no
incorrect hit exists; and every refusal and miss is retained in the accounting. The study
**refutes** economic viability if `S_net(N)` at `N = 10` is below 1.0 with misses and refusals
retained, or if the population break-even exceeds 10 repetitions for most families. `S_cond` is
reported beside these but never decides. In both cases the decision is recorded as a research
record. Neither outcome changes the correctness contract, and neither outcome authorises production
work.
