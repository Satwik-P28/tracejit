# Phase AF2 — environment identity and restore-intent ordering

Base: Phase AF1 head `c68be735dcb396713ed3b0e6d2b4e8191a385c16` (`research/phase-af`, PR #45).
Scope: two correctness defects and the verification that now pins them. No new execution contract,
no new feature, no performance work.

## 1. Environment identity: the prefix-wide exclusion was unsound

### The defect

`tracejit-core` collected its environment with `std::env::vars_os()` and then, when hashing
`PreparedExecution::lookup_key` and when synthesising the discovered environment effects, skipped
every variable whose name starts with `TRACEJIT_TEST_`. The very same unfiltered map was handed to
the traced command (`TraceRequest.environment`, and `run_direct`'s `envs`). So an
**application-visible** variable could reach the child while being absent from the identity.

Whether that produces a stale hit depends on whether some other guard covers the variable. A
variable that was *present* in the recorded run does get an `EnvironmentValue` guard, because the
trace records the child's own environment reads independently of `add_discovery_effects`; changing
its value then deoptimises instead of hitting. A variable that was *absent* from the recorded run
has no recorded entry and therefore no guard, and its later appearance changes nothing the lookup
can see.

### Evidence, on the Phase AF1 head (`c68be73`)

Minimal deterministic C program (raw `write`, no stdio, so glibc's allocator entropy does not make
it nondeterministic):

```c
const char *s = getenv("TRACEJIT_TEST_ENV_SENTINEL");
emit("sentinel="); emit(s == NULL ? "<unset>" : s); emit("\n");
```

| Run | Cache state | Reported | Bytes |
| --- | --- | --- | --- |
| `TRACEJIT_TEST_ENV_SENTINEL` unset | cold | `Executed` | `sentinel=<unset>` |
| `TRACEJIT_TEST_ENV_SENTINEL=alpha` | warm | **`Reused`** | **`sentinel=<unset>`** |
| native execution with `=alpha` | — | — | `sentinel=alpha` |

The pre-fix build serves the absent-value output as a hit. The same experiment with the value
present in both runs deoptimises (`cached execution deoptimized`) rather than hitting, which is
what made the defect easy to miss: the prefix exclusion polluted the identity and the guard list
without changing the outcome for the common case.

### The correction

The instrumentation is now separate from the command's environment, not hidden inside its identity:

* `SUPERVISOR_INSTRUMENTATION` is a closed list of names (restore fail/pause/boundary, TOCTOU
  injectors, CAS mutators). Nothing is matched by prefix.
* `PreparedExecution::new` filters those names out **before** anything else happens. The map that
  is hashed, recorded as discovered effects, and given to the child is the same map: the child
  never receives a supervisor knob, and disabled hooks cannot influence output, so excluding them
  from identity is sound by construction rather than by convention.
* `lookup_key` and `add_discovery_effects` no longer special-case any name. Ordinary environment
  identity semantics: every variable the child can read is hashed and recorded.
* Any other variable, including one that happens to start with `TRACEJIT_TEST_`, is application
  environment and behaves exactly like `HOME` or `PATH`.

Regression: `linux_integration::an_application_visible_tracejit_test_variable_is_part_of_cache_identity`.
It records `=alpha`, reuses it, changes to `=beta` and requires a non-reuse with the child's own
value, then covers the demonstrated dangerous direction (absent → present → absent) and asserts
that a supervisor knob set in the harness is *not visible to the child* while still not changing
the identity.

All fault-injection suites still reach their paths: the TOCTOU injectors, the restore fail/pause
hooks, the CAS mutators and the hard-kill experiment pass unchanged, because the supervisor process
still reads the variables from its own environment.

## 2. Restore-intent ordering

### The defect

`restore_outputs` created every hard-link backup and only then persisted the restore intent. A kill
between the first `link(2)` and the intent write left a second link on a destination that no durable
marker named. Recovery could not find it, `validate_output_precondition` refuses any multi-linked
destination, and the path was unrestorable from then on — the Phase AF1 fix only covered kills that
happened after the intent existed.

### The correction

Write-ahead ordering, plus the smallest cleanup that makes it safe:

1. validate destinations, stage and fsync every CAS object;
2. **persist the intent, naming every backup the restore will create** (`before-intent`);
3. create those links under those exact names (`after-first-backup`, `after-all-backups`);
4. apply renames/deletes (`TRACEJIT_TEST_RESTORE_PAUSE_PATH` covers between two renames);
5. remove the backups (`cleanup-after-first-backup`), then clear the intent
   (`before-intent-removal`).

A name that was recorded but never created is skipped by recovery, so a kill anywhere in step 2–5
is recoverable. On a soft failure the backups of destinations that were never applied are released
before the rollback, which is what a `PathBuf` backup no longer gets for free from a `TempPath`
destructor (an existing regression, `a_second_attempt_after_a_failed_restoration_recovers`, caught
exactly that when the ordering was changed).

Recovery treats the intent as data, not authority: a recorded path is unlinked only when it is a
regular file in the directory of a recorded destination, carries the generated
`.tracejit-restore-backup.<pid>.<seq>.<index>` name, and is not the destination itself. Recovery
also takes the same `<cache root>/restore.lock` as restoration, so cleanup and a live restore cannot
change one destination's link count concurrently. Pinned by
`tests::recovery_removes_only_well_formed_recorded_backups`, which plants a real backup plus an
unrelated file, a path outside the destination directory, the destination itself, a symlink and a
directory in the intent.

### Process-kill experiments

`linux_integration::restore_boundary_kills_leave_no_orphaned_backup_and_a_usable_record` drives a
real `SIGKILL` at each reachable boundary (deterministic marker handshake, never a timer) and, for
every one, asserts the exact on-disk state at the stop, the state after the kill, that the next run
refuses reuse exactly once, that the retrace restores the correct bytes, that no
`.tracejit-restore-backup.*` file survives, that both destinations are back to `nlink = 1`, and that
a later run reuses again.

| Boundary | Intent at stop | Backups | Applied | After recovery |
| --- | --- | ---: | ---: | --- |
| `before-intent` | absent | 0 | 0 | plain hit, correct bytes, no backups |
| `after-intent` | present, names 2 links | 0 | 0 | refuse once → retrace → reuse; recorded-but-uncreated names skipped |
| `after-first-backup` | present | 1 | 0 | backup unlinked, `nlink = 1`, refuse once → retrace → reuse |
| `after-all-backups` | present, both names exist | 2 | 0 | both unlinked, refuse once → retrace → reuse |
| between two renames (`TRACEJIT_TEST_RESTORE_PAUSE_PATH`) | present | 2 | 1 | mixed workspace, refuse once → retrace → reuse (existing test) |
| `cleanup-after-first-backup` | present | 1 | 2 | remaining link removed, refuse once → retrace → reuse |
| `before-intent-removal` | present, names all gone | 0 | 2 | missing names tolerated, refuse once → retrace → reuse |

**"After all backups are created but before the intent is persisted" no longer exists as a boundary.**
At `after-all-backups` the intent already names both links, which is the property that closed the
window; the experiment asserts exactly that instead of pretending to stop in a window the protocol
no longer has.

Retained limitation, unchanged: multi-output restoration is **not** crash-atomic. A kill between two
renames leaves a genuinely mixed workspace until the next run refuses the hit and re-executes.

## 3. Verification gates (all run on this head)

| Gate | Command | Result |
| --- | --- | --- |
| formatting | `cargo fmt --all -- --check` | PASS |
| lints | `cargo clippy --workspace --all-targets --all-features -- -D warnings` | PASS |
| workspace tests | `cargo test --workspace` | 290 passed, 1 ignored, 0 failed |
| Linux integration | inside the workspace run | 89/89 |
| hard-kill experiment | `linux_integration::hard_kill_mid_restore_…` | PASS |
| restore boundaries | `linux_integration::restore_boundary_kills_…` | 6/6 PASS |
| concurrent restoration | `tests::concurrent_restores_of_one_record_all_produce_the_cached_bytes` ×15 under `nproc` busy loops | 15/15 PASS |
| standalone restore harness | `scripts/phase_k4_restore_fault.sh` | 5/5 PASS |
| differential fuzzing | `benchmarks/differential/fuzz.py --seed {7,29,20261110}` | 0 incorrect hits ×3 |
| Python model check | `scripts/modelcheck/check_state_machines.py` | PASS (`restore_write_ahead` 4 legal states, 0 violations, planted illegal rejected) |
| TLA⁺ `reuse_hit` | `tlc2.TLC -config reuse_hit.cfg -deadlock reuse_hit.tla` | 9 generated / 9 distinct, no error |
| TLA⁺ `restore_crash` | `tlc2.TLC -config restore_crash.cfg -deadlock restore_crash.tla` | 38 generated / 34 distinct, no error; `WriteAhead`, `SoftFailSafe`, `ExposeSafe`, `KillNotExpose` hold |
| dependency audit | `cargo audit` | PASS — 110 crates, 0 vulnerabilities (1571 advisories) |
| benchmark accounting | `benchmarks/phase_af/build_tables.py` + `test_tables.py` | 8/8 tables, 0 problems |
| harness accounting | `benchmarks/realworld_v2/test_harness.py` | PASS |
| input acquisition | `benchmarks/realworld_v2/test_fetch_inputs.py` | 15 tests PASS |
| version consistency | `scripts/check-version-consistency.sh` | PASS (`0.3.0-alpha.1`) |
| enforcement lifecycle | `benchmarks/phase_af/enforcement_lifecycle.py --assert-capability` | PASS — 11/11 |

The formal models were updated for the protocol change: `restore_crash.tla` now has an explicit
`Intent` phase before `Backup`, an `intent`/`backups` pair of variables, and the `WriteAhead`
invariant, and the Python checker gained the `restore_write_ahead` machine with a planted illegal
transition so the invariant is shown to reject something.

## 4. Release artifact (superseded by the release gate)

The artifact below was built from `7ceb0dd`, which predates the release-gate fix in §6, so **it must
not be published**. The release artifact is the one in `docs/RELEASE_QUALIFICATION_V03.md` §9,
built from the merged release revision `da18e75`.

Built from a clean checkout of the Phase AF2 source revision
`7ceb0dd8138a5695d783aac4cc04d132fdb4ccbb` — a `git bundle` of that commit, a fresh `git clone` of
the bundle, `git rev-parse HEAD` equal to it and `git status --porcelain` empty. The Phase AF1
artifact was built from `713ea02`, which predates both fixes, and **must not be published**.

| item | value |
| --- | --- |
| binary | 7,856,776 bytes — `f8d85fa2d3a660048eaeb7f2e65a46c5da4d05354f6ea39d9890ff92ad45d95f` |
| `tracejit-v0.3.0-alpha.1-x86_64-unknown-linux-gnu.tar.gz` | 3,046,057 bytes — `2bc526756289888b8d947ed80e0d59865c80e463f83c5e633b45788294c688f7` |
| `RELEASE_MANIFEST.json` | `1912377a71b46e81251fc420ef9764ffdfac1d3299a8fcf58faaa68acb39d9ad` |
| `sbom.cdx.json` | `6464cbc4c63799a2ddc81e838cb63e635d83a4550ef36233953073347de8573d` (110 components) |
| `SHA256SUMS` | `sha256sum -c` OK for all three entries |
| archive members | 15 files; no build output, secrets or source maps |
| clean install | 11/11 `RESULT` lines PASS plus `RESULT clean-install PASS` |
| installer failure paths | PASS — checksum mismatch, truncated archive and unpublished version are all refused |

Full record: `docs/RELEASE_QUALIFICATION_V03.md` §8.

## 5. Hosted CI — exact head

Every workflow that can run for this head succeeded; none was skipped and none is counted as
passed from an earlier head.

| workflow | event | run |
| --- | --- | --- |
| CI | push | `46198884556`, `46199145258` |
| Phase AE environment | push | `46198884601`, `46199145254` |
| CI | pull_request | `46199149622` |
| Real-world benchmark v2 (smoke + correctness) | pull_request | `46199149644` |
| Phase AE environment | pull_request | `46199149639` |

The `Real-world benchmark v2` pull-request run is the workflow that failed on the Phase AF head
(fetched-bytes digest mismatch, fixed in AF1); it now passes on the PR head.

## 6. Release-gate follow-up: backup ownership (Phase AF3 tag in code comments)

Source inspection of the AF2 head found one release-blocking defect that the AF2 experiment could
not see, because the AF2 fixture had no pre-existing file at a planned backup name.

### The defect

`backup_path_for` planned `.tracejit-restore-backup.<pid>.<seq>.<index>` directly in the destination
directory without reserving it, and `remove_recorded_backup` accepted *any* regular file with that
name shape in a directory that contained a recorded destination. So:

1. a pre-existing unrelated file at a planned name could be named by the durable intent (a kill at
   `after-intent` is enough, since the intent exists before the link does), and recovery would
   delete it;
2. the name's encoded PID was never compared with the intent's PID, so a link left by another
   transaction in the same directory was eligible.

### The correction

Ownership is now established by construction and checked by identity, not inferred from a name:

* one **exclusively created** directory per destination directory,
  `.tracejit-restore-backup.<pid>.<sequence>.d`, mode `0700`;
* the intent (schema 3, `restore-intent.v3.<pid>.json`) records every namespace directory with the
  **ownership token** written inside it (128 bits from `/dev/urandom`, `0600`), and, per planned
  link, the destination's `(device, inode)` identity at planning time;
* a name that is already occupied is **never adopted**: the restore takes the next sequence and
  rewrites the intent before any link exists;
* recovery unlinks a recorded link only when it is listed in the intent, sits in a namespace the
  intent records, that namespace is a real directory named with this intent's PID, owned by the
  current effective UID, private (`mode & 077 == 0`) and holds exactly the recorded token, and the
  file is a regular file whose `(device, inode)` equals the recorded identity;
* a namespace directory is removed only when it passes that token check and holds nothing but its
  own ownership token file. An empty pre-existing directory with the exact generated name, owner
  and mode is **not** ownership and is left untouched — the review's second release gate;
* a schema-1 marker from an unreleased alpha development build and a schema-2 marker from the
  unqualified beta candidate are consumed without deleting anything, because neither records a
  namespace ownership token, so neither can be validated as authority.

### Evidence

| experiment | what it pins | result |
| --- | --- | --- |
| `linux_integration::a_preexisting_file_and_empty_directory_at_recorded_backup_paths_survive_kill_and_recovery` | real `SIGKILL` at `after-intent` with a file planted at one recorded namespace path and an empty `0700` directory with the generated name at the other: bytes, inode, still-empty directory, both destinations, no leftover link, later reuse | PASS |
| `tests::a_preexisting_empty_namespace_at_a_recorded_path_is_never_removed` | empty `0700` directory at the generated name, directory with a different token, directory with the recorded token plus foreign content: all preserved; a directory holding only its recorded token is removed | PASS |
| `tests::previous_schema_marker_is_consumed_without_deleting_anything` | a schema-2 marker names a namespace and a link identity but no token: marker consumed, directory and link untouched | PASS |
| `tests::a_preexisting_entry_at_the_planned_namespace_name_is_never_adopted` | a squatter at the next planned name forces a re-sequence; the squatter survives; the restore is clean | PASS |
| `tests::recovery_removes_only_transaction_owned_backups` | unrelated file in the namespace, symlink, destination itself, legacy flat name, foreign-PID namespace, wrong-mode namespace, path outside: all preserved; only the recorded identity removed | PASS |
| `linux_integration::restore_boundary_kills_leave_no_orphaned_backup_and_a_usable_record` | all six protocol boundaries under the new namespace | 6/6 PASS |

Two documentation corrections came with it: the restore lock is scoped to the **cache root**, not
host-wide, and the exact reserved supervisor environment names are now listed in
`docs/OUTPUT_RESTORE_SEMANTICS.md` §10 and `SAFETY.md`.

### Gates on the release-gate head

Run on the `v0.3.0-beta.1` candidate, after the correction above:

| gate | result |
| --- | --- |
| `cargo fmt --all -- --check` | PASS |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | PASS |
| `cargo test --workspace` | PASS — 43 `tracejit-cache` tests (including the three new regressions) and every other suite; 0 failed, 1 ignored |
| `cargo test -p tracejit-cli --test linux_integration` | 90/90 PASS, including the new collision kill |
| `scripts/phase_k4_restore_fault.sh` (release binary) | 3/3 PASS — partial state, recovery, post-recovery reuse |
| `benchmarks/differential/fuzz.py --seed 7` | PASS — 0 incorrect hits |
| `scripts/modelcheck/check_state_machines.py` | PASS — `restore_write_ahead` 4 legal states, 0 violations |
| TLA⁺ `reuse_hit` / `restore_crash` | PASS — 9/9 and 38 generated / 34 distinct, no error |
| `benchmarks/phase_af/build_tables.py --check` + `test_tables.py` | 8/8 tables, 0 problems |
| `benchmarks/realworld_v2/test_harness.py`, `test_fetch_inputs.py` | PASS |
| `benchmarks/phase_af/enforcement_lifecycle.py --assert-capability` | PASS — 11/11 on Landlock ABI 8 |
| `scripts/check-version-consistency.sh` | PASS (`0.3.0-beta.1`) |
| `tectonic -X compile main.tex` | PASS — 15 pages, no undefined reference, no overfull box |

The TLA⁺ models abstract a link by its recorded name; they do not model filesystem ownership, which
is why the ownership property is pinned by the three experiments above rather than by the model.
That gap is stated rather than papered over.

Remaining, documented limits: multi-output restoration is still refuse-and-retrace rather than
atomic; a kill between creating a namespace directory and persisting the intent can leave an empty
hidden directory (it holds no link, cannot be adopted, and does not affect restorability); and the
validate-to-restore TOCTOU is unchanged.

## 7. Non-claims

* TraceJIT is not race-free, atomic, or equivalent to fresh execution. `PROVEN` still means "the
  policy was installed and the execution was observed under it".
* Multi-output restoration is refuse-and-retrace, not a transaction. A reader between the kill and
  the next run can observe the mixed workspace.
* The ordinary residual validate→restore TOCTOU is unchanged.
* A kill during *staging* can still leave a `.tmp…` file in the destination directory; staging
  precedes the intent and is outside the requested guarantee. It does not affect link counts,
  restorability or reuse.
