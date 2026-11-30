# Execution contract hierarchy

A cache hit is a claim: "this execution is the one you would have run". Phase 6 discovered three
cases where that claim was false (`RDTSC`, `AT_RANDOM`, observed addresses) and the record said
nothing about it. Phase 7 makes the claim explicit and part of the identity.

## Tiers

| tier | who establishes it | what it means | how a hit happens |
| --- | --- | --- | --- |
| **T0 native** | nothing | no reuse | every invocation runs the program |
| **T1 conditional** | the caller, by accepting the default | reuse assumes the program's only observable nondeterminism is syscall-mediated | the default path |
| **T2 audited** | the caller, with `--contract <id>` | reuse only inside that named contract's identities | requires the record's contract id and the invocation's to agree |
| **T3 enforced** | the engine, with `--enforce` | seccomp and Landlock were requested and reported installed | requires both the record's tier and the invocation's ceiling to be T3 |

`--observation-model strict` is the refusal mode: it asserts a property (a program whose
observations are entirely syscall-mediated) that the engine cannot establish for an arbitrary
binary, so no record is eligible and the command simply runs. A caller who wants reuse must accept
T1; the assumption is printed on every run and stored in every record.

## The observation model

`ObservationModel::SyscallMediated` is the only model the engine can ever *serve*. It says: content
the program writes, reads, opens, maps or checks through the kernel is captured; anything it derives
from a hardware counter, the auxiliary vector, a stack or heap address, or processor identity is
*not* captured and may differ between the recorded execution and the replay.

`ObservationModel::Strict` says the opposite property is required. No record establishes it, so a
strict lookup returns nothing. This is the whole of the "strict mode": it is a refusal with a
reason, not an enforcement mechanism.

## Where the contract lives

Every stored execution carries `contract_version`, `contract_tier` and `observation_model`, and all
three are inputs to the reuse identity. The version is `7`; a record written by a build that thinks
of the contract differently cannot match a lookup from this one, and a record whose fields are
missing fails to deserialize (the fields are required) rather than being read as a weak default.
The schema migration to v3 deletes legacy rows instead of upgrading them, because a row written
before the hierarchy existed carries no evidence about which contract it belonged to.

The lookup key uses the **tier ceiling** of the invocation: T3 with `--enforce`, T2 with
`--contract`, otherwise T1. A T1 invocation therefore cannot reach a T3 record, and a T2 invocation
cannot reach a T1 record. The hit path re-checks the candidate's tier against the ceiling and
rejects it if the two disagree, so the key and the record cannot drift apart.

## Trusted computing base

What a T1 hit trusts:

1. The classifier and guard set captured every syscall-mediated observation that influences the
   program's output (the syscall tracer, the guard evaluator and the output precondition checks).
2. The program's *non*-syscall observations do not affect anything the caller cares about. This is
   the caller's assumption, not the engine's finding.
3. BLAKE3 is collision-resistant, and the cache directory is not adversarial.

What it does **not** trust: that the assumption in (2) is true. Phase 6 produced three
counterexamples; they are still served under T1 by design, and `strict` is the mode that refuses.

T2 adds: a reviewed contract id binds the executable and runtime identities to a documented
workload. T3 adds: the sandbox was installed and reported, so the set of reachable observations is
smaller — but "smaller" is still not "proved", because a T3 record says nothing about the programs a
sandbox permits.

## Cost

- T1 is the default, so an existing user loses nothing and gains a printed tier line.
- `strict` costs all acceleration for every workload. It is the correct choice for a caller who
  cannot audit the workload.
- Nothing silently upgrades a claim: with the fields required, a weaker record cannot be read as a
  stronger one, and a stronger invocation cannot read a weaker record.
