# Phase AF1 — final release gate and publication closeout

This is the authoritative current-status document. Historical phase narratives
(`docs/PHASE_AA_REPORT.md` … `docs/PHASE_AE_REPORT.md`) describe what those phases
measured on their own trees; where they disagree with this document or with
`docs/FINAL_CORRECTNESS_CONTRACT.md`, this document and the contract win. Phase AF1 adds no
execution contract, no feature and no optimisation: it closes release gates, repairs two
harnesses that were not measuring what they claimed, and fixes what those repairs exposed.

| item | value |
| --- | --- |
| base | `research/phase-af` at `fc23eb7` (Phase AF), PR #45, `main` `68ba406` |
| version under qualification | `0.3.0-alpha.1`, research prerelease, **not published** |
| host | Ubuntu 24.04.5 LTS, kernel 7.0.0-38-generic, glibc 2.39-0ubuntu8.12, x86_64, 4 vCPU |
| toolchain | rustc 1.100.1 (20ddd0171 2026-11-25), cargo 1.100.1 |
| Landlock | ABI 8 via `tracejit doctor --json` → `"proven": true` |

## 1. Pinned benchmark input: root cause and fix

The failing job was `Real-world benchmark v2` / `correctness` on run `46127710313`, at
`python3 benchmarks/realworld_v2/fetch_inputs.py --vendor …`.

**Root cause.** The fetched bytes were not the pinned archive. The runner's response hashed to
`c471805f…`, while the pinned SHA-256 is
`9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23`. The pinned digest was
never wrong: from this host the pinned URL `https://zlib.net/fossils/zlib-1.3.1.tar.gz`
answers `HTTP 200`, `application/x-gzip`, 1 512 791 bytes, and hashes to the pinned value; the
GitHub release asset `madler/zlib@v1.3.1` is byte-identical (same digest, same size). The old
script had no way to notice any of this: it called `urllib.request.urlretrieve` straight onto
the final path, did not check status, content type, announced size, gzip or tar structure,
had no fallback source, never removed a bad file, and left a corrupt cache in place so every
later attempt failed identically. The CI job log cannot be retrieved from this environment
(no `gh`, and the Actions job-log API answers 403 for these credentials), so the *exact* body
the runner received cannot be characterised further; what it was *not* is established by its
digest.

**Fix** (`benchmarks/realworld_v2/fetch_inputs.py`, rewritten):

* the pinned digest is still the only acceptance gate, and the constant is unchanged;
* each source is downloaded to a temporary file in the vendor directory, checked for HTTP
  status, content type (`text/html` is rejected outright), announced length, completeness
  (full gzip decompression and tar readability, `zlib-1.3.1/` member present), and only then
  atomically promoted with `os.replace` + directory fsync;
* bounded attempts (default 3) and a bounded per-attempt timeout (default 30 s, enforced
  against a monotonic deadline while reading) so a stalled connection cannot hang a job;
* verified fallback: `zlib.net/fossils/…` then the GitHub release asset for the same tag;
* every failed source is reported with final URL, HTTP status, content type, announced and
  read byte counts, received digest and the specific rejection reason;
* a cached archive is verified before use; an invalid one is removed together with any tree
  extracted from it (`corpus.py` only extracts when the tree is absent, so an unverified tree
  would otherwise outlive its archive) and the vendor directory is repaired;
* `--offline` verifies an existing archive without any network call, and refuses with the
  invalid file removed rather than leaving bad bytes behind.

`benchmarks/realworld_v2/test_fetch_inputs.py` (15 tests, all offline) covers a truncated
download, an HTML response, a corrupted cached archive (including its extracted tree), fallback
acquisition, offline success and offline refusal, a structurally valid archive with the wrong
digest, an archive without the expected member, bounded retries, retry success, and the pinned
constants themselves. `python3 -m unittest discover -s benchmarks/realworld_v2 -p 'test_*.py'`
passes. A live run on this host fetched and verified the pinned archive, then a deliberately
corrupted copy was removed by `--offline` (exit 1) and repaired by an online run (exit 0,
digest restored).

## 2. Actual hard-kill recovery

The Phase AF harness reported `SKIP` for the hard-kill arm, and the integration test
`interrupted_restore_intent_refuses_hit` plants a synthetic intent file rather than surviving
a real kill. Phase AF1 implements the experiment as
`linux_integration::hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit`, which:

1. records a real two-output command (`benchmarks/realworld/repro/two_outputs.c`);
2. gives both destinations a different pre-state of the same guarded class so the restore must
   apply both;
