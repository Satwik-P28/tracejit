# TraceJIT Phase 16 — report

Continuous autonomous mathematical discovery and certificate optimization, continued from
Phase 15. This report states what was built, what was measured, what was withdrawn, and
what remains blocked. `FORMAL_RESULTS_PHASE16.md` holds the mathematics; this document
holds the engineering and the accounting.

---

## 1. Verified repository state

Read from git at the start of the work, not from the Phase 15 report:

| ref | value | note |
| --- | --- | --- |
| `origin/main` | `abc3198` | **verified with `git ls-remote`**: the remote default branch never received the Phase 15 integration |
| local `main` | `30cb163` | the Phase 15 line advanced the *local* branch only; those 16 commits are still unpublished |
| `abc3198` | ancestor of `main` | pre-integration baseline, unchanged |
| `a36404f` | ancestor of `main` | Phase 14 |
| `4c9d9a3` | ancestor of `main` | Phase 15 publication |
| `a3d5291` | ancestor of `main` | state-regeneration commit — **recovered**: it is reachable, nothing needed to be re-created |
| `research/phase16-continuous-discovery` | branched from `30cb163`, pushed | all Phase 16 work is here; `18` commits ahead of `origin/main`, of which `2` are Phase 16 and `16` are the earlier unpublished line |

No force-push, no revert, no release, no repository-settings change, no push to `main`.
The push target is the explicit branch name; there is no helper that defaults to `main`.

**State was stale.** Committed `state/latest.json` recorded `"branch": "unknown"` and an
older commit because it was generated where git was unavailable. It has been regenerated
(§13) and now records the source commit and branch, with the self-reference problem handled
by recording the *evaluated* commit and leaving `state_generation_commit: null` plus a note.

---

## 2. Corrected mathematical results

Six corrections, all with executable checks, all labelled by evidence class. Summary of the
summary:

| # | defect | corrected statement | class |
| --- | --- | --- | --- |
| A | witness premise unsatisfiable | `X₁=(10,10,9,8)`, `X₂=(10,10,9,4)`, `k=2`, `Δ={0↦0,2↦5}`: same information, different new top-k | proved + bounded-exhaustive + bounded SMT |
| A′ | — | a witness exists **iff** `n > k+1` under the exact-boundary information | machine-checked (`n ≤ 4`) |
| B | conclusions about the wrong quantity | sound verifiers have **zero** false accepts; ambiguity costs false rejects (`0.125` here) | proved + bounded-exhaustive |
| C | non-reflexive closures | `A(C)=C∪desc(C)`, `T(t)={t}∪anc(t)`, `S=A(C)∩T(t)`; `T(t) ⊆ A(C)` is the completeness condition | proved + 4306 cases + bounded SMT |
| D | five metrics conflated | per-metric break-even; certificate wins comparisons (`1` vs `11`) and loses memory moves (`12` vs `0`) | measured |
| E | lattice scoped too widely | minimum **among input-closed sets** only; semantic counterexample exhibited; predecessor rules need zero-weight-cycle handling | proved + bounded-exhaustive |
| F | labels conflated reproduction with improvement | eight-status taxonomy; append-only corrections; historical labels never rewritten | implemented + audited |

The single most consequential correction is C: the Phase 15 procedure skipped the target in
`1432` of `4306` cases and accepted a corrupt target digest in every one of them.

---

## 3. Claims retained, narrowed or withdrawn

* **Retained.** Forward propagation is dominated by target-directed verification. `p/c`
  ordering is optimal under independence (now machine-checked too). The negative result on
  repairable exceptions stands.
* **Narrowed.** The 4.2× "improvement" is `1.128×` cold and `1.445×` warm against full
  recomputation — and `0.523×` / `0.670×` against lazy reverse verification. The claim is
  now per-baseline and per-regime, not global. The hierarchy advantage exists only in the
  trusted-snapshot regime. The lattice theorem applies to input-closed sets.
* **Withdrawn.** The false-accept lower bound. The Lemma A2 witness. The implication that
  cone-intersection verification is an improvement in general.

---

## 4. New research hypotheses

1. **A metadata probe is a gate, not evidence.** It can order sound observations and can
   justify abandoning validation; it can never complete a certificate. Testable: no policy
   that accepts on metadata alone can be sound under an invisible-change rate `ρ > 0`.
2. **The value of adaptivity is exactly the value of non-terminating observations.** Where
   observations terminate the decision, adaptivity is worth `0` (measured `8.9 × 10⁻¹⁶`);
   where they do not, it is worth the DP gap.
