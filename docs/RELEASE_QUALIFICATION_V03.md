# v0.3.0-alpha.1 release qualification

Proposed release: `0.3.0-alpha.1`, renamed `0.3.0-beta.1` before publication, **research
prerelease, qualified but not published.** The published `v0.2.0-beta.1` tag and its evidence are
untouched. This file records what was actually executed, on what tree, with what result; anything
not executed is listed as not executed.

**§11 is the current, publishable artifact and §12 is the command list for publishing it.** §2, §8
and §9 describe earlier builds and are kept only as history; none of them may be published.

The Phase AF packaging run used a dirty working tree and qualified only the pipeline. Phase AF1
rebuilt everything below from a fresh checkout of the committed candidate.

| item | value |
| --- | --- |
| source commit the artifact was built from | `713ea02435e687f2d01e4c65c133650b386a546e` (branch `research/phase-af`) |
| checkout | fresh `git clone` of a bundle of that commit, `git status --porcelain` empty, `git rev-parse HEAD` equal to the commit above |
| working tree at packaging time | **clean** (`working_tree_dirty: false` in the manifest) |
| host | Ubuntu 24.04.5 LTS, kernel 7.0.0-38-generic, glibc 2.39-0ubuntu8.12, x86_64, 4 vCPU |
| toolchain | rustc 1.100.1 (20ddd0171 2026-11-25), cargo 1.100.1 (3acc79c0c 2026-11-05) |
| release profile | `--release`, workspace default |
| artifact | `tracejit-v0.3.0-alpha.1-x86_64-unknown-linux-gnu.tar.gz` |

A documentation-only follow-up commit records this table; the artifact's own manifest names
`713ea02` as its source revision, which is the authoritative statement. An earlier artifact was
built from `2373806` and superseded after hosted CI found a concurrent-restore race (fixed in
`713ea02`); its digests are not reproduced here because that build must not be published.

## 1. Version sources

| source | value | check |
| --- | --- | --- |
| `VERSION` | `0.3.0-alpha.1` | authoritative |
| `Cargo.toml` `[workspace.package] version` | `0.3.0-alpha.1` | equal to `VERSION` |
| crate manifests | `version.workspace = true` | inherit |
| built binary `--version` | `tracejit 0.3.0-alpha.1` | matches |
| archive `VERSION` member | `0.3.0-alpha.1` | matches |
| `RELEASE_MANIFEST.json` `release.version` / `release.tag` | `0.3.0-alpha.1` / `v0.3.0-alpha.1` | matches |
| `scripts/check-version-consistency.sh` | PASS | run on the clean checkout before packaging |

## 2. Artifact contents and digests

```
7c803925467a7434ef02ffe88de675a85b7ed5fb3b189ebae4aa2922946e4559  tracejit-v0.3.0-alpha.1-x86_64-unknown-linux-gnu.tar.gz
0c21437d6d82fdf8028d9020bdf9f6ae12639d8c7db338f3b8fa2a65aea27e8d  tracejit (inside the archive, 7 848 984 bytes)
1a02ba182cfae64f422fc95edd33d8bb2626daa4669ce80bf9aecd31c11f8a58  RELEASE_MANIFEST.json
6464cbc4c63799a2ddc81e838cb63e635d83a4550ef36233953073347de8573d  sbom.cdx.json
7fa877fd13c6fafea78f4afb361ffe57c3281efebcf87423c478ac5f2ac99baa  SHA256SUMS
```

Archive members (17 entries, 13 files plus the `docs/` directory): `tracejit`, `VERSION`,
`README.md`, `CHANGELOG.md`, `RELEASE_NOTES.md`, `SAFETY.md`, `SECURITY.md`, `ARCHITECTURE.md`,
`LICENSE-APACHE`, `LICENSE-MIT`, `RELEASE_MANIFEST.json`, `sbom.cdx.json`, `docs/INSTALL.md`,
`docs/LIMITATIONS.md`, `docs/BENCHMARK_REPRODUCTION.md`.

