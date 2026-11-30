# Safe by default: explicit reuse modes and project policy

Phase 7 made the contract *labelled*; Phase 8 makes it *chosen*. An ordinary invocation no longer
assumes anything about the target, because it does not reuse at all.

## Modes

| mode | traces | records | replays | who establishes the claim |
| --- | --- | --- | --- | --- |
| `native` (**default**) | no | no | no | nobody — the command just runs |
| `discover` | yes | yes | **never** | nobody; it produces evidence for a review |
| `conditional` | yes | yes | yes | the caller, by accepting an unverified assumption |
| `audited` | yes | yes | yes, inside `--contract` only | a reviewed workload contract |
| `enforced` | yes | yes | yes, with `--enforce` only | the sandbox was requested *and* reported installed |
| `empirical` | yes | yes | yes, in a separate identity | nobody; research only, never reported as certified |

`native` is not a policy flag bolted onto a caching path: `run()` returns a direct execution before
it computes an identity, opens the cache, or reads the negative store. The acceptance test asserts
that no cache directory is even created.

`discover` is the recording mode. It traces and stores, and the *lookup is skipped by construction*
rather than filtered later, so a future change to candidate selection cannot accidentally authorize
it.

`audited` and `enforced` are not reachable by setting a flag alone: the tier ceiling follows the
requested mode, so `--enforce` on a `conditional` invocation does not raise the ceiling, and
`--reuse audited` without `--contract` (or `--reuse enforced` without `--enforce`) is refused before
anything runs. A record written under one mode cannot serve another: the mode id and the digest of
the policy configuration that selected it are hashed into the reuse key, so `empirical` and
`conditional` records of the same command are distinct artifacts even though both claim T1.

Diagnostics separate assumed from established properties. Every run prints:

```
tier           T1 (conditional: assumes syscall-mediated observations (not verified))
observation    syscall-mediated
reuse          conditional (conditional: replay assumes syscall-mediated observations)
```

and `--json` carries `reuse_mode`, `certified` (true only for an enforced run whose record reports
an enforced tier) and `policy_config`.

## Project policy

Typing five flags per invocation is not a usability plan, so a project may declare its policy once
in `.tracejit.json`, discovered by walking up from the working directory:

```json
{"version": 1, "reuse": "conditional", "observation_model": "syscall-mediated", "admission": "always"}
```

- **Versioned**: an unknown `version` fails closed with the version named in the message.
- **Explicit**: unknown mode, model, admission or contract strings are errors, never ignored.
- **In the identity**: the file's BLAKE3 digest joins the reuse key, so editing it cannot reach
  records written under the previous policy. The test asserts exactly that.
- **Reported**: every run with a configuration prints its path and a digest prefix.
- **Not evidence**: the file records intent. Nothing verifies that its assumptions hold.

Precedence is flags over configuration over built-in defaults, and the contradictions are refused:
`conditional` with `--observation-model strict`, `audited` without a contract, `enforced` without
`--enforce`.

## Consequence for the known incorrect hits

The three Phase 6 counterexamples are unchanged as fixtures and still served by `conditional`
reuse — that is what the mode means. What changed is that the *default* cannot reach them. The
acceptance test runs `rdtsc`, `auxv` and `addr` three times each with no flags and asserts that no
decision is `Reused`, that the mode is `native`, that the bytes came from this execution, and that
no cache directory was created.

## Cost

Default execution now has no cache benefit at all. That is the honest price of not claiming an
assumption nobody established, and it is why the configuration file exists: a user who wants reuse
opts in once, in a file they can review, rather than by remembering a flag. The economic policies
(`--admission auto`) and the negative admission cache remain available inside `conditional`.
