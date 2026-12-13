#!/bin/sh
# Mutation gate for the signal-harness regressions (TJ-INFRA-001).
#
# Each case applies one exact source mutation to the harness, runs one named test, and requires:
# the pattern to match exactly once, the named test to report FAILED, the exit status to be the
# test-failure code, and that test's own assertion text to appear in the output. Anything else is a
# failure of the gate, not a detection. The evidence for each case is kept: the diff applied, the
# selected test, the exit status, the failing assertion, and a byte comparison with the original.
#
# The source is restored after every case, a failed restoration stops the run, and a trap restores
# it if the script is interrupted. The gate exits nonzero if any case is NOT APPLIED or NOT-DETECTED.
#
# Usage: scripts/signal-harness-mutations.sh [output-directory]
set -u
cd "$(dirname "$0")/.." || exit 1

FILE=crates/tracejit-cli/tests/phase13_signal_semantics.rs
OUT=${1:-target/signal-mutations}
ORIGINAL="$OUT/original.rs"
SUMMARY="$OUT/summary.txt"
FAILURES=0
TOTAL=0

mkdir -p "$OUT" || exit 1
cp "$FILE" "$ORIGINAL" || exit 1
: > "$SUMMARY"

restore() {
    cp "$ORIGINAL" "$FILE"
    cmp -s "$FILE" "$ORIGINAL"
}

on_exit() {
    if [ -f "$ORIGINAL" ] && ! cmp -s "$FILE" "$ORIGINAL"; then
        if restore; then
            echo "interrupted: the harness source was restored" >&2
        else
            echo "interrupted: the harness source could NOT be restored" >&2
        fi
    fi
}
trap on_exit EXIT
trap 'exit 130' HUP INT TERM

apply() {
    OLD="$1" NEW="$2" python3 - "$FILE" <<'PY'
import os, sys
path = sys.argv[1]
old, new = os.environ["OLD"], os.environ["NEW"]
with open(path) as handle:
    text = handle.read()
count = text.count(old)
if count != 1:
    sys.exit("pattern occurs %d times, expected exactly 1" % count)
with open(path, "w") as handle:
    handle.write(text.replace(old, new, 1))
PY
}

fail() {
    FAILURES=$((FAILURES + 1))
    echo "$1" >> "$SUMMARY"
}

run_case() {
    name=$1
    old=$2
    new=$3
    selected=$4
    expected=$5
    TOTAL=$((TOTAL + 1))
    dir="$OUT/$name"
    rm -rf "$dir"
    mkdir -p "$dir"
    : > "$dir/status.txt"

    if ! apply "$old" "$new" 2> "$dir/apply-error.txt"; then
        {
            echo "mutation=$name"
            echo "result=NOT APPLIED"
            echo "selected-test=$selected"
            cat "$dir/apply-error.txt"
        } >> "$dir/status.txt"
        if restore; then echo "restored=yes" >> "$dir/status.txt"; else
            echo "restored=NO" >> "$dir/status.txt"
            echo "### $name: NOT APPLIED, and the harness could not be restored; stopping" >&2
            fail "mutation=$name result=NOT APPLIED restored=NO"
            exit 1
        fi
        fail "mutation=$name result=NOT APPLIED test=$selected"
        echo "### $name: NOT APPLIED (see $dir/apply-error.txt)"
        return
    fi

    # The evidence of what this case changed: a diff against the saved original, so it holds the
    # mutation only and not other work in progress in the same file.
    diff -u "$ORIGINAL" "$FILE" > "$dir/applied.diff"

    status=0
    PATH="$HOME/.cargo/bin:$PATH" \
        CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0 \
        cargo test -p tracejit-cli --test phase13_signal_semantics "$selected" -- --exact --nocapture \
        > "$dir/run.log" 2>&1 || status=$?

    grep -m1 -A6 "panicked at" "$dir/run.log" > "$dir/failing-assertion.txt" 2>/dev/null || true

    reason=""
    if [ "$status" -ne 101 ]; then
        reason="exit status $status is not a test failure"
    elif ! grep -q -F "test $selected ... FAILED" "$dir/run.log"; then
        reason="the selected test did not report FAILED"
    elif ! grep -q -F -- "$expected" "$dir/run.log"; then
        reason="the expected assertion text was absent: $expected"
    fi

    result=detected
    if [ -n "$reason" ]; then
        result=NOT-DETECTED
    fi

    {
        echo "mutation=$name"
        echo "selected-test=$selected"
        echo "exit-status=$status"
        echo "result=$result"
        echo "expected-assertion=$expected"
        echo "detail=$reason"
        echo "diff=$dir/applied.diff"
        echo "log=$dir/run.log"
        echo "assertion=$dir/failing-assertion.txt"
        echo "diff-hash=$(sha256sum "$dir/applied.diff" | cut -d' ' -f1)"
    } >> "$dir/status.txt"

    if restore; then
        echo "restored=yes" >> "$dir/status.txt"
    else
        echo "restored=NO" >> "$dir/status.txt"
        echo "### $name: the harness could not be restored; stopping" >&2
        fail "mutation=$name result=$result test=$selected exit=$status restored=NO"
        exit 1
    fi

    if [ "$result" = detected ]; then
        echo "mutation=$name test=$selected exit=$status result=detected restored=yes" | tee -a "$SUMMARY"
    else
        fail "mutation=$name test=$selected exit=$status result=NOT-DETECTED restored=yes detail=$reason"
    fi
    echo "### $name: $result (exit $status)"
}

# The containment decision ignores the marker: always a new group.
run_case containment-always-new-group \
    'if claimed_parent == Some(parent) && group == std::process::id() {' \
    'if false {' \
    nested_containment_is_established_and_a_stray_marker_is_rejected \
    'a marker that matches the parent and the group must be honoured'

# The containment decision ignores the marker: always inherited.
run_case containment-always-inherit \
    'if claimed_parent == Some(parent) && group == std::process::id() {' \
    'if true {' \
    nested_containment_is_established_and_a_stray_marker_is_rejected \
    'a stray marker must not change containment'

# The traced-run helper creates its own group, which the observed group must reveal.
run_case traced-run-forces-new-group \
    '    let decision = containment();
    Supervised::spawn(command, decision)' \
    '    let decision = Containment::NewGroup;
    Supervised::spawn(command, decision)' \
    nested_containment_is_established_and_a_stray_marker_is_rejected \
    'the containment probe failed'

# The group kill is removed, so only the direct child is signalled.
run_case group-kill-removed \
    'if unsafe { libc::kill(-group, libc::SIGKILL) } != 0 {' \
    'if false {' \
    a_stalled_nested_worker_is_killed_by_the_outer_deadline \
    'the worker started by the child was still running'

echo
echo "summary: $SUMMARY"
echo "per-case evidence: $OUT/<mutation>/"
if [ "$FAILURES" -ne 0 ]; then
    echo "GATE: FAILED ($FAILURES of $TOTAL cases)"
    exit 1
fi
echo "GATE: PASSED ($TOTAL of $TOTAL mutations detected, source restored)"
exit 0
