# TJ-Q001: post-merge correctness qualification

Qualification of the merged TraceJIT output-permission implementation (PR #79, merge commit
`3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994`) against
the original observation-completeness acceptance campaign and the specified regression suites.

**Decision: PASS**, bounded to the tested population. Read `qualification-report.md` for the result
and its limits, `PROTOCOL.md` for the frozen protocol, `claim-ledger.md` for claim-to-evidence
binding, `contract-reconciliation.md` for the documentation check, and `decision-delta.json` for
every record compared with the previously qualified campaign.

## What was measured

| Quantity | Result |
| --- | --- |
| Qualified binary | `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770` |
| Campaign records | 111 (109 distinct specifications), 108 verified, 3 partial |
| Supported-contract incorrect hits | 0 |
| Planted boundary mismatches detected | 4 of 4 |
| Minimal permission trials | 14 of 14 sound |
| Umask trials | 6 of 6 sound |
| Focused permission/restoration/descriptor/stdin/credential tests | 39 passed, 0 failed, 0 skipped |
| Verified positive hits | 26 (25 read-only, 1 output-restoring) |
| Historical outcome changes | 5, all non-hit to non-hit, all explained, 0 eligibility recovered |
| Evidence verifier | 34 gates passed; 5 of 5 tampered copies rejected |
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

# mandatory regressions
python3 research/p0/campaign/minimal_repro.py --expect sound --trials 2 \
  --out <repo>/research/tj-q001/evidence/regressions/minimal.json
python3 research/p0/campaign/umask_return_repro.py --expect sound --trials 2 \
  --out <repo>/research/tj-q001/evidence/regressions/umask.json

# focused regressions (TMPDIR on the workspace volume)
cargo test -p tracejit-guards --lib permission::
cargo test -p tracejit-cli --test linux_integration -- restor
cargo test -p tracejit-cli --test linux_integration -- descriptor
cargo test -p tracejit-cli --test linux_integration -- stdin
cargo test -p tracejit-cli --test linux_integration -- _never_adopted
cargo test -p tracejit-trace --lib the_credential_domain_records_the_inherited_no_new_privs
cargo test -p tracejit-cli --test linux_integration -- enforced_execution_is_proven_reused_and_invalidated

# verification and tampering tests
python3 research/tj-q001/verify.py --study research/tj-q001 --write-delta
python3 research/tj-q001/test_verify.py
```

`verify.py` re-derives every reported quantity from the raw records and exits non-zero if a stored
verdict is not reproducible, a gate fails, or a historical change is unexplained.

## Evidence layout

| Path | Contents |
| --- | --- |
| `evidence/campaign/` | original campaign `results.jsonl`, `summary.json`, `environment.json`, `predictions.json` |
| `evidence/regressions/minimal.json`, `umask.json` | 14 minimal and 6 umask trials with provenance |
| `evidence/regressions/focused/` | the seven focused test logs and their exit codes |
| `evidence/environment/` | source, binary hash, toolchain, kernel, libc, privileges, filesystem, `doctor --json` |
| `evidence/gates/` | `cargo fmt` and strict Clippy logs |
| `evidence/verification.json` | independent accounting, gates and provenance |
| `evidence/earlier-regressions/` | the earlier targeted minimal/umask records and their hashes, kept for comparison and never counted as a measurement of the pinned commit |
| `evidence/verifier-tamper-tests.json` | the five rejected tampered copies and the accepted control |
| `evidence/hashes.json` | SHA-256 of every study and evidence artifact |

Historical evidence under `research/p0/campaign/raw/` and `research/tj-r001/` was read only and is
unmodified.
