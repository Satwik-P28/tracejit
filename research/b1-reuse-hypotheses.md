# B1 — reuse hypotheses beyond ordinary caching

| field | value |
| --- | --- |
| worker | B1, Algorithm Discovery Scientist |
| repo | `Satwik-P28/tracejit` |
| branch | `research/b1-reuse-hypotheses` |
| base commit | `ed18578deda93217b4bb9794b97a0a903f4eb31a` (`origin/main`, 2026-12-13) |
| status | analysis only. No product code changed, no implementation, no measurement run |
| spend | zero |
| deliverable | this file |

## 0. Finding

Ordinary whole-command reuse with exact-key lookup and full-hash guards **does not** capture two
available gains, and one of them is large enough to matter.

1. **The lookup key is over-specified relative to the guard set.** Environment values, working
   directory, executable content and runtime identity are hashed into the key *and* compared exactly
   by a guard. Key equality is therefore a sufficient but not a necessary condition for a sound
   reuse. Every invocation whose key differs only in those components is a certain miss today
   (a full cold trace), although the recorded guards would have accepted it. Evidence that this
   population exists: a committed explain dump carries 48 `EnvironmentValue` guards, including
   `CURSOR_REQUEST_ID` with a UUID value — a variable that changes per request and that no traced
   workload reads.
2. **The restore path always re-materializes.** A hit that lands on a destination which already
   equals the recorded post-state re-writes the same bytes and pays the durability barriers again.
   For the measured 2.8 MB file-output row that is 10.0 ms of a 22.5 ms hit.

What ordinary caching *does* already capture, and what I therefore do not propose to change:
the admission threshold, the admission deopt term, candidate retention, and the validated-replay
floor. Section 6 records the candidates whose models reject them.

## 1. Question and method

**Question.** Is there a caching or compilation strategy beyond ordinary caching that has a real
analytical advantage on tracejit's workload, and where does it break?

Method: (a) read the admission, cache-key, dependency and restoration code at the base commit;
(b) read the performance notes and the competitive evidence audit; (c) for each candidate, write the
cost model first, then the break-even condition, then the regime where it loses;
(d) reject any candidate whose model fails before it reaches an experiment.

No claim here rests on model agreement alone. Each numeric input is a measurement in this
repository, cited with its file; each structural claim is a source reference at the base commit; the
one theorem is checked by a reproducible calculation (Appendix A) and stated with its proof.

### Files read, with their digests at the base commit

| file | sha256 |
| --- | --- |
| `crates/tracejit-core/src/lib.rs` | `8e7a82ef0fab824411bddc67cd4f7a29dd221760e37dce9c312fc34ecd9522b4` |
| `crates/tracejit-guards/src/lib.rs` | `eb253ed09a4f33728894c0933f8ee0df329fd1d8ea91111386f14c6bd85661a5` |
| `crates/tracejit-cache/src/lib.rs` | `31f8fe4a6edd587274f5b5905f683bc93bb8e1c6729086e4170ff71ce3889c57` |
| `crates/tracejit-core/src/admission_research.rs` | `646e8d4c79e6c15907a1bb723c4e9fbac08ce6672e59b28ebc7b6642e5fc2937` |
| `docs/ECONOMIC_ADMISSION.md` | `ee452f589ee32cd8a81587c60d9cf49bb28033d40a1d1237a170dd8fb76debf4` |
| `docs/HIT_OVERHEAD_PROFILE.md` | `e122fc838ab633c28aa66689c56de8195aede2a34fb03f109124cf439c36c7d2` |
| `docs/VALIDATED_REPLAY_PERFORMANCE.md` | `d108e2391bda258542f023632bfd8f6aa8b479f9a7c616f3e9d96c264e396988` |
| `docs/PHASE_W_REPORT.md` | `efd3cecc9473654994d0a5156b3e47df3422a67d0a4fb8ad174822faf584632e` |

## 2. What the mechanism does today

### 2.1 The key

`PreparedExecution::lookup_key` (`core:1652`) hashes, in order: the executable content hash, every
argv element, the canonical working directory, every inherited environment entry (supervisor-only
knobs are removed first, `core:1598`), the canonical JSON of `RuntimeIdentity`, and the contract id.
`RuntimeIdentity` carries os, architecture, kernel release and version, hostname, domain name,
uid/euid/gid/egid, four inherited rlimit pairs and the stdin content identity.

### 2.2 The lookup and the acceptance test

