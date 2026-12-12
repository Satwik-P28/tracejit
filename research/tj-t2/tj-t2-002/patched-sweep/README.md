# One post-repair sweep

Raw material for §6 of [`../../report-002-backup-link-abort.md`](../../report-002-backup-link-abort.md).
The transcript is copied in unchanged, as produced.

| Field | Value |
| --- | --- |
| Transcript | `sweep-patched.out` (unfiltered: oracle, cold record, `STATS`, `ABORT_TRIALS`, full per-trial `SCHEDULE`) |
| SHA-256 of the transcript | `ac536ccaf7bc4a727a0c3edc25f2a2da267dbfc0b0658653cce93504cf71e2db` |
| Trials | 500 |
| `ABORT_TRIALS` | `[]` |
| Binary | `tracejit 0.3.0-beta.1`, release build |
| SHA-256 of the binary | `219dd14ef0f83aed3f4ff8eb6845dd21acef9d725b77c5f8b4217c75ca79356f` |
| Source commit | `59dc47b` on `fix/backup-link-enoent-refusal` (branch head at the time of the build `dd6b3e37`; the only later commit touches `PROJECT_STATE.md`) |
| Harness | `../reproducers/probe_abort.py`, same parameters as sweeps A–C |
| Harness root | `$HOME/tj-t2-run/p2fix` (ext4, magic `0xef53`) |

`STATS` from the transcript:

```json
{"trials": 500, "reused_clean": 190, "reused_foreign_at_exit": 55, "refused": 255, "error": 0}
```

## What this does not establish

- One sweep of 500 trials with no abort is **one observation**. Assuming independence, which is not
  established here, the one-sided 95 % upper bound is about 0.60 %. It is not a measured rate and not
  proof that aborts are eliminated.
- The `error` field counts tool aborts with no report. It does not measure every unsuccessful
  command. A refused run can still execute the underlying command and return that command's exit
  status, including a nonzero one: the retained transcript contains refused runs whose command
  exited zero. The record separates a tool failure (an abort with no report) from a command failure
  (the command's own non-zero exit status).
- The refusal count (255) is higher than in the historical sweeps (146 to 217). The runs differ in
  environment and timing and no controlled comparison was made, so the rise is **not** established as
  caused by the repair.
- The deterministic regression tests in the repair PR are the principal evidence for the mapping
  correction. This sweep supplements them.
