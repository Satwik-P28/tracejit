#!/usr/bin/env bash
# Phase K4: soft-fail (rollback then retrace) + hard-kill mixed-workspace recovery.
#
# Soft fail: TRACEJIT_TEST_RESTORE_FAIL_PATH aborts apply after rollback; core retraces.
# Hard kill: TRACEJIT_TEST_RESTORE_PAUSE_PATH sleeps mid-apply; harness SIGKILLs; next run
# must restore correct Obs via re-exec (HIT refused while a dead-pid restore-intent remains).
# Multi-output restore is not crash-atomic; see docs/final/P0_RESTORE_DURABILITY.md.
#
# Both hooks are environment variables, and they are supervisor-only: `tracejit-core` lists them
# in `SUPERVISOR_INSTRUMENTATION` and removes them from the traced command's environment, so a hook
# is invisible to the child and absent from the cache identity, and cannot turn a HIT into a miss
# (Phase AF2). The harness still exports each hook for every run it performs, so it does not depend
# on that, and keeps cache state outside the observed directory: a cache written inside `$work`
# changes the observed listing between runs. Do not scope a hook to a single invocation.
#
# The authoritative hard-kill experiment is the cargo integration test
# `linux_integration::hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit`, which is
# what CI runs. It synchronises on a marker file instead of a fixed sleep and asserts every
# intermediate state, including that a later run reuses again.
#
# Usage: phase_k4_restore_fault.sh [path-to-tracejit]
set -euo pipefail
export TRACEJIT_ADMISSION=always

cd "$(dirname "$0")/.."
tracejit=${1:-./target/release/tracejit}
if [ ! -x "$tracejit" ]; then
  echo "Build first: cargo build -p tracejit-cli --release" >&2
  exit 2
fi
command -v cc >/dev/null || { echo "cc required" >&2; exit 2; }
command -v python3 >/dev/null || { echo "python3 required" >&2; exit 2; }

# CI / cargo-test runners inherit many non-CLOEXEC descriptors. Closing them before exec
# keeps the product's inherited-fd refusal intact while making the harness CI-safe.
#
# The wrapper also pins stdin to /dev/null. The target of stdin is part of the product's
# execution identity, and a non-interactive shell gives a background job /dev/null while a
# foreground job inherits the caller's pipe — so a discovery run and the run that is supposed
# to reuse it could legitimately disagree and report a cache miss. That is the exact failure an
# earlier version of the hard-kill scenario hit.
tracejit_run() {
  python3 -c 'import os, sys
null = os.open(os.devnull, os.O_RDONLY)
os.dup2(null, 0)
os.close(null)
os.closerange(3, 1024)
os.execv(sys.argv[1], sys.argv[1:])' \
    "$tracejit" "$@"
}

# Same, but backgrounded so the caller can SIGKILL the process that owns the
# restore-intent file. The python process execs in place, so `$!` is the TraceJIT pid
# that names the restore intent.
tracejit_exec_clean_fds() {
  python3 -c 'import os, sys
null = os.open(os.devnull, os.O_RDONLY)
os.dup2(null, 0)
os.close(null)
os.closerange(3, 1024)
os.execv(sys.argv[1], sys.argv[1:])' \
    "$tracejit" "$@"
}

work=$(mktemp -d)
# Cache state must live *outside* $work: $work is handed to the command under test, so it is an
# observed directory, and cache files created inside it change the observed listing between runs
# (and make the record unusable). Every miss in this harness traced back to that.
state=$(mktemp -d)
trap 'rm -rf "$work" "$state"' EXIT INT TERM

mkdir -p "$work/sub"
printf 'input one\n' >"$work/input.txt"
cc -O2 -Wall -Wextra -Werror -o "$work/two_outputs" benchmarks/realworld/repro/two_outputs.c

export GLIBC_TUNABLES=glibc.malloc.tcache_count=0
export MALLOC_ARENA_MAX=1

