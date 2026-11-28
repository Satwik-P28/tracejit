# TraceJIT — research poster outline

Format: A0 portrait, three columns, ~350 words plus four figures. Intended audience: systems /
build-systems researchers who will ask "why is this not just ccache?" within ten seconds, so the
answer is in column 1, not hidden.

## Header

**TraceJIT: conservative reuse of real commands — how often is it actually safe?**

`allocator-entropy-v1` · one audited glibc build · Landlock + seccomp · research preprint
`0.3.0-alpha.1` · no peer review

One-line thesis: *most plausible reuse is unsafe; measurement, not belief, decides*.

## Column 1 — the problem and the answer

* Content-addressed build caches (ccache, sccache, Bazel, Nix, Firebuild) assume the command is
  a function of its declared inputs. Real commands read paths nobody declared.
* TraceJIT traces with `ptrace`, records what the process actually observed, and reuses only if
  a revalidation pass proves those observations unchanged. Refusal is the default; there is no
  force flag.
* **Figure 1**: the pipeline — discovery (`GUARDED`) → validation → restore → reuse, with the
  refusal exits drawn as prominently as the hit path.
* The headline result is about *safety accounting*, not being fastest:
  **2 of 49 censused workloads reuse `GUARDED` (4.1 %)**; a controlled contract on an audited
  `glibc` raises the ceiling (12/49 and 19/49) at the cost of an audited libc and no `fork`/`exec`.

## Column 2 — what it costs and where it wins

* **Figure 2**: cost of one session, `bzip2 -9 -k` on 1 MiB, 25 invocations, cold cache inclusive.
  Native 2846.7 ms → TraceJIT 545.3 ms (**5.22×**, **80.8 % less cumulative time**).
  Firebuild 0.8.6.2: 3119.4 ms, no reuse — both Firebuild versions and ccache decline this work.
* **Deliberate losses.** Firebuild wins `gzip -k` with hash-only content, tuned `sed`
  (561.4 ms vs 885.8 ms) and cheap commands; ccache wins compilation by an order of magnitude
  (4.54 ms vs 65.18 ms per cached object). TraceJIT's niche is commands nobody else will cache,
  not the common case.
* **Figure 3**: break-even — the measured session, the strict-saving point and the model
  estimate, four definitions labelled so no reader can substitute one for another.

## Column 3 — what breaks, and why we say so

* **The race we cannot remove**: a writer that mutates an input between validation and restore
  can still be served stale bytes. Reproduced, retained as a counterexample, stated in the
  abstract (`docs/TOCTOU_CORRECTNESS_BOUNDARY.md`).
* **Timestamps**: restored outputs keep their recorded time, so downstream `make`/`ar` can
  consider an archive current (2 of 4 tested projects). `--normalize-output-metadata` exists and
  cannot fix it.
* **`PROVEN` ≠ equal.** It means seccomp + Landlock were installed for that execution. It is
  never a proof of equivalence. Artifact producers cannot currently be promoted under enforcement;
  a hard-killed restore is not atomic — the next run refuses and retraces.
* **Honesty box**: one host, one operator, no independent reproduction, no peer review. Cross-host
  CI is portability evidence, not reproduction.

## Footer

Artifact: `docs/REPRODUCTION_PACKAGE.md`; raw JSON for every number; `build_tables.py --check`
fails when prose and evidence disagree. Questions we expect: *"what is your incorrect-hit
rate?"* (0 in every dated run, with the race as the known boundary) and *"why not fix the race
with a kernel mechanism?"* (answers in `docs/FINAL_CORRECTNESS_CONTRACT.md` §11).
