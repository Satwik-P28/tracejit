#!/usr/bin/env bash
# Reproduce the Phase 8 evidence on a fresh machine.
#
#   benchmarks/reproduce.sh [suite ...]        # default: all suites
#
# Every run writes benchmarks/results/generations8/provenance-<utc>.json: the commit, the binary
# digest, the contract version, the exact command line of each suite, the host, the seed and a
# digest of every result file it produced. A result without a provenance record is not evidence.
#
# The suites are independent; a failing one is reported and the rest continue, and the exit status
# is non-zero if any failed. Nothing here modifies `main` or publishes anything.
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
# A non-interactive shell does not read the profile that adds rustup's bin directory, so a
# fresh reproduction would report "cargo: command not found" instead of building.
export PATH="$HOME/.cargo/bin:$PATH"
RESULTS="$ROOT/benchmarks/results/generations8"
mkdir -p "$RESULTS"

SUITES=("$@")
if [ ${#SUITES[@]} -eq 0 ]; then
  SUITES=(gates contract hotpath tail restore storage)
fi

failures=()
status() { printf '%-10s %s\n' "[$1]" "$2"; }

require() {
  command -v "$1" >/dev/null 2>&1 || status missing "$1 is required and absent"
}

require cargo
require python3
require cc
if [ ! -x target/release/tracejit ]; then
  status build "cargo build --release --workspace"
  cargo build --release --workspace || { status failed "build"; exit 1; }
fi

for suite in "${SUITES[@]}"; do
  case "$suite" in
    gates)
      status run "cargo fmt --check, clippy -D warnings, workspace tests, Linux integration"
      cargo fmt --all -- --check || failures+=("fmt")
      cargo clippy --workspace --all-targets --all-features -- -D warnings || failures+=("clippy")
      cargo test --workspace || failures+=("workspace tests")
      cargo test -p tracejit-cli --test linux_integration || failures+=("linux integration")
      cargo test -p tracejit-cli --test phase8_safe_default || failures+=("safe-default acceptance")
      ;;
    contract)
      status run "Phase 8 safe-default acceptance"
      cargo test -p tracejit-cli --test phase8_safe_default || failures+=("safe-default acceptance")
      ;;
    hotpath)
      status run "warm-hit profile (instrumented phases + obligation counts)"
      python3 benchmarks/research/generations8/hotpath/profile.py --label reproduction --observations 15 \
        || failures+=("hotpath profile")
      ;;
    tail)
      status run "admission sequence tail latency"
      python3 benchmarks/research/generations8/admission/tail.py --invocations 300 --repeats 3 \
        || failures+=("admission tail")
      ;;
    restore)
      status run "restore fault matrix (Phase 7 hooks, unchanged semantics)"
      python3 benchmarks/research/generations7/restore/fault_matrix.py || failures+=("restore faults")
      ;;
    storage)
      status run "independent holdout storage arms"
      if [ -d "${P8_REPO:-/tmp/p8-bips2}" ]; then
        python3 benchmarks/research/generations8/storage/holdout.py "${P8_REVISIONS:-20}" || failures+=("holdout storage")
      else
        status skip "no historical repo at ${P8_REPO:-/tmp/p8-bips2}; see PACKED_STORAGE_HOLDOUT.md"
      fi
      ;;
    *)
      status unknown "suite '$suite'"
      failures+=("unknown suite $suite")
      ;;
  esac
done

python3 - "$RESULTS" "${SUITES[@]}" <<'PY'
import datetime, hashlib, json, os, platform, subprocess, sys

results, suites = sys.argv[1], sys.argv[2:]

def sh(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, check=False).stdout.strip()
    except FileNotFoundError:
        return ""

def digest(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()

artifacts = {}
for name in sorted(os.listdir(results)):
    path = os.path.join(results, name)
    if os.path.isfile(path) and name != "provenance.json":
        artifacts[name] = digest(path)

manifest = {
    "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "suites": suites,
    "repository": {
        "commit": sh("git", "rev-parse", "HEAD"),
        "branch": sh("git", "rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(sh("git", "status", "--porcelain")),
        "main": sh("git", "rev-parse", "main"),
    },
    "binary": {
        "path": "target/release/tracejit",
        "sha256": digest("target/release/tracejit") if os.path.exists("target/release/tracejit") else None,
        "version": sh("target/release/tracejit", "--version"),
    },
    "contract_version": 7,
    "host": {
        "kernel": platform.release(),
        "machine": platform.machine(),
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "rustc": sh(os.path.expanduser("~/.cargo/bin/rustc"), "--version") or sh("rustc", "--version"),
        "cargo": sh(os.path.expanduser("~/.cargo/bin/cargo"), "--version") or sh("cargo", "--version"),
        "glibc": sh("ldd", "--version").splitlines()[0] if sh("ldd", "--version") else "",
    },
    "seed": int(os.environ.get("TRACEJIT_SEED", "0")),
    "artifacts": artifacts,
}
with open(os.path.join(results, "provenance.json"), "w") as handle:
    json.dump(manifest, handle, indent=2)
print(json.dumps({"commit": manifest["repository"]["commit"][:12], "artifacts": len(artifacts)}))
PY

if [ ${#failures[@]} -gt 0 ]; then
  status failed "${failures[*]}"
  exit 1
fi
status ok "all suites completed; see benchmarks/results/generations8/provenance.json"
