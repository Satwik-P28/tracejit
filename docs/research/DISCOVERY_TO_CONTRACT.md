# Discovery to contract: the frozen-input contract

The Phase 9 workflow question was whether a discovery run can produce a reviewable *action contract*
instead of just a cache record. This document describes the smallest version that is honest about
what it establishes, and what was not built.

## What exists

```
tracejit contract freeze --input <path>... [--output <path>...] --out <file> -- <argv...>
tracejit contract verify <file> [--json]
tracejit run --frozen <file> -- <argv...>
```

`freeze` records a versioned JSON contract:

| field | content | status |
| --- | --- | --- |
| `version` | 1; an unknown version is refused | static |
| `argv` | the exact vector, program first | caller-declared |
| `executable` | resolved path, SHA-256, size, mode | observed once |
| `inputs` | path, SHA-256, size, mode for each declared input | caller-declared, observed once |
| `outputs` | expected output paths | caller-declared, informational |
| `assumptions` | "this input list is complete"; "no unobservable input" | caller-declared |
| `unsupported_conditions` | unlisted inputs, byte-identical replacement, time/TSC/randomness/addresses | static |
| `digest` | SHA-256 of the body, so a hand edit is visible | computed |

`run --frozen` checks the digest, checks that the argv matches, re-hashes every declared identity,
and refuses (exit 2, nothing executed) on any content, size or mode difference. When it proceeds it
runs in `conditional` reuse with the contract digest joined to the policy digest, so records from
different contracts never mix.

**This is conditional, not certified.** The contract says what the caller vouches for. It does not
establish that the command is deterministic, and the tool does not pretend to: `contract freeze`
prints `basis caller declarations; the tool verified only the digests it recorded`.

## Verified behaviour

`crates/tracejit-cli/tests/phase9_frozen_contract.rs`:

- intact contract: `Executed`, then `Reused`, with `reuse_mode: conditional`;
- same-length byte change: `contract verify` exits 2, `run --frozen` exits 2, prints nothing and
  executes nothing;
- different argv: refused;
- hand-edited body: refused by the digest.

`crates/tracejit-cli/src/frozen.rs` unit tests cover content, size and mode changes, digest
tampering and unknown versions.

## What was not built

- **Automatic contract generation from a trace.** `freeze` takes a caller-supplied input list. The
  tracer already knows which files a run read (the record's dependency set), but exporting that into
  a candidate contract that a person reviews is a further step: it needs a stable serialization of
  guard obligations (path classes, inode-relative handles, directory enumerations) and a review
  format. Doing it badly would produce a file that looks like a proof; it was not done.
- **Runtime identity beyond the executable.** Library generations, ld.so, and locale data are not
  declared or verified. A frozen contract over `gzip` inherits that gap.
- **Enforced isolation.** No Landlock/seccomp tier is installable here, so `enforced` remains
  unreachable and this contract is `conditional` by construction.

## Relation to prior work

The design follows the shape of a Bazel action key (executable, argv, declared inputs) and a Nix
derivation's closure, without claiming their guarantees: Bazel's hermeticity comes from a sandbox
that enumerates the action's world, and this contract has no sandbox. What it has is a
content-addressed, tamper-evident declaration that a run can be refused against.
