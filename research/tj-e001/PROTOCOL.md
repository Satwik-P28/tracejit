# TJ-E001: eligibility-weighted reuse economics — preregistered protocol

Status: **frozen before any execution** (revision 1.0.0, 2026-12-09). This file, `population.json`,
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
verified reuse, weighted by admission eligibility, in full cost terms that include recording, failed
validation, refusal and restoration? Where is the break-even repetition count, and what is the
optimistic ceiling for further guard optimisation? What do matched competitor comparisons show where
observation contracts genuinely agree?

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

No field is estimated from another. Missing raw data is reported as missing, not inferred.

## 4. Net cost and repetition counts

Repetitions `N ∈ {1, 2, 5, 10, 100}` of the same command in one session on unchanged inputs. For
workload `i`:

```
C_native(N) = N * C_native
C_reuse(N)  = C_setup + C_record + C_native + (N - 1) * (C_hit)
C_hit       = C_hit_verify + C_restore + C_deliver
C_miss(N)   = C_setup + C_record + C_native + (N - 1) * (C_hit + C_miss_penalty)
C_refuse(N) = N * C_native + C_refusal
S_i(N)      = C_native(N) / C_measured(N)
```

`C_setup` is the one-off session cost (cold cache directory, engine start). A workload whose actual
outcome is a miss or a refusal is costed under `C_miss` or `C_refuse`, never removed. Misses and
refusals stay in every aggregate.

Aggregates:

```
S_uw(N) = mean_i S_i(N)                      (unweighted, reported alongside)
w_i     = eligible_i / sum_j eligible_j      (eligibility weights; 0 for ineligible)
S_w(N)  = sum_i w_i * S_i(N)                 (eligibility-weighted speedup)
```

`S_w` is the headline. `S_uw`, the eligible count, the reused count and the refusal share are
reported with it. An aggregate is never computed on selected hits alone.

## 5. Break-even and ceiling

Per workload, with `C_hit < C_native`:

```
N*_i = ceil( (C_setup + C_record + C_native - C_hit) / (C_native - C_hit) )
```

If `C_hit >= C_native` the workload has no break-even and is reported as such. The
eligibility-weighted break-even is the smallest `N` at which `S_w(N) >= 1.0`.

Optimistic ceiling, frozen convention:

```
p     = C_record / C_native        (measured recording overhead as a fraction of native cost)
Smax  = 1 / (1 - p)
```

`p` is measured, never assumed. `1 - p` is the largest fraction of native cost that any remaining
guard or observation work could remove, so `Smax` is an **upper bound on further guard
optimisation** on this host and workload set. It is optimistic by construction: it ignores restore
cost, verification cost, misses and refusals. It is **not** an authorisation to optimise guards, and
no result here may be quoted as an expected speedup.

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
2. The eligibility-weighted speedup of the pilot is below 1.0 at `N = 5`.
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
eligibility-weighted aggregate depends on the frozen family mix, which is representative by
construction only, not by sampling. Competitor availability (Firebuild) may be absent; absence is
reported, not imputed.

## 12. Amendments

None. The protocol is frozen at revision 1.0.0 before execution.

## 13. Decision rule

The study **supports** a later, separately reviewed guard-optimisation proposal only if all hold:
pilot gates pass; the full run reports a positive eligibility-weighted speedup at `N = 10` of at
least **1.10×**; the measured ceiling `Smax` leaves headroom above that 1.10×; no incorrect hit
exists; and every refusal and miss is retained in the accounting. The study **refutes** economic
viability if the eligibility-weighted speedup at `N = 10` is below 1.0 with misses and refusals
retained, or if the weighted break-even exceeds 10 repetitions for most eligible families. In both
cases the decision is recorded as a research record. Neither outcome changes the correctness
contract, and neither outcome authorises production work.
