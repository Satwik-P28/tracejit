#!/bin/sh
# Mutation evidence for the signal-harness regressions (TJ-INFRA-001).
#
# Each case applies one exact source mutation to the harness, runs one selected test, and keeps the
# evidence: the diff applied, the test name, the exit status, the failing assertion, and proof that
# the original source was restored. A mutation whose pattern does not match exactly once is
# reported as NOT APPLIED and is never run, because a test that executes unchanged source shows
# nothing about mutation sensitivity.
#
# The harness is committed source, so this file is part of the change it verifies.
#
# Usage: scripts/signal-harness-mutations.sh [output-directory]
set -u
cd "$(dirname "$0")/.." || exit 1

FILE=crates/tracejit-cli/tests/phase13_signal_semantics.rs
OUT=${1:-target/signal-mutations}
ORIGINAL="$OUT/original.rs"
SUMMARY="$OUT/summary.txt"
mkdir -p "$OUT"
cp "$FILE" "$ORIGINAL" || exit 1
: > "$SUMMARY"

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

restore() {
    cp "$ORIGINAL" "$FILE"
    if cmp -s "$FILE" "$ORIGINAL"; then
        echo "restored=yes" >> "$1"
    else
        echo "restored=NO" >> "$1"
    fi
}

run_case() {
    name=$1
    old=$2
    new=$3
    selected=$4
    dir="$OUT/$name"
    mkdir -p "$dir"
    : > "$dir/status.txt"

    if ! apply "$old" "$new" 2> "$dir/apply-error.txt"; then
        {
            echo "name=$name"
            echo "result=NOT APPLIED"
            echo "selected-test=$selected"
            cat "$dir/apply-error.txt"
        } >> "$dir/status.txt"
        restore "$dir/status.txt"
        echo "### $name NOT APPLIED (see $dir/apply-error.txt)"
        return
    fi

    # The evidence of what this case actually changed: a diff against the saved original, so it
    # holds the mutation only and not other work in progress in the same file.
    diff -u "$ORIGINAL" "$FILE" > "$dir/applied.diff"
    grep -n -F "$new" "$FILE" > "$dir/applied-line.txt" 2>/dev/null

    status=0
    PATH="$HOME/.cargo/bin:$PATH" \
        CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0 \
        cargo test -p tracejit-cli --test phase13_signal_semantics "$selected" -- --exact --nocapture \
        > "$dir/run.log" 2>&1 || status=$?

    grep -m1 -A4 "panicked at" "$dir/run.log" > "$dir/failing-assertion.txt" 2>/dev/null
    if [ ! -s "$dir/failing-assertion.txt" ]; then
        grep -m1 "test result:" "$dir/run.log" > "$dir/failing-assertion.txt" 2>/dev/null
    fi

    {
        echo "name=$name"
        echo "selected-test=$selected"
        echo "exit-status=$status"
        echo "diff=$dir/applied.diff"
        echo "log=$dir/run.log"
        echo "assertion=$dir/failing-assertion.txt"
        echo "diff-hash=$(sha256sum "$dir/applied.diff" | cut -d' ' -f1)"
    } >> "$dir/status.txt"
    restore "$dir/status.txt"

    expectation=detected
    if [ "$status" -eq 0 ]; then
        expectation=NOT-DETECTED
    fi
    {
        echo "mutation=$name test=$selected exit=$status result=$expectation"
    } | tee -a "$SUMMARY"
    echo "### $name: $expectation (exit $status)"
}

# The containment decision ignores the marker: always a new group.
run_case containment-always-new-group \
    'if claimed_parent == Some(parent) && group == std::process::id() {' \
    'if false {' \
    nested_containment_is_established_and_a_stray_marker_is_rejected

# The containment decision ignores the marker: always inherited.
run_case containment-always-inherit \
    'if claimed_parent == Some(parent) && group == std::process::id() {' \
    'if true {' \
    nested_containment_is_established_and_a_stray_marker_is_rejected

# The traced-run helper creates its own group, which the observed group must reveal.
run_case traced-run-forces-new-group \
    '    bounded_output_reporting(command, containment(), deadline)' \
    '    bounded_output_reporting(command, Containment::NewGroup, deadline)' \
    nested_containment_is_established_and_a_stray_marker_is_rejected

# The group kill is removed, so only the direct child is signalled.
run_case group-kill-removed \
    'if unsafe { libc::kill(-group, libc::SIGKILL) } != 0 {' \
    'if false {' \
    a_stalled_nested_worker_is_killed_by_the_outer_deadline

echo
echo "summary: $SUMMARY"
echo "per-case evidence: $OUT/<mutation>/"
cmp -s "$FILE" "$ORIGINAL" || {
    echo "the harness was not restored" >&2
    exit 1
}