`Cache::find_candidates` (`cache:601`) returns `record_json` rows for **exact key equality**, newest
first, limited to `DEFAULT_MAX_CANDIDATES_PER_IDENTITY = 8` (`cache:188`). The candidate loop
(`core:420`) decodes each record, refuses a record whose contract differs, refuses an ineligible
classification, then runs **one** guard pass per candidate (`validate_all`, `guards:1948`) and
`continue`s to the next candidate on failure. If no candidate passes, the command is re-**traced**
(`execute_and_store`), not run direct.

Consequences that the models below use:

* A key-component mismatch is a **certain miss**. No guard is ever evaluated for a record whose key
  differs. Cost of that miss is a full cold trace `C`.
* `validate_all_inner` (`guards:1961`) stops at the first failing guard, so the order of guards
  changes the cost of a failing candidate, not the cost of a passing one.
* It also treats a `FileMetadata` guard that is immediately followed by a content-hash guard for the
  same path as one unit (`guards:1965`–`:1990`). Any reordering must preserve that adjacency.

### 2.3 Guard coverage of the key components

`compile_guards` (`guards:2233`) emits, for every record: `FileMetadata` and `ExecutableHash` for the
executable, `WorkingDirectory`, `RuntimeIdentity`, and one `EnvironmentValue` per inherited variable,
followed by the input-dependency guards.

| key component | exact guard | source | coverage |
| --- | --- | --- | --- |
| executable content | `ExecutableHash` (+`FileMetadata`) | `guards:2233` | full |
| working directory | `WorkingDirectory` | `guards:2247` | full (exact `Path` equality) |
| runtime identity | `RuntimeIdentity` | `guards:2249` | full (whole struct equality) |
| environment values | `EnvironmentValue`, one per recorded variable | `guards:2255`, validated `guards:1372` | **value-only** |
| argv | none | — | none |
| contract id | compared before the guard pass (`core:552`) | — | full, out of band |

The environment row is the one asymmetry: `EnvironmentValue` compares the recorded `(key, value)`
pairs, so a variable that exists now but did not exist at record time is unobserved. Any design that
lets the guard set decide acceptance must add a **domain check** (live key set equals recorded key
set). That obligation is not optional; without it the reuse would be unsound.

### 2.4 The restore path

`Cache::restore_outputs` validates destination preconditions, verifies every CAS object and stages it,
backs up each destination, then renames. It compares the destination's *pre-state class*, never its
content: a destination that already holds the recorded bytes is rewritten. `OutputArtifact`
(`cache:51`) stores `content`, `unix_mode`, `unix_file_type`, `unix_uid`, `unix_gid`,
`unix_accessed_ns` and `unix_modified_ns`, so an equality test against a live destination is
derivable from the record alone.

### 2.5 Admission

`Admission` (`core:71`) is pre-trace and economic only. `Auto` traces when
`direct_ns >= 2 * max(hit_ns, HIT_COST_FLOOR_NS = 6 ms)` and `hits + 1 > deopts` (`core:90`–`:104`).
The cost history is stored **per `lookup_key`** (`admission` table, `cache:1071`). This matters for
H1: narrower or wider identities move those statistics.

## 3. Common cost model

Definitions, all wall clock on one host:

| symbol | meaning |
| --- | --- |
| `W` | wrapper fixed cost: process start, identity prepare, SQLite open, query, decode. Measured 2–4 ms (`HIT_OVERHEAD_PROFILE` §1) |
| `V` | guard-validation cost of one candidate record = sum over its guards |
| `R` | post-validation replay cost: stream verify, CAS restore, present, exit |
| `H` | hit cost = `W + V + R` |
| `C` | cold traced cost of the same command (trace + store) |
| `D` | native direct cost (no wrapper) |
| `M` | cost of a **miss** on the current hit path: `C` under `Admission::Always`, `D` when `Auto` declines to trace |
| `p` | probability that a candidate's guard set passes for the incoming invocation |

Baseline for one identity invoked `n` times with stable inputs (`p = 1`), ordinary caching:

```
ordinary(n) = C + (n-1)·(W + V + R)      vs      native(n) = n·D
reuse wins  ⇔  n > 1 + (C - D)/(D - H)
```

which is the `k*` of `ECONOMIC_ADMISSION` §2 and reproduces its measured `k* = 2` for compression at
every size. Under churn, with per-invocation invalidation probability `q`:

