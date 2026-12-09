#!/usr/bin/env bash
# Run the fifteen required production tests by exact original identity on the pinned source tree.
# Each identity gets its own log, exit code and single-test result summary under
# research/tj-q001/evidence/regressions/focused/. `verify.py` rejects a missing exit code, an empty
# log, a zero-test execution and a missing expected identity.
#
# Usage: bash research/tj-q001/run_mandatory_tests.sh [SRC]
#   SRC   clean worktree of the pinned commit (default: <repo>/target/tj-q001-src)
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
SRC="${1:-$REPO/target/tj-q001-src}"
OUT="$HERE/evidence/regressions/focused"

export PATH="$HOME/.cargo/bin:$PATH"
export TMPDIR="${TMPDIR:-$REPO/target/tj-q001-testtmp}"
export GIT_CONFIG_COUNT=1
export GIT_CONFIG_KEY_0=safe.directory
export GIT_CONFIG_VALUE_0="$SRC"

mkdir -p "$OUT" "$TMPDIR"
rm -f "$OUT"/*.log "$OUT"/exit-codes.txt
: > "$OUT/exit-codes.txt"

run_one() {
  local module="$1" package="$2" kind="$3" name="$4" full="${5:-}"
  local log="$OUT/${module}__${name}.log"
  local -a command
  if [ -z "$full" ]; then
    if [ "$kind" = "lib" ]; then full="${module}::${name}"; else full="${name}"; fi
  fi
  if [ "$kind" = "lib" ]; then
    command=(cargo test -p "$package" --lib -- "$full" --exact)
  else
    command=(cargo test -p "$package" --test "$kind" -- "$full" --exact)
  fi
  {
    echo "# module: $module"
    echo "# identity: ${full}"
    echo "# package: $package"
    echo "# target: $kind"
    echo "# command: ${command[*]}"
    echo "# tree: $(git -C "$SRC" rev-parse HEAD^{tree})"
    echo "# commit: $(git -C "$SRC" rev-parse HEAD)"
    echo "# started: $(date -u +%FT%TZ)"
  } > "$log"
  ( cd "$SRC" && "${command[@]}" --nocapture ) >> "$log" 2>&1
  local code=$?
  echo "# exit: $code" >> "$log"
  printf '%s exit=%s\n' "${module}__${name}" "$code" >> "$OUT/exit-codes.txt"
  echo "${module}::${name} exit=$code"
}

cd "$SRC" || exit 1

# creation-transition chronology and completeness
for name in \
  a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition \
  a_valid_ordered_metadata_chain_is_accepted \
  a_reversed_metadata_chain_is_rejected \
  a_duplicated_metadata_occurrence_is_rejected \
  a_metadata_occurrence_before_the_creation_is_rejected \
  an_omitted_later_metadata_mutation_is_rejected \
  dropping_the_creation_observation_with_its_entry_and_guard_is_detected \
  a_lifetime_that_contradicts_the_effect_stream_is_detected
do
  run_one permission_admission_tests tracejit-core lib "$name"
done

# retired-inode rejection (the module is nested under `linux::` in the trace crate)
for name in \
  a_retired_inode_number_is_refused_for_every_name \
  a_retired_inode_is_refused_on_already_associated_and_created_paths
do
  run_one lifetime_table_tests tracejit-trace lib "$name" "linux::lifetime_table_tests::${name}"
done

# in-place prepublication permission mutation and destination replacement
for name in \
  publication_identity_is_checked_against_the_transaction \
  a_destination_replaced_after_the_backup_is_refused_before_publication \
  an_in_place_permission_change_after_the_backup_is_refused_before_publication
do
  run_one permission_artifact_tests tracejit-cache lib "$name"
done

for name in \
  an_in_place_permission_mutation_after_the_backup_is_refused \
  a_delete_then_recreate_that_recycles_the_inode_number_is_refused
do
  run_one linux_integration tracejit-cli linux_integration "$name"
done

echo done >> "$OUT/exit-codes.txt"

python3 - "$SRC" "$OUT" <<'PY'
import hashlib, json, os, pathlib, platform, subprocess, sys
src, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def git(*args):
    env = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory",
           "GIT_CONFIG_VALUE_0": str(src)}
    return subprocess.run(["git", "-C", str(src), *args], capture_output=True, text=True,
                          env=env).stdout.strip()

release = src / "target/release/tracejit"
debug = src / "target/debug/tracejit"
document = {
    "commit": git("rev-parse", "HEAD"),
    "tree": git("rev-parse", "HEAD^{tree}"),
    "worktree_clean": git("status", "--porcelain") == "",
    "release_binary": {"path": str(release), "sha256": sha(release)},
    "test_binary": {"path": str(debug), "sha256": sha(debug) if debug.exists() else None},
    "cargo": subprocess.run(["cargo", "--version"], capture_output=True, text=True).stdout.strip(),
    "rustc": subprocess.run(["rustc", "--version"], capture_output=True, text=True).stdout.strip(),
    "kernel": platform.release(),
    "python": sys.version.split()[0],
}
(out / "provenance.json").write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")
print(json.dumps(document, indent=1, sort_keys=True))
PY