# The scenarios need an output filesystem whose identity this host can verify. Without it the
# classifier reports UNKNOWN, no record is admissible, and the restore path is never reached. That
# refusal is the documented contract, so report both scenarios as skipped instead of failing.
TRACEJIT_CACHE_DIR="$state/cache-probe" tracejit_run run -- "$work/two_outputs" "$work" \
  >/dev/null 2>"$state/probe.err" || true
if grep -q "reuse disabled: output filesystem" "$state/probe.err"; then
  reason="this host cannot verify an output filesystem identity"
  printf 'RESULT phase-k4-soft-fail-retrace SKIP: %s\n' "$reason"
  printf 'RESULT phase-k4-hard-kill-recovery SKIP: %s\n' "$reason"
  exit 0
fi

# --- Scenario 1: soft fail. HIT, fail applying the second output, roll back, retrace. ---
soft_cache="$state/cache-soft"
export TRACEJIT_CACHE_DIR="$soft_cache"
export TRACEJIT_TEST_RESTORE_FAIL_PATH="$work/sub/b.txt"
unset TRACEJIT_TEST_RESTORE_PAUSE_PATH

# Discovery with the hook present: no candidate, so nothing is restored and the hook is inert.
tracejit_run run -- "$work/two_outputs" "$work" >/dev/null
# Second run shares the identity, finds the record and restores; the hook aborts the apply.
# Its own report says MISS, because a failed apply rolls back and retraces -> the decision is
# "Executed". That is the designed outcome, not a cache miss: the evidence that the restore path
# ran is the injected-failure reason in the report, which only exists inside restore_outputs.
# The injected reason is reported in the JSON channel only; plain mode prints the retrace, not
# the cause. Asserting on it is what proves the restore path ran at all.
tracejit_run run --json -- "$work/two_outputs" "$work" >"$state/soft_probe.json" 2>/dev/null
PHASE_K4_STATE="$state" python3 - <<'PY'
import json, os
from pathlib import Path
state = Path(os.environ["PHASE_K4_STATE"])
report = json.loads((state / "soft_probe.json").read_text())
reason = report.get("decision_reason") or ""
assert "injected restoration failure" in reason, report
assert report.get("kind") == "Executed", report
print("RESULT phase-k4-soft-fail-injection PASS: the restore path ran and was aborted")
PY
printf 'user-a\n' >"$work/a.txt"
printf 'user-b\n' >"$work/sub/b.txt"
tracejit_run run --json -- "$work/two_outputs" "$work" >"$state/soft.json" 2>"$state/soft2.err"
PHASE_K4_STATE="$state" PHASE_K4_WORK="$work" python3 - <<'PY'
import json, os
from pathlib import Path
state = Path(os.environ["PHASE_K4_STATE"])
work = Path(os.environ["PHASE_K4_WORK"])
report = json.loads((state / "soft.json").read_text())
decision = report.get("cache_decision") or report.get("kind")
assert decision != "Reused", report
assert (work / "a.txt").read_text() == "input one\n"
assert (work / "sub" / "b.txt").read_text() == "input one\n"
print(f"RESULT phase-k4-soft-fail-retrace PASS decision={decision}")
PY

# --- Scenario 2: hard kill between two output renames, then recover. ---
#
# The authoritative version of this experiment is the cargo integration test
# `linux_integration::hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit`,
# which synchronises on a marker file rather than a fixed sleep and asserts every
# intermediate state. This shell arm drives the same sequence through the same public
# hooks so the harness can be run standalone against a release binary.
#
# Sequence: record both outputs -> give them a different pre-state of the same guarded
# class -> start the reusing run -> wait for the deterministic pause -> assert the intent
# and a genuinely half-restored workspace -> SIGKILL -> restart (reuse must be refused,
# retrace must restore) -> a later run must reuse again.
hard_cache="$state/cache-hard"
handshake="$state/handshake"
export TRACEJIT_CACHE_DIR="$hard_cache"
unset TRACEJIT_TEST_RESTORE_FAIL_PATH
export TRACEJIT_TEST_RESTORE_PAUSE_PATH="$work/sub/b.txt"
export TRACEJIT_TEST_RESTORE_PAUSE_MARKER="$handshake"

