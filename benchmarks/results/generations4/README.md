# Research 04 evidence

- `environment.json` — frozen host, toolchain, binary digests, commit.
- `census.json` — refusal census and argv-level eligibility variants (`-B`, `-X pycache_prefix`).
- `verify-profile-ir.json` — warm verification phases; serial vs 2/4/8 parallel workers.
- `concurrency.json` — 8 process-level publication/lease/GC/SIGKILL scenarios.
- `storage-baselines.json` — S0 plain, S1 zstd -19, S13 git pack.
- `eligibility-noop-env-variant.json` — preserved failed experiment: an env-var variant under
  `python3 -I` is a no-op because `-I` implies `-E`. See `NEGATIVE_RESULTS.md` N1.

Single host, 2 logical CPUs, overlay filesystem, no Rust toolchain. Per-file notes are in the
matching `docs/research/*.md`; read `NEXT_GENERATION_REPORT.md` first. No confidence intervals are
claimed and no holdout suite exists.