* **Member verification**: the archive was extracted and every one of the 13 member digests and
  sizes compared with the manifest's `artifacts` list — **0 mismatches**; the extracted `tracejit`
  binary's SHA-256 equals `build.binary_sha256`; `sha256sum -c SHA256SUMS` passes for the archive,
  the manifest and the SBOM.
* **Manifest**: `release.commit` = `713ea02…`, `release.branch` = `research/phase-af`,
  `release.working_tree_dirty` = `false`, `release.tag` = `v0.3.0-alpha.1`,
  `dependencies.lockfile_sha256` = `4b972c4f…` (110 locked packages), plus toolchain, target and
  per-member digests.
* **SBOM**: CycloneDX 1.5, **110 components**, each with name and version.
* **Licenses**: both license files ship; the workspace declares `Apache-2.0 OR MIT`.
* **Reproducible binaries**: **not claimed.** `reproducibility.byte_for_byte_claimed` is `false`
  in the manifest. No second-build comparison was run, so nothing about byte equality is asserted.

## 3. Installer and fresh-user path

`scripts/clean-install-verify.sh` installed from the archive only (never the development binary)
into a temporary prefix and `HOME`, on the qualified host:

```
RESULT install PASS
RESULT checksum PASS
RESULT version PASS (tracejit 0.3.0-alpha.1)
RESULT help PASS
RESULT doctor PASS
RESULT proven-capability PASS (landlock abi 8)
RESULT cache-init PASS
RESULT cold-execution PASS
RESULT warm-hit PASS
RESULT mutation-deopt PASS
RESULT nondeterministic-refusal PASS
RESULT concurrency PASS
RESULT uninstall-reinstall PASS
RESULT clean-install PASS
```

`scripts/test-install-release.sh` exercised the failure paths against the same archive:

* a tampered archive is rejected (`checksum mismatch; refusing to install`);
* a truncated archive is rejected (`gzip: unexpected end of file`, `tar: Unexpected EOF`);
* installing an unpublished version by version number is refused
  (`v0.3.0-alpha.1 is not published`);
* `installer test passed`.

The distribution directory's `SHA256SUMS` still verifies after the failure-path run.

## 4. Unsupported-platform handling

`doctor` refuses non-Linux, non-x86_64 and missing `ptrace`, and the packaging script refuses to
build an archive off Linux x86_64. Not exercised: no macOS/Windows/AArch64 host was available, so
the refusal text is covered by unit tests only.

## 5. Gates on the candidate commit

Run in the working tree whose commit is the candidate (the artifact's own tree is the clean clone
of the same commit, used for build, packaging and install).

| gate | command | result |
| --- | --- | --- |
| formatting | `cargo fmt --all -- --check` | PASS |
| lints | `cargo clippy --workspace --all-targets --all-features -- -D warnings` | PASS |
| workspace tests | `TRACEJIT_REQUIRE_PROVEN=1 cargo test --workspace` | PASS — 19 suites, 287 tests, 0 failed |
| Linux integration | included above | PASS — 87 tests, including the hard-kill experiment |
| differential fuzzing | `benchmarks/differential/fuzz.py --seed {7,29,20261110}` | PASS ×3, 120 cases each, 0 incorrect hits |
| restore fault injection | `scripts/phase_k4_restore_fault.sh` | PASS — soft fail and hard kill (partial state, refusal, recovery, later reuse) |
| model state machine | `python3 scripts/modelcheck/check_state_machines.py` | PASS |
| TLA⁺ `reuse_hit` | `tlc2.TLC -config reuse_hit.cfg -deadlock reuse_hit.tla` | PASS — 9 states / 9 distinct, no error |
| TLA⁺ `restore_crash` | `tlc2.TLC -config restore_crash.cfg -deadlock restore_crash.tla` | PASS — 16 generated / 14 distinct, no error |
| dependency audit | `cargo audit` | PASS — 110 crates, 0 vulnerabilities (1571 advisories) |
| enforcement lifecycle | `python3 benchmarks/phase_af/enforcement_lifecycle.py --assert-capability` | PASS — 11/11 assertions |
| sandbox policy tests | `cargo test -p tracejit-sandbox` | PASS — 8 tests, none skipped |
| publication tables | `build_tables.py --check --emit paper/tables` | PASS — 8/8 tables, 0 problems |
| table integrity tests | `test_tables.py` | PASS — 10 tests |
| version consistency | `scripts/check-version-consistency.sh` | PASS (`0.3.0-alpha.1`) |
| paper | `tectonic -X compile main.tex` | PASS — 15 pages, no undefined reference or citation, no overfull box |
| packaging (clean tree) | `scripts/package-release.sh` | PASS — `dirty: false`, `commit: 713ea02` |
| clean install | `scripts/clean-install-verify.sh` | PASS, all steps |
| installer failure paths | `scripts/test-install-release.sh` | PASS |