3. **Hierarchy pays only where trust or batching substitutes for reading.** A group root
   recomputed from members carries no information about them; the saving is bounded by
   `c_open / c_leaf` (no snapshot) or `β` (batched).
4. **Repair information is insufficient iff some dependency's value is unknown** — a sharp
   boundary (`n = k+1`), not a gradual one.
5. **Learned allocation will not outperform uniform sampling in a space smaller than the
   budget.** If the candidate space fits in the budget, every allocator enumerates it and
   the comparison measures tie-breaking (§10).

---

## 5. Implemented algorithms

| module | what it does |
| --- | --- |
| `tj_evolve/observation.py` | partial-observability validation: world model, sound/heuristic observation typing, `certificate_holds` gate, policies, **exact DP optimum** |
| `tj_evolve/guardorder.py` | exchange lemma check, exact ordering DP for any joint distribution, ratio-rule validation, correlated witness search, batching, two-stage equivalence |
| `tj_evolve/hierarchical.py` | certificate partitions, three soundness regimes, exhaustive optimum over set partitions for `m ≤ 6`, greedy |
| `tj_evolve/baselines16.py` | full recompute, target-directed, guarded, forward, lazy reverse, revision (oracle-assisted), cached session, shared batch |
| `tj_evolve/formal16.py` | executable statements of corrections A–F |
| `tj_evolve/smt.py` | Z3 checks: repair minimality, exchange lemma, closure soundness |
| `tj_evolve/tiers.py` | progressive search, tiers 0–6, behaviour dedup, negative memory, persisted lineage, restart |
| `tj_evolve/learn16.py` | nine allocators under equal budgets, staged at 100/1 000/10 000, paired bootstrap |
| `tj_evolve/evidence.py` | eight statuses, append-only correction log, historical-label audit |
| `tj_evolve/traces.py` | read-only adapter for `explain --json` / `run --json`, soundness table, corpus builder, shadow-mode refusal |
| `tj_evolve/intake.py` | proposal schema, reviewed states, plan generation, no execution of proposal text |
| `tj_evolve/notifications.py` | eight event types, thresholds, dedup, actionable payload |
| `tj_evolve/orchestrator.py` | atomic lease, fencing, heartbeat, reclamation, persisted breaker, real deadlines, cumulative budgets, skip log |

No new framework: every module is inside the existing `tj_evolve` package, the existing CLI
gained one subcommand (`phase16`), and the existing engine's own procedures are reused.

---

## 6. Strong baseline results

Cold / warm, sizes 8–128, changes 1–2, traversal charged:

| comparison | cold | warm |
| --- | --- | --- |
| cone intersection vs full recompute | `1.128×` | `1.445×` |
| cone intersection vs lazy reverse | `0.523×` | `0.670×` |
| target-directed vs full recompute | `0.750×` | — |

Regime analysis (134 regime cells): `guarded` wins `18`, loses `116`, and the closed-form
condition predicted the winner in `93.3%` of cells. Correctness was `42/42` for every
strategy — the comparison is about cost, not about being right.

Persistence dominates everything: a cached validated state is `1.20×` / `12.08×` / `4.53×`
cheaper than per-query recomputation on chain / layered / random-DAG families. Any
per-query ratio that ignores persistence overstates the value of validation itself.

**Attribution.** Baselines were written for this repository from the descriptions in
Adapton, self-adjusting computation, *Build Systems à la Carte* (Mokhov, Mitchell & Peyton
Jones, ICFP 2018), Salsa-style incremental validation, and certifying algorithms. They are
faithful to the *ideas*, not ports of the implementations; no third-party code or data is
included, so there is no licensing obligation, and no claim of bit-exact reproduction is
made. Primary-source verification was possible (network access); the absence of a
toolchain for the original implementations is a limitation, not permission to call these
"the" baselines.

---

## 7. Full cost accounting

Charged separately everywhere: state examinations, comparisons, memory moves, traversal,
index construction, retained bytes. The guard-order model charges each guard's cost and
multiplies by the survival probability of reaching it. Hierarchies charge construction,
per-change update, retained bytes and root validation. The top-k correction (§2-D) exists
because the Phase 15 numbers did not do this.

Scheduler accounting (cumulative, per day, persisted):
wall time, CPU time, evaluations, peak RSS, artifact bytes, retries — `state/compute_ledger.json`,
with `exhausted(profile)` consulted before dispatch so a workflow cannot spend past its budget.

