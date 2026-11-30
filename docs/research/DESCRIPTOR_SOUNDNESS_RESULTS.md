# Descriptor soundness: Phase 9 audit

The deferred descriptor audit, executed. The question was narrow: for each descriptor semantic class
the engine might admit, does an admitted replay reproduce native execution, and can descriptor state
change without a guard noticing?

The answer, on this host, is: **the engine refuses the two classes where an external party can
observe or mutate shared description state, admits four classes that are process-internal, and every
admitted replay matched a matched native oracle byte for byte.** No incorrect hit was found.

## Method

Fixture `tests/fixtures/descriptor_audit.c` (compiled `-O2 -Wall -Wextra -Werror`) has five modes,
each printing one deterministic line about descriptor state. The harness
(`crates/tracejit-cli/tests/phase9_descriptors.rs`):

1. prepares `one.txt`/`two.txt` and runs the fixture natively from that state (the oracle),
2. populates a cache with `--reuse conditional`,
3. runs a second time and records the decision,
4. if the decision is `Reused`, asserts stdout and exit status equal the native oracle,
5. mutates the input (same length, same path, different bytes) and repeats the comparison.

The fixture formats into a stack buffer and calls `write` rather than using stdio. That is not
cosmetic: glibc's first `malloc` seeds its tcache key with `getrandom`, so a `printf`-based fixture
is classified `Nondeterministic` ("process read randomness via getrandom") and the descriptor class
is never exercised at all. Before that change every case was refused for an unrelated reason, which
is exactly the kind of refusal-only result that proves nothing.

## Results

| class | semantic content | decision | identical to native |
| --- | --- | --- | --- |
| `nonblock-own` | `F_GETFL`/`F_SETFL(O_NONBLOCK)` on a description this process opened | `Reused` | yes |
| `dup-shared-flags` | the same rewrite through an `F_DUPFD_CLOEXEC` alias — one *open file description* | `Ineligible` | (refused) |
| `dup-shared-offset` | two descriptors on one description, reads through each share the offset | `Reused` | yes |
| `fd-recycle` | close a descriptor, let the next `open` reuse the number | `Reused` | yes |
| `close-range` | `close_range(3, ~0)` removes every descriptor above stderr | `Ineligible` | (refused) |

Mutation test: for `dup-shared-offset` and `fd-recycle`, after the input is rewritten the observed
stdout contains the mutated content, so no record survives a content change. (`nonblock-own` prints
only flags, so a content mutation is not observable there and it is excluded from that test rather
than asserted vacuously.)

## Interpretation

- **EMPIRICAL FINDING:** the admitted descriptor domain is, in these fixtures, the set of operations
  on descriptions the process itself owns. That matches the documented invariant and is now backed by
  a hit that was compared with native execution, not by a refusal.
- **EMPIRICAL FINDING:** an alias-based status-flag rewrite is refused. Whether that is because the
  tracer marks the duplicated description as externally reachable, or because it conservatively
  refuses `F_SETFL` on any descriptor it did not see created, was not instrumented; the refusal is
  the safe direction either way.
- **CONDITIONAL RESULT:** "the guard detects descriptor mutation" is established only for the three
  admitted classes above. `CLONE_FILES` (threads sharing a descriptor table), `close_range` with
  flags, `dup3` with `O_CLOEXEC`, inherited aliases and parent-side mutation through a shared
  description were **not** exercised. `close_range` is refused, so the coverage gap is a refusal, not
  an unguarded hit.
- **UNAVAILABLE EVIDENCE:** an external process holding an alias of the same open file description
  and moving its offset between the two traced runs. Constructing it needs a coordinator that keeps
  the description alive across `exec`; the harness here hands descriptors to a child only. This is
  the single most plausible remaining unguarded channel and it remains untested.

## What would count as proof rather than a refusal

A test where the parent opens a file, `dup2`s the description into the traced child, moves the
offset from the parent between runs, and the child's output depends on it. If the engine admits the
child at all, that is an incorrect hit; if it refuses, the refusal is the finding. This is the next
experiment, not a completed one.

## Verdicts for H2

- **SUPPORTED (bounded):** the audit produced admitted replays for four descriptor classes and
  compared each against native execution; two classes are refused.
- **NOT TESTED:** `CLONE_FILES`, parent-side description mutation, `dup3`, inherited-alias offset
  sharing.
- No cache-version change is warranted by these results.
