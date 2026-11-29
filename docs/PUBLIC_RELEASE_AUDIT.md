# Public-release audit — v0.3.0-beta.1

What was checked before proposing the beta as public, with the commands and the results. Anything
not checked is listed as not checked at the end; an audit that claims more than it ran is worse than
no audit.

## 1. Scope

- 1,335 tracked files, 344 commits (`git rev-list --all --count`), no submodules (`.gitmodules`
  absent), no Git LFS objects.
- The working tree is clean apart from intentional release preparation; the release artifact is built
  from a clean checkout of the merged revision (see `docs/RELEASE_QUALIFICATION_V03.md` §11).

## 2. Secrets

Patterns searched over every tracked file (`git ls-files`):

```
AKIA[0-9A-Z]{16}                     gh p_/github_pat_ tokens
sk-[A-Za-z0-9]{20,}                  -----BEGIN … PRIVATE KEY
aws_secret_access_key                password = "…"
```

**Result: 0 credentials.** The scan was re-run at the final revision. Its only match is this section
itself, which lists the pattern names as text (`docs/PUBLIC_RELEASE_AUDIT.md`: `aws_secret_access_key`),
and the history scan (`git log --all -p`) returns that same single self-match. No `.env`, `.dev.vars`,
key file, keystore or credential blob is tracked (`.gitignore` covers build output; environment files
are never searched by the repository tooling and none is tracked), so the history does not contain a
credential that the current tree no longer shows.

CI uses the implicit `GITHUB_TOKEN` (`permissions: contents: read` on the release workflow), and no
workflow embeds a literal token. The packaging scripts read no credentials.

## 3. Personal information

- Email addresses in tracked files: 0 outside package/tool names (`@types`, `@v1`, `example.com`
  filters). The repository's git history contains the committer identity of its author, which is
  already public on GitHub and is not changed by this release.
- Home-directory paths: the only `/home/...` strings are GitHub Actions runner paths inside
  immutable benchmark evidence (`/home/runner/work/tracejit/tracejit/...`). They identify no person
  and were **not edited**: benchmark evidence is historical and immutable.
- No hostnames of a personal machine, no IP addresses, no SSH keys, no usernames of third parties.

## 4. Obsolete or exaggerated claims

| where | before | correction |
| --- | --- | --- |
| `docs/PAPER_CLAIMS_LEDGER.md` §4 | "`bzip2 … ~5.6×` faster than native" marked supported | restated as `≈5.22×` with the arithmetic (`2846.7/545.3`), the superseded `5.6×` named as arithmetic drift, and the separate Firebuild-re-execution comparison pointed at its own document |
| `PROJECT_STATE.md`, `docs/PHASE_AF2_REPORT.md`, `crates/tracejit-cache` | `restore.lock` described as "host-wide" | corrected to `<cache root>/restore.lock`; the scope statement explains why that is sufficient and what it does not cover |
| `docs/PHASE_AF2_REPORT.md` | recovery validated a backup by name shape | §6 records the defect and the identity-checked replacement; the old text is superseded in place |
| `README.md` | "atomic restore" implied by a flat statement of what holds | the safety table now separates "cached objects re-hashed" from "atomic restore of multiple outputs under `SIGKILL`", which explicitly does not hold |
| `PROVEN` descriptions | opportunistically implied equivalence | every public statement now says "the policy was installed and the execution observed under it", and `README.md` §6 puts "execution equivalence" in the does-not-hold column |
| competitive claims | Firebuild presented as unable to cache in general | qualified per workload, with the losses in the same table as the wins (`README.md` §5, release notes) |
| `0.3.0-alpha.1` in current-release documents | stale after the rename | updated to `0.3.0-beta.1`; phase reports and `docs/RELEASE_NOTES_V0.3.0-ALPHA.1.md` keep the historical name because they record that candidate |
| `README.md` §3 quick start | `tracejit run -- echo hello` promised a `Reused` second run, and `tracejit explain -- <command>` was not a valid invocation | verified on a fresh `HOME` with the installed archive: coreutils such as `echo` and `cat` read entropy during startup and are `NONDETERMINISTIC`, so the quick start now uses `/bin/true` (Executed, then Reused) and `tracejit explain` with no argument |

Claims that were already retracted stay retracted and are not revived: general replay-speed
superiority over Firebuild, "wins the artifact niche outright", and any "atomic"/"race-free"
description of reuse.

## 5. Generated files and repository weight

- No `target/`, `dist/`, `node_modules/`, `__pycache__/`, object files, archives or build output is
  tracked. `dist/` is ignored and the release artifact is attached to a release, not committed.
- `paper/main.pdf` (124 KB) is tracked deliberately: it is the readable form of the paper and is
  rebuilt from `paper/main.tex` in the same change that edits the source.
- The largest tracked file is `benchmarks/results/phaseae/matrix.json` (10.3 MB). It is raw
  evidence referenced by `docs/PHASE_AE_REPORT.md`; it is kept because deleting it would make a
  published measurement unreproducible. Total repository size is ~5 MB of pack data.
- Benchmark fixtures that are build products are ignored; the C sources ship and are compiled by
  the harness.

## 6. Public accessibility

| item | location | accessible |
| --- | --- | --- |
| paper source and PDF | `paper/main.tex`, `paper/main.pdf`, `paper/tables/` | in the repository |
| raw evidence | `benchmarks/results/**`, `benchmarks/releases/**` | in the repository |
| benchmark scripts | `benchmarks/**/*.py`, `benchmarks/*.sh`, `scripts/*.sh` | in the repository |
| reproducibility instructions | `docs/REPRODUCTION_PACKAGE.md`, `docs/BENCHMARK_REPRODUCTION.md`, `docs/EXTERNAL_BENCHMARK_REPRODUCTION.md` | in the repository |
| research rules | `docs/RESEARCH_GUIDELINES.md`, `CONTRIBUTING.md` | in the repository |
| open research proposals | `docs/RESEARCH_PROPOSALS.md` (five experiments, none started) | in the repository |
| release evidence and digests | `docs/RELEASE_QUALIFICATION_V03.md` §11–§12 | in the repository |
| roadmap and branch policy | `ROADMAP.md` | in the repository |

No document is behind a request form, a mailing list or an external service. Nothing in the release
depends on a private dataset: the benchmark inputs are generated or digest-pinned and fetched by
committed scripts (`benchmarks/realworld_v2/fetch_inputs.py`).

## 7. Historical evidence left untouched

- `benchmarks/results/**`, `benchmarks/releases/v0.2.0-beta.1/**`, `docs/final/**`, and the phase
  reports' measurements were not edited. This release adds a superseding section
  (`docs/PHASE_AF2_REPORT.md` §6) instead of rewriting §1–§5, and marks §2 of
  `docs/RELEASE_QUALIFICATION_V03.md` superseded rather than deleting it.
- The `v0.2.0-beta.1` tag, its archive and its digests are unchanged.

## 8. Not checked

- Third-party dependency licences: `cargo audit` reports no vulnerabilities (110 crates), but a
  full licence-compatibility review was not performed; the workspace's own crates are
  `Apache-2.0 OR MIT`.
- Binary-level inspection of the release artifact (symbols, embedded paths): not performed. The
  manifest records the toolchain and member digests.
- GitHub repository settings (branch protection, secret scanning, Dependabot): not visible from
  this environment and not asserted here.
- Whether any *fork* or *cache* outside this repository holds an older copy: outside the audit's
  reach.