---

## 8. Real workload findings

Campaign E built the Phase 16 binary (`cargo build --release -p tracejit-cli`, `1m50s`) and
ran 8 workloads × 2 repetitions through `tracejit run --admission auto --json`:

* **16 live records, 0 reuses, 0 guards compiled.** Decisions: `8` "measuring this command
  before deciding whether to cache", `6` "estimates that a trace cannot repay itself",
  `2` "no eligible cached execution matched the pre-execution identity".
* Every live record is classified `Unknown`, so no candidate is eligible and no guard is
  compiled. The engine **failed closed on every execution** — which is the correct
  behaviour and also the reason guard-level policy evidence cannot come from this
  environment yet.
* A probe with `--admission always` on `sha256sum` classifies `Nondeterministic`
  ("process read randomness via getrandom"), 54 dependencies, 71 reads, 0 unknown effects:
  the tracer works; the workload corpus is what is missing (a statically linked binary, or
  a classification of loader randomness, would produce cacheable, guarded executions).
* **28 recorded records** from earlier phases parse through the same adapter.

**No shadow-mode comparison was computed**, because the schema has no per-guard timing.
Rather than invent one, the adapter reports the missing fields and a proposed
instrumentation (`guards[].cost_ns`, `guards[].bytes_read`) for separate review. Synthetic
DAG operation counts are never presented as production acceleration.

---

## 9. Formal verification status

| statement | status | tool |
| --- | --- | --- |
| exchange lemma (identity + sign) | **machine-checked**: negation `unsat` over the reals | Z3 |
| closure soundness with target / without target | **machine-checked**: `unsat` / `sat` on a 3-node chain | Z3 |
| repair witness exists iff `n > k+1` | **machine-checked** for `n ≤ 4`, alphabet `< 4`, `|Δ| ≤ 2` | Z3 |
| 4306 closure cases | bounded-exhaustive | Python |
| predecessor witness rules | bounded-exhaustive, 3468 graphs | Python |
| Everything else | proof on paper, or measurement | — |

Lean 4 and Coq are **not available** in this environment; no Lean artifact is claimed.
`property-based testing` is present as the exact DP oracles used as independent checks
(every policy is evaluated by a second, independent walker).

---

## 10. Learning results

Staged comparison, 79-candidate parameter space, equal budgets, 9 allocators,
5/3/2 seeds:

| stage | budget/arm | winner | arms beating uniform | ratio-order headroom |
| --- | --- | --- | --- | --- |
| A | 100 | uniform | none | `3.69%` |
| B | 1 000 | uniform | none | `3.69%` |
| C | 10 000 | uniform | none | `3.69%` |

At Stage C: uniform finds the best candidate (`1.0398` of the DP optimum) in `1.7 s` CPU;
Thompson sampling finds a worse one (`1.0466`) in `11.2 s` CPU — a `6.5×` overhead for no
gain. Quality-diversity is the best non-uniform arm (`2.5` verified improvements vs `3.0`)
at lower CPU, which is a lead worth chasing, not a promotion.

**Decision: uniform sampling remains the default.** No arm's paired interval excluded zero
at any stage. This is a negative result and is kept: `learning.promoted = null`,
`beats_uniform = []`. It is also explainable — with a space smaller than the budget every
allocator enumerates it — which is hypothesis 5 in §4 and the reason the next experiment
should grow the *space* before the budget.

---

## 11. Persistent scheduler and workflow status

**Scheduler (repaired, tested).**

* lease acquisition is `open(O_CREAT|O_EXCL)` — atomic, not check-then-write;
* reclamation is an atomic `rename`, so exactly one contender wins;
* release requires the owner token; a stale owner cannot delete another's lease;
* fencing tokens are monotonic per task (`<task>.fencing`, verified across leases);
* heartbeat thread with TTL; crash recovery via expiry;
* circuit breaker persisted to `state/circuit_breaker.json` and honoured by a **fresh
  process** (verified);
* deadlines use `SIGALRM` and **interrupt** the task; on a non-main thread they degrade to
  advisory and the run is recorded as `timeout-advisory`, never as success;
* budgets are cumulative across cycles and days, in a persisted ledger;
* every skip is written to `state/skip_log.jsonl` with a reason.

Two coordinator processes on one root: exactly one acquires (verified). Two fresh
interpreter processes: the counter reaches `2` (state survives process exit).

**Workflows created** (`.github/workflows/`), all YAML-validated:

