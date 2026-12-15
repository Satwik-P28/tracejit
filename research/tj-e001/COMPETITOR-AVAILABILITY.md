# TJ-E001 competitor availability and procedure (revision 1.3.27, 2026-12-15)

Status: **DOCUMENTED ONLY. NO COMPETITOR INSTALLED, BUILT OR EXECUTED. ZERO SPEND. Firebuild is
not executed here and no competitor comparison is executed.**

This note records what exists on this host and how the conditional secondary competitor comparison
would be run. It performs no execution and makes no comparison. Native rerun is mandatory and is
always reported; Firebuild is a conditional secondary comparison, not a prerequisite
(`PROTOCOL.md` §10, `protocol.json` -> `competitor_policy`).

## 1. What exists on this host

| Check | Result on 2026-12-15 |
| --- | --- |
| `command -v firebuild` | not found (`firebuild: not installed`) |
| Firebuild binary, package or source tree in this workspace | none found |
| Local pinned Firebuild archive | none present |
| Network retrieval, download or package installation | **not performed** |
| Competitor execution or benchmark | **not performed** |

No Firebuild version, configuration or digest is claimed. Freeze-before-execution fields are
therefore unset until the qualified host has a pinned Firebuild artifact. The report state for
the competitor is **COMPETITOR UNAVAILABLE** unless a future qualified host installs or builds a
frozen Firebuild under the zero-spend rule. No superiority over Firebuild is claimed.

## 2. What would have to be frozen first

Before any competitor execution, the frozen record must name:

1. Firebuild version, source revision or release artifact and its SHA-256.
2. Build or installation configuration, compiler and dependency versions, and build commands.
3. The observation contract and how a Firebuild cache hit is verified.
4. Output verification: the same applicable oracle as TraceJIT for the workload's contract.
5. Cache preparation and cache directory policy, separate per trial and arm as for TraceJIT.
6. Invocation scope: the exact command argument vector and the same frozen inputs.
7. Supported-workload criteria, decided before outcomes and never changed after an outcome.
8. Resource requirements: CPU, memory, disk, temporary directories and timeout values.

Freezing these does not authorise execution; a separate clearance grant and the qualified host
are still required.

## 3. How it would be run (no execution now)

1. On the qualified, pinned host only, build or install the frozen Firebuild from its pinned
   artifact with zero spend. Record the built binary digest and configuration. If it cannot be
   installed or run under the zero-spend constraint, record **COMPETITOR UNAVAILABLE** and score
   nothing.
2. For each supported workload, use the same command, same input bytes and pre-state, same output
   contract and the same host pin as the registered TraceJIT and strict-native arms. Firebuild
   and TraceJIT use separate cache roots and separate trials; the arms are never mixed.
3. A Firebuild cache hit must pass the same applicable oracle as TraceJIT: exact stdout, stderr,
   exit status, file contents, directory entries, file types, symlink targets and required
   permission metadata. An unresolved observation is not a pass.
4. Compare only matched pairs: same command, input bytes, output contract and host pin. A
   comparison that changes the workload, output contract or environment is reported as
   **unmatched** and excluded from the competitor table. Unsupported workloads are marked
   unsupported and are not scored.
5. Report the full population, including misses and refusals; never claim a speedup on selected
   hits alone. Competitor results never enter the registered decision states and never decide the
   economic conclusion.
6. If Firebuild is unavailable, unsupported or unmatched, record **COMPETITOR UNAVAILABLE** or
   the exact exclusion reason, with no imputed values.

## 4. Why no competitor run happens now

The host is not qualified (`BLOCKED_ON_HOST_QUALIFICATION`), no Firebuild exists here, and the
task authorises documentation only. No install, build, download, benchmark or competitor
invocation was made. The competitor policy in `PROTOCOL.md` §10 and `protocol.json` is unchanged.