rm -f "$work/a.txt" "$work/sub/b.txt"
# Discovery: outputs absent, so the record is created with the create-allowed pre-state.
tracejit_run run -- "$work/two_outputs" "$work" >/dev/null
# Same guarded class (a writable regular file), different bytes: the restore must apply.
printf 'stale-first\n' >"$work/a.txt"
printf 'stale-second\n' >"$work/sub/b.txt"
rm -f "$handshake.paused" "$handshake.resume"

set +e
tracejit_exec_clean_fds run -- "$work/two_outputs" "$work" \
  >/dev/null 2>"$state/pause.err" &
pid=$!
set -e
for _ in $(seq 1 1500); do
  [ -e "$handshake.paused" ] && break
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  sleep 0.02
done
if [ ! -e "$handshake.paused" ]; then
  # Never report PASS when the restore path was not reached.
  echo "--- restoring process stderr ---" >&2
  cat "$state/pause.err" >&2 || true
  echo "RESULT phase-k4-hard-kill-recovery FAIL (the restore pause hook never fired)" >&2
  exit 1
fi
# The background subshell forks python, which execs TraceJIT, so `$!` is not necessarily the
# TraceJIT pid. The durable intent names the pid that owns the restore: kill that process.
intent=$(find "$hard_cache" -maxdepth 1 -name 'restore-intent.v3.*.json' -print -quit)
[ -n "$intent" ] || { echo "RESULT phase-k4-hard-kill-recovery FAIL (no restore intent written)" >&2; exit 1; }
intent_pid=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["pid"])' "$intent")
PHASE_K4_WORK="$work" python3 - <<'PY2'
import os
from pathlib import Path
work = Path(os.environ["PHASE_K4_WORK"])
first = (work / "a.txt").read_text()
second = (work / "sub" / "b.txt").read_text()
assert first == "input one\n", f"first output not applied before the pause: {first!r}"
assert second == "stale-second\n", f"second output applied before the pause: {second!r}"
print("RESULT phase-k4-hard-kill-partial-state PASS: first applied, second untouched")
PY2

kill -KILL "$intent_pid" 2>/dev/null || true
wait "$pid" 2>/dev/null || true
for _ in $(seq 1 200); do
  kill -0 "$intent_pid" 2>/dev/null || break
  sleep 0.01
done
[ -f "$intent" ] || { echo "RESULT phase-k4-hard-kill-recovery FAIL (intent did not survive the kill)" >&2; exit 1; }
# Let a HIT that is (wrongly) reached after this point return immediately instead of waiting.
printf 'resume\n' >"$handshake.resume"

tracejit_run run --json -- "$work/two_outputs" "$work" >"$state/recover.json" 2>"$state/recover.err"
PHASE_K4_STATE="$state" PHASE_K4_WORK="$work" python3 - <<'PY'
import json, os
from pathlib import Path
state = Path(os.environ["PHASE_K4_STATE"])
work = Path(os.environ["PHASE_K4_WORK"])
report = json.loads((state / "recover.json").read_text())
assert report.get("exit_code") == 0, report
assert report.get("kind") != "Reused", f"an interrupted restore must not be reused: {report}"
reason = report.get("decision_reason") or ""
assert "interrupted" in reason, f"expected the interrupted-restore refusal, got {report}"
assert (work / "a.txt").read_text() == "input one\n"
assert (work / "sub" / "b.txt").read_text() == "input one\n"
print("RESULT phase-k4-hard-kill-recovery PASS: reuse refused, workspace restored by retrace")
PY

tracejit_run run --json -- "$work/two_outputs" "$work" >"$state/reuse.json" 2>"$state/reuse.err"
PHASE_K4_STATE="$state" python3 - <<'PY'
import json, os
from pathlib import Path
state = Path(os.environ["PHASE_K4_STATE"])
report = json.loads((state / "reuse.json").read_text())
assert report.get("kind") == "Reused", f"a clean run after recovery must reuse: {report}"
print("RESULT phase-k4-post-recovery-reuse PASS")
PY