| file | trigger | purpose |
| --- | --- | --- |
| `research-coordinator.yml` | schedule `3-58/5 * * * *`, dispatch | decide whether anything should run, then run it in-process |
| `research-discovery.yml` | dispatch | bounded batch, `contents: read`, artifact only |
| `research-verify.yml` | dispatch | clean checkout, corrected-math checks, full Python suite |
| `research-synthesis-and-learning.yml` | dispatch | 30-min learning window, 180-min synthesis window, as separate jobs |
| `research-publish.yml` | dispatch | schema/provenance validation, then push compact state to `research-state` |
| `research-intake.yml` | schedule daily, dispatch | audit the proposal queue |
| `production-safety.yml` | PR/push/dispatch | `fmt`, `clippy -D warnings`, workspace tests, linux integration, smoke |

No workflow triggers another. `GITHUB_TOKEN` cannot create runs, and the design does not
depend on that accident: the coordinator runs eligible work itself under a hard timeout.
Candidate jobs hold no write permission, so a candidate cannot modify the repository.

**Not activated.** Scheduled workflows only run from the default branch. Enabling the
schedule is a repository-owner action; this branch is the PR that asks for it.

---

## 12. Workflow run URLs

**None can be produced from here.** This environment has no GitHub credentials beyond the
git remote: `cloud_git` exposes fetch/pull/push only, there is no token for the Actions API,
and no run has been triggered. Reporting an invented run URL would be worse than reporting
the gap. The six workflows are committed and validated; their first run URL is produced by
the repository owner when the PR is merged and the schedule is enabled.

---

## 13. Evidence publication status

* `research/evidence16/campaign_A.json … campaign_G.json` — written, content-addressed,
  digest recorded in `state/phase16.json`.
* `research/evidence16/notifications.json` — `1` emitted, `0` suppressed (the falsification
  of the Phase 15 lower bound cleared its threshold; nothing else did).
* `research/evolution/corrections/phase15_corrections.jsonl` — 8 append-only entries.
* `research/evolution/state/phase16.json` — supervisor state schema v2 with the eight
  required fields.
* Not published to a `research-state` branch: that happens in `research-publish.yml`, which
  needs a workflow run, which needs the merge.

`artifact_digest` in the supervisor state is the digest of the campaign summaries, so a
reader can tell whether the published state matches the evidence.

**Ledger consistency.** The Phase 15 report's "hundreds of evaluations" and the two
committed bundles were never the same quantity, and the committed `ledger/` directory holds
only its README (the SQLite file is git-ignored). Phase 16 reports four separate numbers —
`evaluations_total = 211 532`, `candidate_identities_enumerated = 111`,
`tier_attempts = 149`, `unique_semantic = 17` — instead of one, and states that screenings
are *not* individually retained.

---

## 14. Security audit

Unchanged and re-verified:

* no Rust source touched; `cargo fmt --check`, `cargo clippy -D warnings`,
  `cargo test --workspace` all pass (`EXIT=0`), so the production surface is byte-identical;
* `tracejit` re-executed live: every run refused reuse (`fail-closed`), `0` unsound accepts;
* acceptance path unchanged: `certificate_holds` requires content-sound evidence, and the
  learned policy can only *order* observations;
* candidate code never runs in a privileged job; `research-publish.yml` has no candidate
  execution step at all;
* proposal text is data: `intake` rejects `command`/`script`/`code` fields outright rather
  than sanitising them, and acceptance requires a named reviewer that is not the author;
* no secrets in the diff; no new dependency in any shipped crate; the research tree gained
  `z3-solver` and `pyyaml`, which are test-time only and never imported by production code.

---

## 15. Remaining blockers

1. **Per-guard timing is absent from the JSON schema**, so no shadow-mode cost comparison on
   real traces is possible. Instrumentation is specified, not applied (it is a production
   schema change and needs its own review).
2. **No cacheable workload in this environment.** Every available utility classifies
   `Unknown` or `Nondeterministic`, so guard-level evidence cannot be produced here. A
   static binary would fix it.
3. **No GitHub Actions execution.** No token for the API; workflow runs and PR creation are
   owner steps. The local equivalents were run instead (`campaign G`).
4. **No Lean 4 / Coq.** All machine checking is bounded SMT.
5. **No independent runner.** `improvements_reproduced = 0`; nothing was promoted.
6. **`main` still contains the Phase 15 fast-forward commit.** Undoing that is a history
   rewrite and is not authorized; this phase only guarantees it does not happen again.