### Not executed, and therefore not claimed

| gate | reason |
| --- | --- |
| Firebuild/ccache competitive re-measurement | neither tool is installed on this host; Phase AE's numbers are cited as historical evidence with their own commit |
| independent external reproduction | no third-party operator exists; not achievable from inside the project |
| bit-for-bit reproducible build | not attempted; the manifest explicitly does not claim it |

## 6. CI

The Phase AF head (`7cdb0a6`) had successful CI push, CI PR and environment workflows, and a
**failing** real-world benchmark v2 at `fetch_inputs.py --vendor`. The failing job's log is not
retrievable here (no `gh`, and the job-log API returns 403 for these credentials), but the failure
was a digest mismatch — the fetched bytes were not the pinned archive — and the downloader had no
validation, fallback or cleanup, so it failed identically forever. §1 of
`docs/PHASE_AF1_REPORT.md` records the root cause and fix.

Workflow conclusions for the Phase AF1 head pushed after this file was written are recorded in the
final handoff and in `docs/PHASE_AF1_REPORT.md` §7; a job that is skipped is not counted as passed.

## 7. Publication decision

Nothing was published, tagged, or uploaded. The prerelease is prepared for an explicit human
decision. Before publishing:

1. confirm the final head's CI (all required workflows green, none skipped);
2. publish the prerelease explicitly (`v0.3.0-alpha.1`) and attach exactly the four files whose
   digests appear in §2;
3. verify the install from the published URL rather than from the local distribution directory;
4. use §8: the artifact has been rebuilt from the Phase AF2 source revision `7ceb0dd`, so §8's
   digests and its source revision supersede §2, which is kept only as history.

## 8. Phase AF2 rebuild (current artifact; supersedes §2)

The Phase AF1 artifact was built from `713ea02`, which predates the Phase AF2 correctness patch
(sound environment identity, write-ahead restore intent). **It must not be published.** The artifact
below was rebuilt from a clean checkout of the Phase AF2 source revision, which is the head of
PR #45.

| item | value |
| --- | --- |
| source commit | `7ceb0dd8138a5695d783aac4cc04d132fdb4ccbb` |
| checkout | `git bundle create` of that commit, fresh `git clone` of the bundle, `git rev-parse HEAD` equal to it, `git status --porcelain` empty |
| working tree at packaging time | **clean** (`working_tree_dirty: false`) |
| binary | 7,856,776 bytes — `f8d85fa2d3a660048eaeb7f2e65a46c5da4d05354f6ea39d9890ff92ad45d95f` |
| archive | 3,046,057 bytes — `2bc526756289888b8d947ed80e0d59865c80e463f83c5e633b45788294c688f7` |
| manifest | `1912377a71b46e81251fc420ef9764ffdfac1d3299a8fcf58faaa68acb39d9ad` |
| SBOM | `6464cbc4c63799a2ddc81e838cb63e635d83a4550ef36233953073347de8573d`, 110 components |
| `sha256sum -c SHA256SUMS` | OK for the archive, the manifest and the SBOM |
| archive members | 15 files, none of them build output, secrets or source maps |
| clean install (`scripts/clean-install-verify.sh`) | 11/11 `RESULT` lines PASS plus `RESULT clean-install PASS` |
| installer failure paths (`scripts/test-install-release.sh`) | PASS — checksum mismatch, truncated archive and unpublished version are refused |
| gate suite | `docs/PHASE_AF2_REPORT.md` §3 (fmt, clippy, 290 workspace tests, 89 Linux integration, six restore boundaries, concurrency under load, fuzz seeds 7/29/20261110, both TLA models, Python model check, `cargo audit`, table integrity, enforcement lifecycle) |
| hosted CI | 7/7 green on this head: CI push `46198884556` / `46199145258`, environment push `46198884601` / `46199145254`, CI PR `46199149622`, benchmark v2 PR `46199149644`, environment PR `46199149639` |