3. starts the reusing run in its own process with a marker-file handshake
   (`TRACEJIT_TEST_RESTORE_PAUSE_PATH` + `TRACEJIT_TEST_RESTORE_PAUSE_MARKER`) that blocks after
   the first output is applied and before the second — deterministic, not a sleep;
4. asserts the durable intent exists and the workspace is genuinely half-restored (first output
   applied, second untouched);
5. sends `SIGKILL` and asserts the intent survived it;
6. restarts: reuse is refused with the interrupted-restore reason, and the retrace restores the
   correct workspace;
7. runs once more and asserts reuse succeeds again.

The same sequence is available standalone as `scripts/phase_k4_restore_fault.sh`, which now
prints `RESULT phase-k4-hard-kill-partial-state PASS`, `RESULT phase-k4-hard-kill-recovery
PASS` and `RESULT phase-k4-post-recovery-reuse PASS` instead of `SKIP`.

**Two defects the experiment found, and their fixes.**

* *Product: an interrupted restore leaked its hard-link backups.* Backups are created in the
  destination's directory before the apply loop; a killed process never drops them, so the
  destination keeps `nlink = 2` and `validate_output_precondition` refuses it forever after —
  the retrace re-records the path as a non-restorable output and later reuse is impossible.
  The intent now records the backup paths (`RestoreIntent.backups`, optional for legacy
  markers), the successful path drops the backups before clearing the intent, and the
  recovery path unlinks the backups named by an intent whose writer is provably gone. Net
  effect: after a hard kill, the next run refuses the HIT, retraces to correct bytes, leaves
  no TraceJIT-owned files behind, and the following run reuses.
* *Harness: stdin is part of the execution identity.* The shell harness's discovery run
  inherited the caller's stdin pipe while the backgrounded run got `/dev/null` from a
  non-interactive shell, so the recorded and reusing executions legitimately had different
  identities and the "HIT" was a MISS. Every invocation in both harnesses now pins   stdin to `/dev/null`, and the shell wrapper also closes descriptors ≥ 3 deterministically with
  `os.closerange` instead of racing a `/proc/self/fd` shell loop. Neither hook changes the
  cache identity. As of Phase AF1 that was done by excluding every `TRACEJIT_TEST_*` variable
  from `lookup_key` and from the discovered environment effects (verified by an experiment that
  adds the hook only to the second run and still reuses). **Superseded by Phase AF2:** a
  prefix-wide exclusion is unsound for application-visible variables, so the exclusion is now a
  closed list of supervisor-only knobs that are *removed from the traced command's environment*
  before the identity is computed (`docs/PHASE_AF2_REPORT.md`).

**A third defect, found by hosted CI after the first push.** The PR-triggered
`cargo test --workspace` run (which the push-triggered run of the same commit passed) failed
`tests::concurrent_restores_of_one_record_all_produce_the_cached_bytes` with
`OutputPrecondition { reason: "the current output has multiple hard links" }`: four threads
restoring one record each created a backup link to the same destination, and the precondition
check then refused a destination another thread had just linked. This is a pre-existing race that
the push arm's scheduling did not hit; it is now fixed by holding an exclusive `flock` on
`restore.lock` for the whole restore (validate → stage → backup → apply → cleanup), which also
keeps the new intent/backup cleanup from interleaving with another restore. `libc` was promoted
from a dev-dependency to a dependency of `tracejit-cache` for that call; the lockfile is unchanged
because the crate was already in the graph. 60 consecutive runs of the test pass, and the
lock-free version reproduces the CI failure only under schedule pressure, which is why it escaped
the local suite. The same run also exposed a wrong substring in a new Python test
(`"outcome verified; source fallback"`; the diagnostic prints `source fallback; … outcome
verified`), fixed and verified with `python3 -m unittest discover -s benchmarks/realworld_v2`.

**Audit of the earlier injection tests.** `toctou_pre_restore_recheck_deoptimizes_instead_of
_false_hit` asserts the hook overwrote the input, so the pre-restore pass provably ran;
`a_mutation_before_candidate_loading_that_is_restored_is_a_sound_hit` asserts the resulting
`Reused` kind; the readdir-failure regression passes the fault through the fixture binary's own
`getenv`, and its assertions fail if the hook is not observed; the CAS-mutation hooks are
`cfg(test)`-only unit tests whose assertions fail closed. The one test that never proved its
path was reached was the Phase AF hard-kill arm, which is why it said `SKIP`; it is now a real
experiment. **Multi-output restoration is still not crash-atomic** — the workspace really is
mixed until the next run refuses and re-executes.