---

## 16. Reproduction commands

```bash
# Rust gates (production unchanged; run them anyway)
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features -- -D warnings
cargo test --workspace
cargo test -p tracejit-cli --test linux_integration -- --nocapture

# Phase 16
cd research/evolution
python3 -m unittest tests.test_phase16 -v          # 44 tests
python3 -m unittest discover -s tests -b           # 89 tests, whole suite
python3 campaigns16.py --campaign A                # corrections + SMT
python3 campaigns16.py --campaign B                # baselines
python3 campaigns16.py --campaign C                # ordering + partial observability
python3 campaigns16.py --campaign D                # hierarchies
python3 campaigns16.py --campaign all --binary ../../target/release/tracejit
python3 tj_evolve/cli.py --root . --json run --profile local-research --cycles 1

# Intake round trip
python3 - <<'PY'
import sys; sys.path.insert(0, ".")
from pathlib import Path
from tj_evolve import intake
box = intake.Intake(Path("."))
print(box.audit(), box.plans())
PY
```

---

## 17. Commits and PR

| commit | contents |
| --- | --- |
| `cba7224` | Phase 16 engine, six corrections, six research workflows, production-safety workflow, 45 new tests, `FORMAL_RESULTS_PHASE16.md`, this report |
| the commit immediately after `cba7224` on this branch | evidence regeneration: `research/evidence16/*.json`, `state/phase16.json`, `state/latest.json` — generated *from* `cba7224`, which is why `source_commit` names it |

The state commit cannot name itself: `source_commit` is the commit whose content was
evaluated, `state_generation_commit` is `null` and a note explains that the publication
commit is the one containing the file.

Branch pushed: `research/phase16-continuous-discovery`.

PR: **not opened** — no GitHub API credential exists in this environment, so the pull
request itself is the owner's click. GitHub's own push response supplies the URL:

```
https://github.com/Satwik-P28/tracejit/pull/new/research/phase16-continuous-discovery
```

**Read this before merging.** The branch is `18` commits ahead of `origin/main` (`abc3198`):
`2` are Phase 16, and `16` are the Phase 10–15 line that was fast-forwarded into *local*
`main` only and never reached the remote. Merging therefore publishes both, which is a
release decision and is not made here. If only Phase 16 content is wanted on top of
`abc3198`, it must be re-based onto `abc3198` first; that is a conflict-resolving history
operation and is explicitly not done without authorization. Enabling the workflow schedules
and setting the Actions minute budget are also owner steps.

---

## 18. Recommended next research direction

**Instrument, then re-ask question §4.1 on real traces.** The mathematics now says the only
sound role for a cheap signal is ordering and abandonment. That is a claim about cost, and
cost on real workloads is the one thing this environment cannot measure: 16 live executions
produced 0 cacheable candidates and 0 guards. Adding `guards[].cost_ns` and
`guards[].bytes_read` (already bracketed by existing profiling scopes) converts the whole
Phase 16 corpus from synthetic to real, and the metadata-gate advantage (`up to 1.41×` in
the model) becomes falsifiable in the way that matters.

Second: **grow the candidate space, not the budget.** Three stages of 100/1 000/10 000
evaluations over 79 candidates all produced the same negative answer because the budget
exceeded the space after one sweep. The honest next experiment is a space of
`10³–10⁴` behaviours with a fixed budget, which is where an allocator can have value.

---

## 19. Machine-readable supervisor state

`research/evolution/state/phase16.json`:

```json
{
  "schema_version": 2,
  "source_commit": "cba722404cfe6354b861f2dc28c589d1db66f20a",
  "workflow_commit": null,
  "state_generation_commit": null,
  "workflow_run_id": null,
  "artifact_digest": "35141ffc69911bd41f840d327c49260858ad3aeb364fba6aa839164d6d6a68c7",
  "last_successful_execution": {"campaigns": ["A","B","C","D","E","F","G"]},
  "last_successful_publication": null,
  "last_independent_reproduction": null,
  "candidates": {
    "evaluations_total": 211532,
    "candidate_identities_enumerated": 111,
    "tier_attempts": 149,
    "unique_semantic": 17,
    "fully_verified": 0,
    "improvements_reproduced": 0
  },
  "learning": {"promoted": null, "decision": "uniform sampling remains the default"}
}
```

`last_successful_publication` and `last_independent_reproduction` are `null` on purpose:
nothing has been published by the publishing workflow, and no independent runner has
reproduced a claim.
