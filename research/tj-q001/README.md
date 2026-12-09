# TJ-Q001: post-merge correctness qualification

Qualification of the merged TraceJIT output-permission implementation (PR #79, merge commit
`3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994`) against
the original observation-completeness acceptance campaign, the original revision 2–5 differential
corpora, and the named production regression tests.

**Decision: PASS**, bounded to the tested population. Read `qualification-report.md` for the result
and its limits, `PROTOCOL.md` (including amendment 1) for the frozen protocol, `claim-ledger.md` for
claim-to-evidence binding, `contract-reconciliation.md` for the documentation check, and
`decision-delta.json` for every record compared with the previously qualified campaign.

## What was measured

| Quantity | Result |
| --- | --- |
| Qualified binary | `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770` |
| Campaign records | 111 (109 distinct specifications), 108 verified, 3 partial |
| Supported-contract incorrect hits | 0 |
| Planted boundary mismatches detected | 4 of 4 |
| Differential corpora (revisions 2–5) | 30 trials: 28 sound, 2 capability skips, 0 failures |
| Minimal / umask trials | 14 of 14 and 6 of 6 sound (exact inventories, recomputed) |
| Required production tests by exact identity | 15 of 15, one executed test each, exit 0 |
| Earlier group filters (supplementary) | 39 tests in 7 groups, 0 failed, 0 skipped |
| Verified positive hits | 26 (15 read-only, 1 output-producing `RESTORE-10`) |
| Historical outcome changes | 5, all non-hit to non-hit, all `ineligibility_reporting`, `RENAME-04` resolved |
| Evidence verifier | 54 gates passed; 11 of 11 tampered copies rejected |
| `cargo fmt` / strict Clippy (1.100.1 and 1.89.0) | exit 0 |

## Reproduce

A clean checkout of the pinned commit is required; the qualification must not use an older binary.

```sh
git worktree add --detach /tmp/tj-q001 3fe2d39995b2dd7aff7bf18b83504cdc00822c29
cd /tmp/tj-q001 && cargo build --release --locked -p tracejit-cli
target/release/tracejit doctor --json                      # expect "proven": true

# original campaign, unchanged harness and matrix, own output directory
python3 research/p0/campaign/run_campaign.py \
  --matrix research/p0/campaign/matrix_v2.json \
  --out-dir <repo>/research/tj-q001/evidence/campaign

# mandatory trials (all --expect sound --trials 2)
python3 research/p0/campaign/minimal_repro.py --expect sound --trials 2 \
  --out <repo>/research/tj-q001/evidence/regressions/minimal.json
python3 research/p0/campaign/umask_return_repro.py --expect sound --trials 2 \
  --out <repo>/research/tj-q001/evidence/regressions/umask.json

# the original differential corpora, run from the pinned worktree
for revision in 2 3 4 5; do
  python3 research/p0/campaign/revision${revision}_repro.py --expect sound --trials 2 \
    --out <repo>/research/tj-q001/evidence/differential/revision${revision}.json
done

# fifteen required tests by exact identity (one log and exit code per identity)
bash research/tj-q001/run_mandatory_tests.sh /tmp/tj-q001

# verification and tampering tests
python3 research/tj-q001/verify.py --study research/tj-q001 --write-delta \
  --binary /tmp/tj-q001/target/release/tracejit
python3 research/tj-q001/test_verify.py
```

`verify.py` re-derives every reported quantity from the raw records and exits non-zero if a stored
verdict is not reproducible, an inventory is not exact, a focused test has no exit code or executed no
test, a positive control is missing, or a historical change has no named mechanism. Without
`--binary` it verifies the committed evidence only and records that the executable was not
authenticated; the committed hash is never presented as authentication of absent bytes.

## Evidence layout

| Path | Contents |
| --- | --- |
| `evidence/campaign/` | original campaign `results.jsonl`, `summary.json`, `environment.json`, `predictions.json` |
| `evidence/differential/revision{2,3,4,5}.json`, `.log` | the original revision 2–5 corpora on the qualified binary, with provenance and skips |
| `evidence/regressions/minimal.json`, `umask.json` | 14 minimal and 6 umask trials with provenance |
| `evidence/regressions/focused/` | 15 required test identities: one log, one exit code and the single-test summary each, plus `provenance.json` |
| `evidence/regressions/focused-groups/` | the earlier 7 broad-filter logs (39 tests), kept as supplementary evidence only |
| `evidence/environment/` | source, binary hash, toolchain, kernel, libc, privileges, filesystem, `doctor --json` |
| `evidence/gates/` | `cargo fmt` and strict Clippy logs |
| `evidence/verification.json` | independent accounting, 54 gates, binary authentication mode |
| `evidence/earlier-regressions/` | the earlier targeted minimal/umask records, kept for comparison and never counted as a measurement of the pinned commit |
| `evidence/verifier-tamper-tests.json` | the 11 rejected tampered copies and the accepted control |
| `evidence/hashes.json` | SHA-256 of every study and evidence artifact |

Historical evidence under `research/p0/campaign/raw/` and `research/tj-r001/` was read only and is
unmodified.
