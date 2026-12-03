#!/usr/bin/env bash
set -euo pipefail
version=1.19.0
archive="hyperfine-v${version}-x86_64-unknown-linux-musl"
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
curl --fail --silent --show-error --location --retry 3 "https://github.com/sharkdp/hyperfine/releases/download/v${version}/${archive}.tar.gz" | tar -xz -C "$scratch"
mkdir -p "$HOME/.local/bin"
install -m 755 "$scratch/$archive/hyperfine" "$HOME/.local/bin/hyperfine"
test "$("$HOME/.local/bin/hyperfine" --version)" = "hyperfine $version"
if [[ -n "${GITHUB_PATH:-}" ]]; then
  printf '%s\n' "$HOME/.local/bin" >> "$GITHUB_PATH"
fi