## 3. Enforcement lifecycle

`python3 benchmarks/phase_af/enforcement_lifecycle.py --assert-capability` passes with all
**11/11 assertions**: read-only arm `GUARDED → Executed → candidate → PROVEN → Reused
(PROVEN) → mutation → Executed (PROVEN)`, producer arm `GUARDED → Reused (unproven) → UNKNOWN
under --enforce → no reuse, never labelled PROVEN`. `.github/workflows/phase-ae-environment.yml`
now runs this probe (with `--assert-capability` and an uploaded artifact) on every push and PR,
so hosted CI exercises the full lifecycle, not only the older two-invocation environment probe.
The producer-command refusal regression remains in the suite. `PROVEN` means seccomp and
Landlock were installed for that execution; it is not a proof of equivalence.

## 4. Correctness gates

| gate | command | result |
| --- | --- | --- |
| formatting | `cargo fmt --all -- --check` | PASS |
| lints | `cargo clippy --workspace --all-targets --all-features -- -D warnings` | PASS |
| workspace tests | `TRACEJIT_REQUIRE_PROVEN=1 cargo test --workspace` | PASS — 19 suites, 287 tests, 0 failed |
| Linux integration | included above | PASS — 87 tests, including the new hard-kill experiment |
| differential fuzzing | `benchmarks/differential/fuzz.py --seed {7,29,20261110}` | PASS ×3, 0 incorrect hits, 120 cases each; evidence in `benchmarks/results/phaseaf1/differential/` |
| restore fault injection | `scripts/phase_k4_restore_fault.sh` | PASS — soft fail (injected reason asserted) and hard kill (partial state, refusal, recovery, later reuse) |
| Python state-machine check | `python3 scripts/modelcheck/check_state_machines.py` | PASS |
| TLA⁺ — `reuse_hit` | `tlc2.TLC -config reuse_hit.cfg -deadlock reuse_hit.tla` | PASS — 9 states generated / 9 distinct, no error |
| TLA⁺ — `restore_crash` | `tlc2.TLC -config restore_crash.cfg -deadlock restore_crash.tla` | PASS — 16 generated / 14 distinct over 2 outputs; `TypeOK`, `SoftFailSafe`, `ExposeSafe`, `KillNotExpose` hold |
| dependency audit | `cargo audit` | PASS — 110 crates, 0 vulnerabilities (cargo-audit 0.23.0, advisory DB 1571 entries) |
| publication tables | `build_tables.py --check --emit paper/tables` | PASS — 8/8 tables, 0 problems |
| table integrity | `benchmarks/phase_af/test_tables.py` | PASS — 10 tests |
| version consistency | `scripts/check-version-consistency.sh` | PASS (`0.3.0-alpha.1`) |
| enforcement lifecycle | `enforcement_lifecycle.py --assert-capability` | PASS — 11/11 assertions |
| paper compile | `tectonic -X compile main.tex` | PASS — 15 pages, no undefined citation or reference, no overfull box |

Named regressions the mission asks for are present and passing inside the integration suite:
corrupted-object recovery (`corrupted_objects_are_repaired_and_reuse_resumes`,
`a_corrupted_cached_output_fails_closed`), same-timestamp rewrite
(`metadata_preserving_program_reuses_and_replays_mode_and_times` and the Phase AC ledger),
rename-source (`rename_source_bytes_are_an_input_even_when_the_source_is_recreated`), stale
archive (Phase AC evidence), post-validation TOCTOU (`toctou_pre_restore_recheck_deoptimizes_
instead_of_false_hit`, Phase AE race probe), and concurrency
(`concurrent_identical_runs_neither_fail_nor_reuse_unsafely`,
`concurrent_cache_reads_all_reuse_the_same_result`,
`concurrent_inherited_descriptor_replacements_are_refused`).

`restore_crash.tla` had no TLC configuration; `docs/research/formal/restore_crash.cfg` supplies
one (`INIT`/`NEXT` and the four invariants, two outputs) so the maintained model is executable.
The Python state-machine checker is a separate check, not a substitute for TLC; both ran.

Still **not executed**: independent external reproduction (no third-party operator exists), and a
competitive re-measurement of Firebuild/ccache (neither is installed on this host; Phase AE's
numbers are cited with their own commit and host).

## 5. Paper

Compiled with `tectonic 0.15.0` (no system TeX Live is installable without root here) and
inspected page by page as rendered images. Corrections made in this phase:

* **missing table**: `tables/break_even` was referenced by the text but never `\input`, which
  is why a `??` reference survived every earlier compile. It is now included, and all eight
  tables have resolved labels;
