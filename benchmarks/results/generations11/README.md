# Phase 11 evidence

Everything here was produced by the scripts in `scripts/` on this host; no number in
`PHASE11_REPORT.md` is transcribed by hand.

## Environment

| item | value |
| --- | --- |
| kernel | see `execution/environment.json` |
| glibc | 2.39 (Ubuntu 24.04) |
| Rust | 1.100.1 (`stable`, 2026-11-25) |
| gzip | 1.12 |
| zstd | image-provided, level 19 for M1/M4 |

## Binaries

| build | commit | SHA-256 |
| --- | --- | --- |
| published beta | `9f07f7b` | `0da008dd4109f36cc9017ab8ed907ed006d96cf4e9f91b39d451412ea026dd89` |
| corrective | `ec607ab` | `0865a2d61faa806c9fcabb0281f5801ce3238bb0a6f76a12972bf8a1c9dde39c` |
| research | `f6b8462` | `7c013978d5373046c72ab9f727bc3f924381da2a6949352bb0ff08bc251078a0` |
| declared-input baseline | this tree | `171a8c899a5b32a99cdc955a248479a22d1ea1e9e6ceca2ecd42950566250831` |

## Contents

| path | what it is |
| --- | --- |
| `scripts/build_variants.sh` | builds all three TraceJIT binaries in isolated clones |
| `scripts/hidden_channels_probe.py` | per-binary hidden-channel probe (ordinary vs explicit) |
| `scripts/corrective_properties.py` | disclosure, fail-closed values, cache-independence properties |
| `scripts/eligibility_census.py` | which real commands are admitted, with refusal reasons |
| `scripts/run_execution_campaign.py` | frozen B0–B4 campaign (gzip -c, 3 sizes) |
| `scripts/undisclosed_dependency.py` | the stale-hit counterexample (`GZIP` undeclared) |
| `scripts/manifest_baselines.py` | M0/M1/M2/M4 vs Git over real revision history |
| `fixtures/hidden.c` | the Phase 6 hidden-channel fixture, copied verbatim for reproduction |
| `corrective/hidden-{tag,fix}.json` | hidden-channel probes |
| `corrective/properties-{tag,fix}.json` | property probes |
| `execution/eligibility-census.json` | 12 workloads, decisions and reasons |
| `execution/execution.json`, `summary.json`, `environment.json` | 75 campaign observations |
| `execution/undisclosed-dependency.json` | declared-input stale hit vs TraceJIT miss |
| `storage/manifest-{docs,crates}.json` | per-revision manifest sizes, Git object bytes |

## Reproduction

```bash
export PATH="$HOME/.cargo/bin:$PATH"
bash benchmarks/results/generations11/scripts/build_variants.sh /tmp/tj

python3 benchmarks/results/generations11/scripts/hidden_channels_probe.py \
  --binary /tmp/tj/bin/tag/tracejit --fixture /tmp/hidden \
  --label "v0.3.0-beta.1 (9f07f7b)" --out corrective/hidden-tag.json

python3 benchmarks/results/generations11/scripts/corrective_properties.py \
  --binary /tmp/tj/bin/fix/tracejit --label corrective --out corrective/properties-fix.json

cd benchmarks/declared_input && cargo build --release && cd -

python3 benchmarks/results/generations11/scripts/run_execution_campaign.py \
  --tracejit /tmp/tj/bin/research/tracejit \
  --declared benchmarks/declared_input/target/release/declared-cache \
  --out benchmarks/results/generations11/execution \
  --sizes gzip-c-64KiB,gzip-c-1MiB,gzip-c-16MiB --reps 10 --populations 3

python3 benchmarks/results/generations11/scripts/manifest_baselines.py \
  --repo . --subtree docs --revisions 40 --out storage/manifest-docs.json
```

The hidden fixture is compiled with `cc -O2 -o /tmp/hidden fixtures/hidden.c`.

## What is deliberately absent

No `DESCRIPTOR_AND_RESTORE_RESULTS.md`, no `FROZEN_CONTRACT_ADVERSARIAL_RESULTS.md`, no
`MERKLE_GENERATION_SPEC.md`, no holdout corpus. Those experiments were not run in this phase, and an
evidence directory that contains reports for them would be lying about what was measured.
