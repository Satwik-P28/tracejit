# TJ-H1-001: soundness of key demotion

Thesis: key equality is sufficient but not necessary for a sound reuse. A key-only
mismatch can be admitted when every guard passes.

## 1. Key fields and what each protects

`PreparedExecution::lookup_key` hashes, in order: executable hash, every argv element,
cwd, every environment key and value, the canonical runtime identity, and the contract id
(`crates/tracejit-core/src/lib.rs:1652`-`:1680`).

| field | protects | guard that also checks it |
|---|---|---|
| `executable_hash` | the program bytes | `Guard::ExecutableHash` (`crates/tracejit-guards/src/lib.rs:2241`-`:2243`) and `FileMetadata` (`:2235`-`:2239`) |
| `argv` | the command line | none |
| `cwd` | resolution of relative paths | `Guard::WorkingDirectory` (`crates/tracejit-guards/src/lib.rs:2244`) |
| `environment` | every inherited variable | one `Guard::EnvironmentValue` per variable (`crates/tracejit-guards/src/lib.rs:2256`-`:2266`), compared against `std::env::var_os` (`:1372`-`:1384`) |
| `runtime_identity` | os, arch, kernel, hostname, domain, uid/euid/gid/egid, rlimits, stdin content (`crates/tracejit-effects/src/lib.rs:1330`-`:1360`) | `Guard::RuntimeIdentity` (`crates/tracejit-guards/src/lib.rs:2245`-`:2247`) |
| `contract` | the controlled-execution contract | none; compared as a record field (`crates/tracejit-core/src/lib.rs:552`-`:563`) |
| `input_dependencies` | file, metadata, directory, stream inputs | not in the key; each becomes a guard (`crates/tracejit-guards/src/lib.rs:2267`-`:2400`) |

`input_dependencies` is part of `ExecutionIdentity`
(`crates/tracejit-effects/src/lib.rs:1373`-`:1381`) but not part of the lookup key.

## 2. Which fields can be demoted

Demotable: `executable_hash`, `cwd`, `environment`, `runtime_identity`. Each already has a
guard that compares the same value, and that guard runs before any output is exposed
(`crates/tracejit-core/src/lib.rs:684`-`:700`, restore at `:706`).

Not demotable: `argv` and `contract`. No guard compares argv. The contract is compared as
a record field, not as a guard, so demoting it needs a new guard first.

## 3. What must be proved, and whether the trace holds it

For a field to move from key to guard, the system must prove two things:

- P1: every record carries a guard for that field.
- P2: that guard is validated before any cached output is exposed.

The trace holds P1 by construction for the four fields. `compile_guards` builds them from
`ExecutionIdentity` itself, not from observed reads
(`crates/tracejit-guards/src/lib.rs:2233`-`:2266`). It holds P2 in the hit path:
`validate_all` runs once per candidate immediately before restore
(`crates/tracejit-core/src/lib.rs:680`-`:706`).

The trace does not hold "the program never read the field". `getenv` is a userspace
lookup and produces no syscall, so the tracer cannot see it. That is why the key hashes
every variable (`crates/tracejit-core/src/lib.rs:1662`-`:1668`). Demotion does not need
that proof, because the guard compares the value whether or not the program read it.

## 4. What breaks if a demoted field was read

Nothing, when the guard passes: the guard compares the same value the key compared. When
the value differs, the guard fails and the run retraces
(`crates/tracejit-core/src/lib.rs:684`-`:700`). Only the cost changes. A mismatch pays one
guard evaluation plus a retrace instead of a cache miss. That is the 242 to 255 ms miss
against the 6.1 to 6.6 ms hit that TJ-EXP-002 reports. Those numbers are the owner's; I
did not measure them.

## 5. Failure modes

| # | failure | detection | prevention |
|---|---|---|---|
| F1 | demote a field with no guard (`argv`, `contract`) | none at runtime; a different command's output is served | only demote fields that `compile_guards` emits; assert coverage at record write |
| F2 | a record lacks the guard for a demoted field | the guard pass passes vacuously | coverage check at admission, fail closed; `admit_permission_manifest` is the existing pattern (`crates/tracejit-core/src/lib.rs:562`) |
| F3 | the guard reads a different source than the program | none | for environment, the guard reads the same process environment the child inherits (`crates/tracejit-core/src/lib.rs:1628`-`:1630`, `crates/tracejit-guards/src/lib.rs:1372`) |
| F4 | the value changes between the guard pass and restore | none; documented V1 race (`crates/tracejit-core/src/lib.rs:661`) | not widened by demotion: the key was never re-checked after the pass either |
| F5 | a demoted field changes often, so every run deopts | admission cost counts deopts (`crates/tracejit-cache/src/lib.rs:155`-`:162`, `crates/tracejit-core/src/admission_research.rs:92`) | the `auto` policy already refuses to trace when deopts dominate |

Hardest to catch: F5. It is not a correctness bug. Nothing fails. The cache just costs
more than a miss, and only the admission counters show it.

## 6. Smallest prototype

Do not touch `PreparedExecution::lookup_key` (`crates/tracejit-core/src/lib.rs:1652`),
`compile_guards` (`crates/tracejit-guards/src/lib.rs:2233`), or the hit path in
`core::run` (`crates/tracejit-core/src/lib.rs:420`-`:706`).

Prototype: one research-only module and one integration test.

1. Record one run of a command that reads one environment variable.
2. Build a reduced key that omits `environment`, using the same hasher and the same
   length-prefixed component framing (`crates/tracejit-core/src/lib.rs:1704`).
3. Look the record up by the reduced key, then run `validate_all` and the `GuardsPassed`
   typestate (`crates/tracejit-core/src/lib.rs:684`).
4. Change only that variable. Assert: the full key misses, the reduced key finds the
   record, the guard fails, and no output is exposed.
5. Change nothing. Assert: the reduced key finds the record and the guard passes.

That is two runs and one variable. It tests the four guarded fields and nothing else.

## Where this argument fails

- It does not cover `argv` or `contract`. The thesis is true only for fields that already
  have a guard.
- It cannot prove that a variable is unread. The trace has no `getenv` visibility.
- It says nothing about a field whose guard is weaker than the key. For the four fields
  the guard compares the same value, so this does not arise today. A future guard that
  compares a digest would need its own argument.
- It assumes the guard set is complete for the record. F2 is the load-bearing risk, and
  the prototype does not test it.