* **tables ran past the margin**: the generated LaTeX now scales a numeric table only when it
  is wider than the line (so the competition table is no longer shrunk to illegibility: it wraps
  its workload column instead) and wraps text-heavy columns with `p{}`/ragged-right cells and
  invisible break points inside long identifiers. Overfull boxes: **zero**;
* **abstract corrected**: it no longer implies that all reuse requires an audited libc. Native
  reuse needs no audited build; it is simply rare because a program that reads allocator entropy
  is refused. `allocator-entropy-v1` is the separate controlled tier bound to one audited
  `glibc` build;
* **bibliography corrected** against the primary sources: the Firebuild author was wrong
  (maintainer is Balint Reczey, not "Ákos Dudás"), the Vesta entry was wrong (it is SRC
  *Research Report 168*, March 2001, by Heydon, Levin, **Mann** and Yu — not TN 1998-006), and
  ccache credits Tridgell and Rosdahl. All 12 cited entries were checked; the detailed table is
  in `docs/FINAL_SKEPTICAL_REVIEW.md`.

Two underfull (loose) lines remain in the artifact-availability list; they are cosmetic and
are not overfull boxes. `paper/README.md` and `paper/Makefile` document the tectonic target
(`make pdf-tectonic`) alongside the LaTeX one. Deliverables: manuscript source, compiled PDF
(`paper/main.pdf`), bibliography (`paper/refs.bib`), generated tables, a poster outline
(`docs/POSTER_OUTLINE.md`) and a skeptical review (`docs/FINAL_SKEPTICAL_REVIEW.md`). The
manuscript is a preprint and is **not peer-reviewed**.

## 6. Release candidate

Built from a fresh clone of the candidate commit `713ea02435e687f2d01e4c65c133650b386a546e`
with `git status --porcelain` empty (`working_tree_dirty: false` in the manifest, whose
`release.commit` is that SHA). Archive member digests all match the manifest (13/13, 0
mismatches), the binary inside the archive is `0c21437d…` (7 848 984 bytes), `sha256sum -c
SHA256SUMS` passes, and the SBOM lists 110 components. This artifact supersedes one built from
`2373806` before hosted CI exposed the concurrent-restore race; that earlier build must not be
published.

```
7c803925467a7434ef02ffe88de675a85b7ed5fb3b189ebae4aa2922946e4559  tracejit-v0.3.0-alpha.1-x86_64-unknown-linux-gnu.tar.gz
1a02ba182cfae64f422fc95edd33d8bb2626daa4669ce80bf9aecd31c11f8a58  RELEASE_MANIFEST.json
6464cbc4c63799a2ddc81e838cb63e635d83a4550ef36233953073347de8573d  sbom.cdx.json
7fa877fd13c6fafea78f4afb361ffe57c3281efebcf87423c478ac5f2ac99baa  SHA256SUMS
```

Clean install from that archive passed every step (install, checksum, version, help, doctor,
`proven-capability` with Landlock ABI 8, cache init, cold execution, warm hit, mutation deopt,
nondeterministic refusal, concurrency, uninstall/reinstall). The installer failure paths passed
(tampered archive refused, truncated archive refused, unpublished version refused). Nothing is
tagged, published or uploaded. Full detail: `docs/RELEASE_QUALIFICATION_V03.md` §2–§3.

## 7. Remaining limitations (unchanged, and now also stated in public docs)

* Native reuse eligibility is low (2/49 censused workloads); the controlled contract raises it
  to 12/49 and 19/49 on an audited `glibc` build.
* The validation-to-restore race is real: a writer that mutates an input after the single guard
  pass can still cause stale bytes to be served (`docs/TOCTOU_CORRECTNESS_BOUNDARY.md`).
* Restored outputs keep their recorded timestamp, so a downstream `make`/`ar` can consider an
  archive up to date (`docs/OUTPUT_RESTORE_SEMANTICS.md`).
* Artifact producers cannot currently be promoted to `PROVEN` under enforcement.
* Multi-output restoration is not crash-atomic; recovery is refuse-and-retrace.
* All timing comes from one host and one operator; there is no independent third-party
  reproduction.

## 8. Verdict

Every release gate listed in the Phase AF1 mission is satisfied on this tree except the two
that cannot be satisfied from inside the project: an independent external reproduction, and a
Firebuild/ccache re-measurement on this host. CI status for the pushed head, and the PR merge
state, are recorded in the final handoff because they depend on repository permissions this
environment does not hold.
