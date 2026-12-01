#!/usr/bin/env bash
# Phase 11 corrective-release validation: build one tracejit binary per revision of interest.
#
# Each revision is built in an isolated clone under a scratch root so no branch in the review
# worktree is touched. Binaries are copied out and hashed; the digests are the ones reported in
# CORRECTIVE_RELEASE_FINAL_REVIEW.md.
#
# Usage: bash build_variants.sh [scratch-root]   (default /tmp/tj)
set -u
export PATH="$HOME/.cargo/bin:$PATH"
REPO=/workspace/repo.git
BASE="${1:-/tmp/tj}"
mkdir -p "$BASE/bin"

build_one() {
  name="$1"; rev="$2"
  dir="$BASE/$name"
  rm -rf "$dir"
  git clone -q --shared "$REPO" "$dir" || { echo "clone failed $name"; return 1; }
  ( cd "$dir" && git checkout -q "$rev" ) || { echo "checkout failed $name $rev"; return 1; }
  echo "=== building $name at $(git -C "$dir" rev-parse HEAD) ==="
  ( cd "$dir" && cargo build --release -p tracejit-cli ) > "$BASE/build-$name.log" 2>&1
  status=$?
  echo "$name build exit=$status"
  if [ $status -eq 0 ]; then
    mkdir -p "$BASE/bin/$name"
    cp "$dir/target/release/tracejit" "$BASE/bin/$name/tracejit"
    sha256sum "$BASE/bin/$name/tracejit"
  else
    tail -20 "$BASE/build-$name.log"
  fi
}

build_one tag      v0.3.0-beta.1
build_one fix      ec607ab
build_one research f6b8462
echo "=== ALL DONE ==="
ls -la "$BASE"/bin/*/