```
E[cost | cached] = W + V + (1-q)·R + q·C     wins ⇔  V + q·C + (1-q)·R < M
```

Both later sections only change one term of these expressions: H1 changes the probability that an
invocation **reaches** the guard bake-off at all; H2 changes `R`.

The total per-invocation cost is at least
`W + V + R = W + hash(inputs) + hash-and-write(outputs)`, and `VALIDATED_REPLAY_PERFORMANCE` §2
measures the current implementation within 1.5×–2.7× of that floor. A candidate that cannot move
`V`, `R` or `p` cannot produce an analytical advantage on this workload. That filter rejects most of
the space before any experiment.

---

## 4. H1 — guard-accepted candidate selection (separate the index from the acceptance test)

### 4.1 Problem

The key asks for equality on components that the guards already compare exactly. A single inherited
variable that the workload does not read, or the same directory reached by a different pathname,
turns a provably valid record into a miss. The whole penalty is `M - H` (e.g. 414 ms per compiler
invocation on the measured build), and it is paid in the ordinary, non-adversarial case.

### 4.2 Mechanism

Keep an **index** (coarse key) and an **acceptance test** (the record's own guards):

* index on `(executable content hash, argv, contract id)` — the components with no exact guard;
* keep `cwd`, environment and runtime identity as guards, not as key components;
* add one **domain guard** `EnvironmentDomain { keys }` so a variable that appeared after recording
  is refused (this is the soundness obligation of §2.3);
* retain several records per index entry and let the existing candidate walk choose. The machinery
  exists: `find_candidates` already returns up to 8 variants per identity and `validate_all` already
  decides between them. H1 changes *what a variant may differ in*, not how variants are validated.

### 4.3 Model

Counted: wall time per invocation on one host. Assumed: guard evaluation for a candidate whose
guards pass costs `V` and its replay costs `R`; both independent of how the candidate was found;
candidates are validated newest-first and up to `k ≤ 8`.

For an invocation whose full key differs but whose index matches, with `m` retained candidates that
have per-candidate pass probability `p_i` and validation cost `V_i` (independent failures):

```
E[H1] = W + Σ_{j<m} ( Π_{i<j} (1 - p_i) ) · ( V_j + p_j · R ) + ( Π_{i<m} (1 - p_i) ) · M
```

Ordinary caching pays `M` for the same invocation. The gain is

```
Δ = M - E[H1]  > 0
single candidate, p = 1:   Δ = M - (V + R)   (all of the artifact's value, minus validation)
general:                   H1 wins  ⇔  Σ_{j<m} π_j ( V_j + p_j R ) + π_m M < M,
                                     π_j = Π_{i<j}(1 - p_i)
```

Three consequences, each of which the record must carry:

1. **Validation must be cheaper than the artifact is worth.** Break-even pass probability
   `p* = V / (M - R)`.
2. **Fan-out hurts linearly.** Every candidate that fails costs a full `V` before the next is tried.
   At `m = 8` and `V = 48 ms` the worst-case scan is 387 ms — more than a native compile.
3. **The miss it converts must be a key-only miss.** If the difference is one the program observes,
   `p → 0` and H1 is strictly worse than today (it pays `m·V` where today pays nothing).

### 4.4 Expected benefit, with the conditions

Using only measured inputs. `V` and `H` are the `HIT_OVERHEAD_PROFILE` §1 rows; `C` and `D` for the
compiler are per-invocation averages from `OUTPUT_INTEGRITY_ECONOMICS` §1 (`7.37 s` and `15.3 s`
native / traced for 32 translation units). The compile row mixes two harnesses, so its `p*` is
indicative of magnitude, not a measured break-even.

| workload | `V` (ms) | `R = H - V` (ms) | `M` (ms) | `p*` | max gain per converted invocation |
| --- | ---: | ---: | ---: | ---: | ---: |
| `gcc -c` small TU, `Always` | 48.44 | 15.35 | 478 (traced) | 0.105 | 414 ms |
| `gcc -c` small TU, `Auto` | 48.44 | 15.35 | 230 (native) | 0.225 | 166 ms |
| `gzip -6` stdout, corpus | 1.09 | 5.81 | 6.2 (native median) | **2.79 — impossible** | none |

The model reproduces the known result instead of contradicting it: on the small filter `V` is
comparable to the entire native runtime, so no pass probability makes H1 pay, which is the same
reason `auto` declines that identity. H1's population is expensive commands — compiles, large
artifact compression — and there `p*` is 10–23 %.

**Benefit claim.** On a session that mixes an unchanged workspace with a volatile inherited
environment, H1 converts key-only misses into 10–23 %-probability hits at 48 ms of validation each
against a 166–414 ms penalty avoided. Per converted invocation the saving is `M - H`, i.e. 166 ms or
414 ms; every non-converted invocation costs one `V`. The strategy is worth building only if a real
session has ≥ 1 key-only miss per ~4 invocations on expensive commands — a frequency the audit in
§9 measures for free.

### 4.5 Overhead

* One extra guard per record (`EnvironmentDomain`) — a set comparison, microseconds.
* Candidate fan-out: up to `k·V` per miss-turn-hit attempt (bounded by the retention policy, and
  already the code's behaviour for the 8 retained variants).
* Admission statistics: the `admission` table is keyed by `lookup_key` (`cache:1071`). After H1 the
  identity of a cost sample is a *population*, so the `hits/deopts` term of `Auto` would mix a
  volatile-environment population with a stable one. The statistics must move to the index identity
  (or to per-candidate records) in the same change, or the `auto` policy silently changes meaning.
* Retention pressure: today 8 variants compete per *exact* key; under H1 they compete across the
  whole index entry, so a revisitable state can be pruned by variants from another environment.
  `PHASE_W_REPORT` §4 already shows state revisits deopting for a different reason; this would add a
  second.

### 4.6 Failure regime

H1 loses, and loses more than today, when:

1. `p < V/(M - R)`: the differing component is one the program observes (`LC_ALL`, `TZ`,
   `PYTHONHASHSEED`, `SOURCE_DATE_EPOCH`, a path that changes relative resolution). The invocation
   now pays `m·V` where today it pays a straight miss.
2. The index entry is crowded: a CI runner that sets a per-job variable creates one variant per job,
   so the newest-first walk meets stale variants first and the retention bound evicts the useful one.
   Here H1 is *worse* than an exact key, because an exact key at least misses in O(0).
3. `V ≥ M - R` (small filters): provably impossible to win, at any `p`.
4. The domain guard is omitted or made approximate: unsound, not slow. A violated reuse would expose
   an artifact computed without a variable the program reads. This regime is a correctness failure,
   so it is a design obligation rather than a tuning knob.
5. A key component is only *partially* guarded. `FilesystemContext` is emitted for affected output
   filesystems, and the P0 audit records that `umask` is not in the reuse identity at all. Each such
   component must be audited before it may be demoted from the key to the guards; a component with
   partial coverage stays in the key.

### 4.7 Why this is more than ordinary caching

Ordinary caches require key equality; the key is treated as "everything that could matter". H1
replaces equality with the project's own proof obligation: a record is reusable exactly when its
recorded observations still hold. That turns the over-approximating key into an index and makes the
guard set the authority. The gain is not a constant factor on the hit path — it is a larger *hit
population*, which no amount of hit-path tuning can produce. The `p*` in §4.3 is the new decision
boundary, and §4.4's third row shows it is not free.

### 4.8 Cheapest experiment that would kill it

**A key-equivalence audit over an existing cache. Zero product code, zero spend, one Python script
over records the harness already writes.** `StoredExecution` keeps `identity` (cwd, environment,
runtime identity), `command`, `executable`, `guards` and `outputs`, and `put_execution` writes one
JSON per record under the cache's `executions/` directory.

Steps:

1. Run one authentic session twice with `--admission always` on a pinned corpus (Lua 5.4.6 via
   `benchmarks/phase_ab/build_integrity.py`, or `gzip -9 -c` over three revisions), keeping the
   cache.
2. Group records by `(executable content hash, command, contract)`.
3. Within a group, find record pairs whose `guards` differ **only** in `EnvironmentValue`,
   `WorkingDirectory`, `RuntimeIdentity` or `FilesystemContext` entries, with identical
   content-hash and metadata guard values and the same `cwd`. Each such pair is one conversion
   opportunity, and `p ≈ 1` for it by construction (the differing components are exactly the ones
   the guard set compares).
4. Report, per opportunity: `V` (from the record's guard kinds and the phase timings), `M`, `R`, and
   `Δ = M - (V + R)`.

**Kill H1** if the audit finds no group with ≥ 1 opportunity on the expensive workloads, or if
`Σ Δ` over the session is ≤ 0 for every workload, or if the measured `p` on a replayed population is
below the `p*` column of §4.4. This test is decisive because the opportunity set is a property of the
records, not of the proposed implementation: if no two records in a real session differ only in
guarded components, the hit population cannot grow.

**Second gate, only if the first passes:** prototype the domain guard as a research binary (the
`crates/tracejit-reuse` precedent) and prove 0 unsound accepts on the P0 campaign's 111-record
adversarial population with the environment varied.

---

## 5. H2 — restore elision (verify in place instead of re-materializing)

### 5.1 Problem

A hit re-writes every output even when the destination already holds the recorded post-state. The
measured cost is not the bytes alone: the staged path writes, `fsync`s a directory, renames and
verifies metadata. `VALIDATED_REPLAY_PERFORMANCE` §1 gives 10.0 ms of `cas_restore` in a 22.5 ms hit
for a 2.8 MB output — 44 % of the hit — and `dd` write + `fdatasync` of 100 MiB is measured at
302.7 ms, so the term grows with output size while the verification term grows only as a read.

### 5.2 Mechanism

For `OutputKind::File` artifacts only:

1. `stat` the destination. If `(size, mode, uid, gid, atime, mtime)` differ from the recorded
   values, materialize as today.
2. If they match, hash the destination and compare with the recorded `content`. If it differs,
   materialize.
3. If both match, the destination *is* the recorded post-state: skip the write, the backup, the
   staging file, the rename and the directory `fsync`. Re-apply the recorded timestamps with
   `utimensat` so `ctime` advances as a native write would (see obligation E3).

### 5.3 Model

Per output, with `h` = cost to read and hash the CAS object, `w` = staged write, `f` = sync/rename,
`s` = cost of the destination `stat` plus the destination hash `h_d`, `e` = probability that the
destination already equals the recorded post-state:

```
E[restore]   = h + w + f                                   (today)
E[elide]     = s + e·(h_d + t) + (1-e)·(h + w + f)         (with a stat prefilter)
Δ(e)         = e·(h + w + f - h_d - t) - s
wins  ⇔  e > (s + ...)/(h + w + f - h_d - t)     e* ≈ h_d/(h + w + f)
```

Measured inputs: `h + w + f = 10.0 ms` and `H = 22.5 ms` for the 2.8 MB output; `h_d ≈ 1.03 ms`
(2.8 MB at the measured 2.54 GiB/s BLAKE3 rate of `VALIDATED_REPLAY_PERFORMANCE` §2). So
`e* ≈ 0.10`, and at `e = 1` the saving is 9.0 ms, i.e. 40 % of that hit.

The 100 MiB file case has no measured row, so it is a **derived** figure, not a measurement: with
`dd` write+`fdatasync` measured at 302.7 ms and the CAS hash at 39.4 ms, restore ≈ 342 ms against
≈ 39 ms to verify in place, a saving of ≈ 300 ms per hit. This is the regime where the strategy would
matter most, and it is unmeasured.

### 5.4 Expected benefit, with the conditions

Benefit requires **all** of: `OutputKind::File` (never `Deleted`); an output large enough that
`h + w + f ≫ h_d` (the 2.8 MB row qualifies, a 4 KiB object does not); and `e ≥ 0.10` on the session.
`e` is high exactly when a command is re-run against an untouched workspace — an agent or benchmark
loop, or a repeated build step. `e = 0` for every rebuild that deletes or edits its outputs, which is
the make-driven case in `OUTPUT_INTEGRITY_ECONOMICS` and the reason the cache exists at all.

### 5.5 Overhead

* One extra `stat` per output on every hit (microseconds).
* One destination hash per output when the stat matches — the cost paid when `e` is low.
* A new soundness surface: the equality test must cover every field the restore would have set. That
  is the whole risk, and §5.7 lists it.

### 5.6 Failure regime

1. `e < 0.10`: the destination was deleted or rewritten since the last hit (the "deleted object"
   schedules of `OUTPUT_INTEGRITY_ECONOMICS` §3). H2 then pays `h_d` and gains nothing. For a
   2.8 MB object that is 1.03 ms on a 22.5 ms hit — a 4.6 % regression, which is why the stat
   prefilter matters.
2. Large stdout: not applicable. `present` is the exposure step and cannot be elided
   (`VALIDATED_REPLAY_PERFORMANCE` §3 rejects the fused and streaming variants for exactly this
   reason).
3. Metadata-only divergence: a destination with the recorded bytes but a different mode, owner or
   timestamp must materialize, because the restore's job includes those. The stat prefilter must
   compare all of them, not size and mtime alone.
4. A timestamp-preserving native rewrite (same bytes, same mtime, old ctime) — the exact case the
   project already regressed on once (`same-timestamp rewrite`). The content hash covers it, so the
   hash cannot be dropped in favour of the stat filter.

### 5.7 Soundness obligations

* **E1** content equality by hash of the live destination against `OutputArtifact::content`, never by
  `(size, mtime)`.
* **E2** mode (`unix_mode`), type (`unix_file_type == S_IFREG`), uid, gid, `nlink == 1`, and the same
  ACL / capability-xattr / inode-flag refusals the current capture already applies.
* **E3** `ctime`: a native write advances `ctime`; a skipped write would not, and `ctime` is part of
  `FileFingerprint` and therefore observable by a later guarded `stat`. Re-applying the recorded
  timestamps with `utimensat` advances `ctime` without touching content, and must be part of the
  elision, not an optional extra.
* **E4** no backup is needed because no mutation precedes publication, but the destination must be
  re-checked immediately before the decision, in the same place the current code re-checks before
  `apply_output` (Revision 4/5 of the P0-F1 work).

### 5.8 Why this is more than ordinary caching

Ordinary restore is "copy the artifact". H2 asks whether the artifact needs copying at all, given
that the observable post-state is what the contract promises (`OUTPUT_RESTORE_SEMANTICS`,
pathname-visible equivalence — `PHASE3A` F4). It replaces an unconditional `write` with a
conditional `verify`. The advantage is structural for large outputs, where `w + f` dominates and `h_d`
does not, and it is the only place in this analysis where a *hit* can be made materially cheaper
without weakening a guard: the verification is not removed, it is redirected at the live destination.

### 5.9 Cheapest experiment that would kill it

**An offline post-state audit; no implementation.** For a warmed cache and one pinned workload with
measured `cas_restore ≥ 5 ms`:

1. run the command once (populate the cache), then run it again twice with no workspace change;
2. for every `OutputKind::File` artifact, compare the live destination against the record's
   `content`, `unix_mode`, `unix_uid`, `unix_gid`, `unix_accessed_ns`, `unix_modified_ns` and
   `nlink`;
3. report `e`, and the per-invocation `Δ` from §5.3 using the tool's own phase timings
   (`cas_restore_ns`, `guard_validation_ns`).

**Kill H2** if `e < e*` on every workload measured, or if the session-level `Δ ≤ 0`. **Confirm the
risk** by running the P0 campaign's 7 metadata counterexamples (`PROC-01/03/04/08`, `FD-06`,
`RESTORE-02/03`) against a prototype elision: any case where elision delivers a mode the oracle does
not is a hard stop.

---

## 6. Candidates rejected before an experiment

Each line is the model that rejects it, not an opinion.

| candidate | model / source | verdict |
| --- | --- | --- |
| **Eligibility-weighted admission** (weight reuse by expected eligibility) | Already the production rule: `Auto` = threshold plus the deopt term `hits + 1 > deopts` (`core:104`), and `admission_research.rs` simulates six policies against a perfect-foresight oracle. The measured gap to `always` is 3.4–4.2 % on one 24-step session, and `always` loses 8–35 % on one-shot sessions (`ECONOMIC_ADMISSION` §3–§4). No model here predicts a larger gain than the oracle bound. | rejected: ordinary admission already captures it |
| **Dependency-DAG optimization** (guard-order scheduling; per-hazard ordering) | Optimal order is by non-increasing `q/c` (Appendix A, verified for `n ≤ 6`). The gain is `E[V] - E[V]*`, bounded by `V`, and it is **exactly zero** when `q ≡ 0` — the all-pass case that produces all the caching value. Measured `V = 45 ms` of a 99–114 ms compiler hit (`PHASE_W_REPORT` §5), so the ceiling is ≲ 45 ms per deopt against a 478 ms retrace, and reordering also splits the `FileMetadata`+hash pair that `validate_all_inner` uses (`guards:1965`). | rejected: bounded by ~4 % of the deopt path, zero on the path that matters |
| **Parallel guard validation** | Measured: 57 metadata+content units on 8 threads hashed in 15–17 ms instead of ~30 ms, but the remaining 354 sequential guards cost 28–34 ms, so the hit was 110.6 ms vs 111.7 ms (`PHASE_W_REPORT` §5). | rejected: measured no gain |
| **Materialization vs recomputation** | Recompute is `D`, restore is `V + R`; reuse wins iff `D > V + R`, which is admission's own inequality. No third strategy exists: `VALIDATED_REPLAY_PERFORMANCE` §3 rejects fused hashing, streaming with a hash trailer, and `mmap` because each exposes or buffers unverified bytes. | rejected: the trade-off is already a single inequality, and admission applies it |
| **Partial-artifact reuse by skipping validation** | Per-output independence does not exist: one candidate is accepted or refused as a whole (`reuse_hit` typestate). Skipping a guard to serve part of a record is unsound, and there is no measured record where a *subset* of outputs is restorable under a subset of guards. | rejected: unsound by construction |
| **Cross-run guard-result cache** (remember "this digest was valid at T") | Explicitly rejected in `VALIDATED_REPLAY_PERFORMANCE` §3: invalidation is undecidable without re-reading, and the Phase X same-tick counterexample applies. | rejected: correctness |
| **Intra-pass digest sharing** (hash once per file when several guard kinds read it) | Measured to be worth 66 MB of a 107 MB hash on the compiler hit, but rejected in `HIT_OVERHEAD_PROFILE` §5 / `VALIDATED_REPLAY_PERFORMANCE` §3 for lack of a sound proof. This is a proof obligation, not an economic one. | blocked: no proof, not an economic question |
| **Key narrowing to *observed* reads** (only hash the env variables the program read) | Would remove the whole H1 opportunity set at its root. Requires interposition (`LD_PRELOAD`-class) to observe `getenv`, which the syscall-mediated contract does not admit, and which is observable to the workload. Firebuild can do this (assumption, §7). | rejected: needs a mechanism the contract forbids |
| **Knapsack / density-based eviction** | Cache footprint measured at 8.0–11.2 MB for a 24-step session (`ECONOMIC_ADMISSION` §3): capacity is not binding, so a better eviction rule has no population to act on. | rejected: no constraint to optimise |

## 7. Comparison with native execution and with Firebuild

**Against native.** Native pays `n·D`. Every candidate above is a statement about `M`, `V` or `R`.
H1 raises the *frequency* of hits relative to native, which is the only lever that changes the
comparison for a long session; H2 reduces `R`, which only matters once a hit exists.

**Against Firebuild.** From this repository's own competitive audit
(`docs/COMPETITIVE_EVIDENCE_AUDIT.md` §2), Firebuild's fingerprint is XXH3-128 over ignore locations,
initial working directory, argv, "fingerprintable environment", executable path, libraries with
content hashes, umask and inherited descriptors (`execed_process_cacher.cc:321-427`); candidates are
found by `obj_cache->list_subkeys(fingerprint)` (`:1251-1254`); each candidate validates every
recorded input path by type, size, mode and content hash (`pio_matches_fs`, `hash_cache.cc:402-490`).

That is H1's architecture: an index plus per-variant dependency validation. Two consequences:

* **H1 is not novel relative to Firebuild** — it is TraceJIT converging on the variant model, and the
  reason to do it is that TraceJIT's dependency set is stronger (it refuses clocks and entropy, it
  covers runtime identity, and it never exposes an unverified object). If H1 is pursued, the claim
  must be "a larger sound hit population", not "a new mechanism".
* **Firebuild's "fingerprintable environment" is a filtered subset.** That filter is the reason
  Firebuild is not exposed to the `CURSOR_REQUEST_ID` class of miss. The exact filter is **not
  established** in this repository and I did not verify it in Firebuild's source. *Assumption:* it
  excludes known-volatile names and/or only includes variables the process read, via its libc
  interposition. If true, H1 closes a gap Firebuild does not have, which weakens but does not remove
  H1's value: the comparison to native and to the current TraceJIT is unchanged.

**On H2 against Firebuild.** Blobs are "replayed from blobs" and "not re-hashed while being applied"
(`COMPETITIVE_EVIDENCE_AUDIT` §2, `blob_cache.cc:441+`). Whether Firebuild re-writes an identical
output is **not known** to me and is an *assumption* here: it writes. If it writes on every hit, H2
is a distinction, but a small one, and the corruption experiment shows Firebuild cannot afford to
skip the read that TraceJIT already pays.

## 8. What ordinary caching already captures, and what is left

Already captured, with measurement: the admission threshold and its deopt term
(`ECONOMIC_ADMISSION`), multi-candidate retention per identity (`PHASE3A` F2), the validated-replay
floor (`VALIDATED_REPLAY_PERFORMANCE` §2, §5), and guard-order and parallelism (both measured to gain
nothing). My honest reading is that **the hit path is not where the remaining gain is**.

What ordinary caching structurally cannot capture:

* a record that is valid but not *addressable*, because the key asks for more than the guards need
  (H1, up to 414 ms per converted invocation on the measured compile workload);
* a materialization that is unnecessary because the destination already matches the artifact
  (H2, up to 40 % of a measured 22.5 ms file-output hit, and a derived ≈ 300 ms on a 100 MiB output).

Neither hypothesis weakens a guard. Both have a zero-code falsification. Neither is implemented or
measured here — §4.4 and §5.3 are calculations over measurements taken elsewhere, and the 100 MiB
figure of H2 is explicitly derived, not observed.

## 9. Plan, in the owner's terms

| step | cost | artefact | decision |
| --- | --- | --- | --- |
| 1. key-equivalence audit (§4.8) | one session + script | `research/b1/audit/` | continue H1 only if some group has a conversion opportunity |
| 2. post-state audit (§5.9) | two consecutive hits per workload | `research/b1/audit/` | continue H2 only if `e ≥ e*` on a workload with `cas_restore ≥ 5 ms` |
| 3. either: research-binary prototype with an adversarial population | one session | P0 campaign, 111 records | adopt only with 0 unsound accepts |

Both audits write only to `research/`; neither needs a product change, a benchmark run or a
dependency.

## 10. What this record does not claim

* No measurement was run in this session. Every number is quoted from the cited document, or
  computed from quoted numbers and labelled as a calculation.
* The compile-row `p*` mixes two harnesses (`HIT_OVERHEAD_PROFILE` for `V`, `H`, and
  `OUTPUT_INTEGRITY_ECONOMICS` for `C`, `D`); it is an order of magnitude, not a break-even.
* The 100 MiB restore-elision figure is derived from `dd` and BLAKE3 rates, not from a file-output
  measurement.
* No claim is made about Firebuild's environment filter or its restore behaviour beyond the
  repository's own audit; both are marked as assumptions.
* H1's domain guard is a design obligation, not a proven-fertile idea; the audit in §9 decides
  whether it is even worth designing.

## Appendix A — reproducible calculations

**A.1 The ratio rule.** `E[cost] = Σ_i c_i Π_{j<i}(1 - q_j)` over a permutation. Swapping two
adjacent guards `a`, `b` changes the sum by `q_b·c_a - q_a·c_b`, so `a` belongs first iff
`q_a/c_a ≥ q_b/c_b`. By repeated adjacent swaps the order by non-increasing `q/c` is a global
minimum. Checked exhaustively against all permutations for 300 random instances with `n ≤ 6`:

```python
import itertools, random
def cost(order, c, q):
    total, p = 0.0, 1.0
    for i in order:
        total += p * c[i]; p *= (1 - q[i])
    return total
random.seed(7)
for _ in range(300):
    n = random.randint(2, 6)
    c = [random.uniform(0.05, 50) for _ in range(n)]
    q = [random.uniform(0.0, 0.9) for _ in range(n)]
    best = min(itertools.permutations(range(n)), key=lambda o: cost(o, c, q))
    ratio = sorted(range(n), key=lambda i: -(q[i] / c[i]))
    assert abs(cost(best, c, q) - cost(ratio, c, q)) < 1e-9
print("ratio order optimal in 300 random instances (n<=6)")
```

Output: `ratio order optimal in 300 random instances (n<=6)`. This supports §6's rejection of
guard-order scheduling; it does not make that rejection depend on the check, because the bound
`gain ≤ V` and the `q ≡ 0` case are analytic.

**A.2 The two break-evens.**

```
p*  = V / (M - R)                     H1
e* ≈ h_d / (h + w + f)                H2
```

gcc small TU: `48.44 / (478.1 - 15.35) = 0.105` under `Always`, `48.44 / (230.3 - 15.35) = 0.225`
under `Auto`. gzip -6 corpus: `1.09 / (6.2 - 5.81) = 2.79`, so no `p` admits it. 2.8 MB output:
`1.03 / 10.0 = 0.10`.