§2's digests describe the superseded AF1 artifact and are kept only as history.

## 9. v0.3.0-beta.1 rebuild (superseded by §11; kept as history)

The release was renamed from the qualified `0.3.0-alpha.1` candidate to `0.3.0-beta.1` after the
release-gate fix in `docs/PHASE_AF2_REPORT.md` §6 (backup ownership). §8's artifact was built from
`7ceb0dd`, which predates that fix, and **must not be published**. This section records the
artifact built from the merged release revision.

| item | value |
| --- | --- |
| source commit | `da18e7554633abaf36db600119a9efa2f8495392` (`main`, the merged PR #45 head) |
| checkout | `git bundle create /tmp/rel.bundle HEAD`, fresh `git clone` of the bundle, local `main` at that commit, `git rev-parse HEAD` equal to it, `git status --porcelain` empty |
| working tree at packaging time | **clean** (`working_tree_dirty: false`, `release.branch` = `main`) |
| host | Ubuntu 24.04.5 LTS, kernel 7.0.0-38-generic, glibc 2.39-0ubuntu8.12, x86_64 |
| toolchain | rustc 1.100.1 (20ddd0171 2026-11-25), cargo 1.100.1 (3acc79c0c 2026-11-05) |
| binary | 7,878,816 bytes — `6c441740a32f5885e60deda53c8d97318e425a65a27abb4ef6b76f7804cf56c1` |
| archive | 3,057,753 bytes — `a162adc7d9554be4673b1fee4c6b016bf10c14208b0713faa11fa97c30e8eb9b` |
| manifest | `f40723c1df0fac72297083814f0b5470a2283a177c0c69bb78f72d976c8f1610` |
| SBOM | `93241cfed75d88168d78b9b30d49dffe965054c0dac6f335ff220d1f4e7c0eaf`, CycloneDX 1.5, 110 components |
| lockfile | `eb4592c1a1181e444aadfddbc44b03a91a01c4e8ee6f7882597f762e3ab2002b`, 110 locked packages |
| `sha256sum -c SHA256SUMS` | OK for the archive, `RELEASE_MANIFEST.json` and `sbom.cdx.json` |
| archive members | 17 entries: 13 files (`tracejit`, `VERSION`, `README.md`, `CHANGELOG.md`, `RELEASE_NOTES.md`, `SAFETY.md`, `SECURITY.md`, `ARCHITECTURE.md`, both licences, `RELEASE_MANIFEST.json`, `sbom.cdx.json`, `docs/{INSTALL,LIMITATIONS,BENCHMARK_REPRODUCTION}.md`) plus the directory entries; no build output, no secrets, no source maps |
| clean install (`scripts/clean-install-verify.sh`) | **14/14 `RESULT` lines PASS plus `RESULT clean-install PASS`** — install, checksum, version, help, doctor, proven-capability (Landlock ABI 8), cache-init, cold execution, warm hit, mutation deopt, nondeterministic refusal, concurrency, uninstall/reinstall |
| installer failure paths (`scripts/test-install-release.sh`) | PASS — checksum mismatch, truncated archive and an unpublished version are all refused; `installer test passed` |
| gate suite | `docs/PHASE_AF2_REPORT.md` §3 plus §6: fmt, clippy, workspace tests, Linux integration (89 + the collision kill), six restore boundaries, concurrency under load, fuzz seeds 7/29/20261110, both TLA models, Python model check, `cargo audit`, table integrity, enforcement lifecycle |
| hosted CI | **9/9 runs succeeded on `da18e75`**, none skipped: CI push `46203591709`, `46203596478`, `46203606955`; Phase AE environment push `46203591691`, `46203596501`, `46203606951`; CI pull_request `46203597213`; Real-world benchmark v2 pull_request `46203597020`; Phase AE environment pull_request `46203597072` |
| hosted CI on the recording commit | `8636b58` (this document only): CI push `46203832533` and Phase AE environment push `46203832424`, both success |

The pull-request runs exist because the same head was also pushed as the PR branch before
the fast-forward; GitHub marks PR #45 merged at `da18e75`.

## 10. Publication checklist for the §9 artifact (superseded by §12; kept as history)

Nothing below was executed against this artifact, and it must not be published: `9f07f7b` added
the pre-existing-empty-directory gate. §12 is the current command list.

```bash
# 1. tag the release revision (annotated or signed, at your option)
git tag -a v0.3.0-beta.1 da18e7554633abaf36db600119a9efa2f8495392 -m "TraceJIT v0.3.0-beta.1 research beta"
git push origin v0.3.0-beta.1

# 2. create the prerelease with exactly the four qualified files
gh release create v0.3.0-beta.1 --prerelease --verify-tag \
  --target da18e7554633abaf36db600119a9efa2f8495392 \
  --title "TraceJIT v0.3.0-beta.1 (research beta)" \
  --notes-file docs/RELEASE_NOTES_V0.3.0-BETA.1.md \
  dist/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu.tar.gz \
  dist/SHA256SUMS dist/RELEASE_MANIFEST.json dist/sbom.cdx.json

# 3. verify the published URL rather than the local directory
gh workflow run "Public install check" -f version=0.3.0-beta.1
```

Attach only those four files. Do not upload the extracted directory, `target/`, or any earlier
`dist/` contents. Do not publish `v0.3.0-alpha.1` or either artifact built from `713ea02` or
`7ceb0dd`: they predate the correctness fixes.

The version is `0.3.0-beta.1` in `VERSION`, the Cargo workspace, the lockfile, the binary, the
archive member and the manifest; `scripts/check-version-consistency.sh` PASS on the clean checkout.

Nothing is published or tagged. Publication requires explicit human approval, and the four files
to attach are the archive, `SHA256SUMS`, `RELEASE_MANIFEST.json` and `sbom.cdx.json` from this
build, at tag `v0.3.0-beta.1` pointing at the source commit above.

## 11. Final rebuild from the ownership-token gate (current artifact; supersedes §2, §8 and §9)

A second release gate was found while writing the beta's safety case: recovery of an interrupted
restore accepted a backup directory on its generated name, owner and mode alone, so an **empty
`0700` directory that merely carried the name** could be removed even though the transaction had not
created it. `9f07f7b` closes that: schema 3 records an unguessable per-directory ownership token
written inside the directory the transaction created, recovery requires that token and requires the
directory to hold nothing but it, and schema-1 and schema-2 markers are consumed without deleting
anything. §9's artifact was built from `da18e75`, which predates the fix, and **must not be
published**.

| item | value |
| --- | --- |
| source commit | `9f07f7b1bad12fdd15691290b69033feff64ed23` (`main`) |
| checkout | `git bundle create /tmp/rel.bundle HEAD`, fresh `git clone` of the bundle, local `main` at that commit, `git rev-parse HEAD` equal to it, `git status --porcelain` empty |
| working tree at packaging time | **clean** (`working_tree_dirty: false`, `release.branch` = `main`) |
| host | Ubuntu 24.04.5 LTS, kernel 7.0.0-38-generic, glibc 2.39-0ubuntu8.12, x86_64 |
| toolchain | rustc 1.100.1 (20ddd0171 2026-11-25), cargo 1.100.1 (3acc79c0c 2026-11-05) |
| binary | 7,897,904 bytes — `5af3330cc48f78c3651564ff540a2128639d3ffc0c5f4e2911b4fb6fe67f4064` |
| archive | 3,064,107 bytes — `4f18e2c53b0d8c1be460ec1db83ea65487684654ba3f28110bb1c772ce68c1cb` |
| manifest | `19edd6854d0248830696767ddf1886da9057e469a06640c01de339b8c1b1ae1f` |
| SBOM | `93241cfed75d88168d78b9b30d49dffe965054c0dac6f335ff220d1f4e7c0eaf`, CycloneDX 1.5, 110 components |
| `SHA256SUMS` | `ae19df1138144772d6ae6cf759043c9c4a3b20013a34b7b03de2eb4fabcd4fcb` |
| lockfile | `eb4592c1a1181e444aadfddbc44b03a91a01c4e8ee6f7882597f762e3ab2002b`, 110 locked packages |
| `sha256sum -c SHA256SUMS` | OK for the archive, `RELEASE_MANIFEST.json` and `sbom.cdx.json` |
| archive members | 13 files; every member's SHA-256 and size equals the manifest's `artifacts` entry — 0 mismatches |
| clean install (`scripts/clean-install-verify.sh`) | **14/14 `RESULT` lines PASS plus `RESULT clean-install PASS`**, including `proven-capability (landlock abi 8)` |
| installer failure paths (`scripts/test-install-release.sh`) | PASS — checksum mismatch, truncated archive and an unpublished version are refused; `installer test passed` |
| gate suite on this tree | fmt PASS; clippy `--workspace --all-targets --all-features -D warnings` PASS; `cargo test --workspace` PASS, 0 failed (1 ignored), including 45 `tracejit-cache` tests and 90 Linux integration tests; `scripts/phase_k4_restore_fault.sh` 3/3 PASS; differential fuzz seeds 7/29/20261110 — 0 incorrect hits; `scripts/modelcheck/check_state_machines.py` PASS; TLA⁺ `reuse_hit` 9/9 and `restore_crash` 38/34, no error; publication tables 8/8 with integrity tests PASS; real-world harness and enforcement lifecycle (11/11) PASS; version consistency PASS (`0.3.0-beta.1`); paper 15 pages, no undefined reference |
| hosted CI on this revision | CI push `46207300833` — success; Phase AE environment push `46207300745` — success |
| hosted CI on the recording commit | recorded in the handoff; it changes documents only |

The recording commit that adds this section is documentation-only, so the tag must point at
`9f07f7b`, the revision the manifest names — not at the recording commit.

## 12. Publication commands (final revision; requires GitHub authentication)

Nothing below has been executed from this workspace: it has no GitHub token, no `gh`, and the
remote accepts anonymous reads only, so a push, a tag and a release could not be created here.
Run these where `gh auth status` succeeds, from a checkout of `main`.

```bash
gh auth status                        # must report a logged-in user

# 1. tag the release revision, not the documentation commit
git fetch origin main
git cat-file -e 9f07f7b1bad12fdd15691290b69033feff64ed23
git tag -a v0.3.0-beta.1 9f07f7b1bad12fdd15691290b69033feff64ed23 \
  -m "TraceJIT v0.3.0-beta.1 research beta"
git push origin v0.3.0-beta.1

# 2. create the prerelease with exactly the four qualified files
gh release create v0.3.0-beta.1 --prerelease --verify-tag \
  --target 9f07f7b1bad12fdd15691290b69033feff64ed23 \
  --title "TraceJIT v0.3.0-beta.1 (research beta)" \
  --notes-file docs/RELEASE_NOTES_V0.3.0-BETA.1.md \
  dist/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu.tar.gz \
  dist/SHA256SUMS dist/RELEASE_MANIFEST.json dist/sbom.cdx.json

# 3. verify the published files, not the local directory
gh release download v0.3.0-beta.1 -p SHA256SUMS -p 'tracejit-*.tar.gz' -D /tmp/published
(cd /tmp/published && sha256sum -c SHA256SUMS)
gh workflow run "Public install check" -f version=0.3.0-beta.1
gh run watch

# 4. only once the release exists, drop the pending-publication wording
#    README.md §3 ("the only path until the beta is published", "Once v0.3.0-beta.1 is published"),
#    docs/INSTALL.md, docs/RELEASE_NOTES_V0.3.0-BETA.1.md ("once published") and PROJECT_STATE.md
#    ("Unpublished").
```

Attach only those four files. Do not upload the extracted directory, `target/`, or any earlier
`dist/` contents, and do not publish `v0.3.0-alpha.1` or the artifacts built from `713ea02`,
`7ceb0dd` or `da18e75`.
