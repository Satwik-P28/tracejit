# TJ-DIFF-001 — TraceJIT differentiation analysis

| item | value |
| --- | --- |
| Status | Analysis and literature record only. No experiment, benchmark, build, code change, or spend. |
| Date | 2026-12-15 |
| Branch | `research/tj-diff-001` |
| Base | `main` `4c17dcd` (`4c17dcd56e9cd8167590d350084d0c6a7dc753d1`) |
| Question | What could TraceJIT do, in principle, that established caching, memoization, incremental build systems and conventional execution reuse cannot — and what would count as scientific value beyond conventional caching? |
| Non-claim | This record proposes no campaign and makes no performance or novelty claim. It does not reopen any frozen or killed record. |

**Labels used below:** **FACT** is stated in a cited repository record or verified literature. **ARGUMENT** is derived here from stated premises. **HYPOTHESIS** is plausible but unverified; novelty claims marked unverified are not established.

## 0. Binding history and scope

- **FACT.** TJ-E001 is frozen at `BLOCKED_ON_HOST_QUALIFICATION` (`research/tj-e001/FREEZE.md`, `research/tj-e001/STATE.md` on branch `research/tj-e001-eligibility-weighted-economics`, head `6eaccdd`). It has no host pin, no pilot and no measured economic conclusion. This record does not rewrite, replace or revive it, and does not substitute an experiment for it.
- **FACT.** TJ-ALG-001 and TJ-ALG-002 are killed at their design gates and get no further pursuit (`research/tj-alg-001/SCREEN.md` and `DIAGNOSTIC.md` on branch `research/tj-alg-001`; `research/tj-alg-002/CLOSURE.md` on branch `research/tj-alg-002`, disposition `KILLED_AT_DESIGN_GATE_MECHANISM_NOT_SEPARABLE`). TJ-ALG-001's screen killed the general mechanism on the prior evidence, and its bounded diagnostic measured a conventional child-stage memoisation pattern, not a TraceJIT-specific acceleration. No child-stage reuse proposal is revived here under another name.
- **FACT.** TJ-ECON-001 is a closed bounded descriptive record (`research/tj-econ-001/REPORT.md`, `research/tj-econ-001/CORRECTION.md`, `research/tj-econ-001/BLOCKER-AUDIT.md`). Its hit times are 2.922, 3.115, 4.693 and 29.484 ms; delivery shares are 26.4–52.9 %. Its startup field is tick-quantised and invalid, so true startup is unknown, and every startup-inflated total, accounted total and `U/H` value is withdrawn. Only `D`, `C`, `H`, break-even, delivery shares and the non-startup fixed sum survive.
- **FACT.** TJ-P0-INTEGRATION-VERIFY-001 is closed `VERIFIED_WITH_LIMITS`. The supporting records are `research/p0-observation-audit/INTEGRATION-VERIFY.md` and `research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`; the integration record notes that the asserted approval artifact was not located.
- **FACT.** TJ-T2-002 found that the 3-in-500 abort was a `link(2)`-versus-`rename(2)` race in backup creation, not a defect in backup cleanup (`research/tj-t2/report-002-backup-link-abort.md` on branch `research/tj-t2-002-cleanup-abort`). The candidate fix is PR #86 on `fix/backup-link-enoent-refusal` (commits `59dc47b`, `7c28202`); it was unmerged relative to `main` at this base. It fixes error classification and cleanup, not an established stale-output defect.

**Scope.** This record uses the repository's closed records and public prior art. It classifies implementation optimisations separately from theoretical limits, and it keeps “what is measured” separate from “what could follow.”

**Short answer.** TraceJIT's strongest candidate differentiation is **not** “transparent caching” by itself. Firebuild already intercepts unmodified processes and caches their outputs. Its strongest candidate is a **fail-closed soundness boundary for transparent reuse**: it admits reuse only when every observed dependency has a synchronous guard, and it refuses clocks, randomness, inherited or shared state and unmodelled syscalls instead of guessing. The scientific value would be a precise characterization and cost lower bound for that boundary — especially what must be refused — not another cache with a better hit rate. No verified result yet shows TraceJIT beating a competent conventional cache or Firebuild under equivalent information and preprocessing.

## 1. The fundamental cost of correctness-preserving reuse

**FACT.** TraceJIT's contract is pathname-visible observable equivalence under a modeled syscall taxonomy (`docs/FINAL_CORRECTNESS_CONTRACT.md`). `PROVEN` means the declared policy was installed and the execution observed under it; it is not an equivalence proof (`docs/TOCTOU_CORRECTNESS_BOUNDARY.md` §3).

**ARGUMENT (information lower bound).** Let a recorded execution `R` have observable result `O(R)` (stdout, stderr, exit status, output file bytes, metadata and recorded side effects). Let `x` be the external state at reuse time. A reuse decision is sound only if `O(x) = O(R)` for every state consistent with what the validator checked. If an input component can take `K` distinguishable states and at least two of them produce different observables, any sound validator must receive at least one bit that separates the recorded state from every output-changing alternative — at least `log2 K` bits for that component, or a trusted summary with the same distinguishing power. For an ordinary writable `n`-byte file whose bytes can all affect the output, `K = 2^(8n)`, so a black-box validator must read all `n` bytes, or consume a trusted summary that changes whenever those bytes change. Reading `n` bytes and hashing them satisfies `O(n)`; metadata alone does not.

This is an information bound, not a wall-clock bound. Three qualifications matter:

1. **The bound is per output-relevant state.** A command with no file input, such as `/bin/true`, does not need file hashing, but it still pays process start, lookup and guard dispatch.
2. **A trusted summary can be sublinear.** `fs-verity` can expose a stored file digest in constant time after the file is made read-only and verified by the filesystem, with reads checked against the Merkle tree (Linux kernel, `fs-verity` documentation). That changes the available validator, but only for files prepared under that immutable contract; it does not cover ordinary writable inputs or mutable metadata/pathnames.
3. **A cryptographic hash is a computational assumption, not an absolute proof.** Hash comparison reads the whole input and accepts a collision risk. Treating it as practically sound is standard; claiming information-theoretic zero error would be false.

**ARGUMENT (second lower bound: output verification).** Unless the cache itself has a trusted integrity guarantee, cached bytes must be verified before exposure. `docs/VALIDATED_REPLAY_PERFORMANCE.md` records why fused hashing/copying and streaming with a hash trailer were rejected: they expose unverified bytes. For output size `s`, verified replay therefore includes at least reading and hashing the cached output plus the final copy to the caller or file. That cost grows with output size and does not disappear when validation of inputs is perfect.

**ARGUMENT (fixed cost).** A separate process must start, look up a record, decode it and run every guard. For cheap workloads this fixed block is the binding constraint. TJ-ECON-001 measured the non-startup fixed sum at 0.527–0.606 ms, which is itself a lower bound because true startup is unmeasured. For `/bin/true`, the non-startup fixed sum (0.527 ms) already exceeds native latency (0.401 ms), and the total hit is 2.922 ms. The hit for `gzip-c-64k` is 3.115 ms against 2.205 ms native.

**Implication for cheap workloads.** For a command whose native run mostly reads or copies a small input and does little compute, sound reuse asks the machine to read/hash the input again, verify the cached output, and pay fixed startup/lookup. That is more work than running the command. No amount of constant-factor tuning removes this structure; optimisations can only lower the constant. Cheap workloads become reusable only when the command is given a cheaper trusted input identity (for example immutable `fs-verity` inputs), when the program is changed to declare a contract (which changes transparency), or when the workload becomes compute-heavy enough that saved computation exceeds validation plus delivery.

**Scientific value beyond caching.** A useful scientific result here would be a bound and a sharp refusal boundary, not "we can cache X." **HYPOTHESIS:** a clear characterization of which Linux observations can be guarded soundly at what minimum cost is publishable even if the answer is mostly negative. Novelty of this exact formulation is unverified; see §11.

## 2. Workload classes where transparent reuse is economically meaningful

**FACT — the only measured anchor is TJ-ECON-001.** It studied eight synthetic local workloads on one host and session; four were admitted. The table uses only its corrected values (`research/tj-econ-001/REPORT.md` §1, §9; `CORRECTION.md`).

| workload | native `D` (ms) | cold `C` (ms) | hit `H` (ms) | `H / D` | delivery share of `H` | delivery (ms) | non-startup fixed sum (ms) | residual incl. startup (ms) | break-even |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `true` | 0.401 | 47.560 | 2.922 | 7.28× | 26.4 % | 0.77 | 0.527 | 1.323 (45.3 %) | never (`D ≤ H`) |
| `gzip-c-64k` | 2.205 | 34.148 | 3.115 | 1.41× | 27.9 % | 0.87 | 0.535 | 1.278 (41.0 %) | never (`D ≤ H`) |
| `gzip-c-1m` | 30.942 | 54.312 | 4.693 | 0.15× | 36.0 % | 1.69 | 0.553 | 1.585 (33.8 %) | 1 on median; 2 on one of ten hits |
| `gzip-c-16m` | 519.009 | 536.160 | 29.484 | 0.06× | 52.9 % | 15.59 | 0.606 | 5.524 (18.7 %) | 1 |

Delivery is `guard_validation + guard_recheck + cas_restore + stdio_replay`; presentation is counted separately. True process startup is unknown and remains inside the residual. Input and output size grew together in every admitted workload, so these rows cannot separate their effects.

**ARGUMENT (economic condition).** A hit saves money only if `D > H`. If there are `n` hit opportunities after one cold traced run, the session saves money only if

```text
n · (D − H) > C − D
```

with the repository's break-even convention (`max(1, ceil((C − D) / (D − H)))` when `D > H`). On the anchors, the cold premium `C − D` is 17.2–47.2 ms. The two closing rows have large native-to-hit margins (`D − H` of 26.2 ms and 489.5 ms), so one hit on the median repays the cold premium. The two non-closing rows cannot repay anything because `D ≤ H`.

**Ranges supported by this anchor, and only this anchor:**

- **Hit time:** 2.922–29.484 ms; **delivery share:** 26.4–52.9 % of the hit (0.77–15.59 ms); **non-startup fixed cost:** 0.527–0.606 ms; **true startup:** unknown, so the total hit floor cannot be stated.
- **Economics close on the measured anchors** when native work is tens to hundreds of milliseconds while the hit is single-digit to a few tens of milliseconds: `gzip-c-1m` (`D ≈ 31 ms`, `H ≈ 4.7 ms`, delivery 36.0 %) and `gzip-c-16m` (`D ≈ 519 ms`, `H ≈ 29.5 ms`, delivery 52.9 %). The latter shows that a high delivery share is tolerable only because native work is very large.
- **Economics do not close** when native work is below the hit: `/bin/true` and `gzip-c-64k` never break even, even though their delivery share is lower (26.4–27.9 %). Smaller delivery does not compensate for `H > D`.
- **Conditional range for other workloads:** the candidate needs `D > H` and enough repeated hits to cover `C − D`; from the observed anchor this points to repeated commands with substantial compute relative to input/output bytes (roughly tens of milliseconds or more of native work for MiB-scale I/O), not commands under a few milliseconds. **HYPOTHESIS:** real workloads with a high compute-to-I/O ratio and repeated invocations are the economically meaningful class. It is not verified outside this one host/session and four synthetic workloads.
- **Unresolved ambiguity:** because input and output grow together, the record cannot say whether the crossover is driven by input validation, output delivery, or both. Any range that names "input size" or "output size" alone is extrapolation.

## 3. Information requirements for sound reuse decisions

**FACT.** TraceJIT must record and guard the execution's pathname, environment, executable/loader identity, file observations, permissions, descriptors and observable outputs; its fail-closed rule refuses what it cannot model (`docs/FINAL_CORRECTNESS_CONTRACT.md`; `PROJECT_STATE.md` safety invariants).

**ARGUMENT — what must be observed.** For whole-command reuse of an unmodified process to be sound under a stated observation contract, the record must cover every external value that can affect the observable result:

- command identity: executable and interpreter/loader content and metadata, dynamic libraries, argv, cwd, root/mount namespace;
- environment: every application-visible variable, locale/timezone, tunables, hash seeds, resource limits;
- identity and authority: uid/gid/groups, umask, capabilities, LSM label, user namespace, process limits;
- filesystem: every pathname resolution and mount, file content and metadata (mode, owner, type, xattrs, ACLs, flags, link topology), directory enumeration, output destination pre-state;
- descriptors and IPC: stdin and inherited descriptors, types, flags, offsets, pipe/socket/terminal state, shared memory, message queues, signals;
- dynamic and external state: clocks, random sources, PIDs, `/proc` and `/sys` observations, network endpoints and remote responses;
- outputs: stdout, stderr, exit status, restored files and their metadata, and any modeled side effects.

The record need not include a read whose value provably cannot affect the output, but a trace shows **access**, not **causal influence**. That distinction is central: conservative validation must include every observed read, even an incidental one. Determining the true causal slice requires program semantics or analysis beyond syscall observation.

**ARGUMENT — what is not observable at acceptable cost with current Linux facilities.**

1. **User-space-only inputs.** A vDSO clock read, `RDRAND`/`RDSEED`, a hardware performance counter, or a read from a shared writable mapping can change output without a syscall at the moment of use. Two runs can have the same ptrace/seccomp syscall transcript and different results. Under a syscall-mediated observer, these are indistinguishable; refusing them is the only sound unprivileged choice. Seccomp can filter or notify on syscalls, and ptrace can stop at syscalls, but neither observes arbitrary user-space instructions or shared-mapping writes (Linux `seccomp` documentation; `fanotify(7)`).
2. **Complete change notification for ordinary files.** Metadata (size, mtime, ctime, inode) is not a content proof: a same-size rewrite with restored timestamps defeats it. `inotify`/`fanotify` are not complete oracles at acceptable cost: event queues overflow, mmap/msync/munmap changes may not be reported, network-filesystem changes are not reported, and watches are inode- or mount-scoped with race windows (Linux `inotify(7)`, `fanotify(7)`). Full content hashing remains the fallback.
3. **Atomic validate-and-expose.** There is no user-space transaction that validates all inputs and exposes all outputs atomically against an unrelated writer. `docs/TOCTOU_CORRECTNESS_BOUNDARY.md` records the residual window: a mutation after the single guard pass before exposure produced `Reused` with old-input output. Landlock restricts the traced process tree; it does not stop an unrelated process from modifying the workspace. This is a fundamental limit for arbitrary live workspaces, not only a missing guard.
4. **Parent-owned descriptor state.** Flags and offsets of an inherited open file description belong to the description and can be changed by the parent/other holder. A process-local guard cannot freeze them; the P0 record refuses inherited descriptor-flag queries for this reason (`docs/INHERITED_DESCRIPTOR_SEMANTICS.md`; `PROJECT_STATE.md`).
5. **Remote or nondeterministic state.** Network responses, remote databases, clocks and entropy cannot be observed completely and reproduced by local guards. A controlled contract can fix time/entropy or declare a remote input, but that is no longer transparent reuse of the unmodified command.
6. **Causal provenance.** A syscall trace does not prove that an observed input did not affect output through an unmodelled path, nor that an unobserved state had no effect. This is the practical face of program-equivalence undecidability (Rice 1953): no general algorithm can decide arbitrary semantic equivalence, so a fail-closed system must state a contract and refuse outside it.

**ARGUMENT — boundary of the claim.** These are indistinguishability statements relative to an unprivileged, low-cost, syscall-mediated Linux observer. Privileged tracing, hardware features, read-only snapshots, `fs-verity`, or workflow-level immutability can move a specific case inside the boundary, but they require setup, privilege or a changed workflow. They do not provide general, transparent, low-cost observation of every input.

## 4. The cost of validation relative to native execution

**ARGUMENT.** Write native cost as roughly `read(input) + compute + write(output)` and hit cost as roughly `fixed + validate(inputs) + verify/restore(output) + deliver(output) + residual`. Reuse saves `compute`; it pays a second inspection of inputs, cached-output verification, delivery and fixed overhead. Validation alone exceeds native execution when:

- native compute is small compared with input bytes (copies, filters, hashes, trivial utilities);
- conservative observation validates files the command read only incidentally;
- validation must read and hash every byte because no trusted immutable digest exists;
- the output is large, so verification and delivery dominate even when input validation is cheap;
- process startup, SQLite lookup and record decode already exceed native latency.

The crossover depends on: compute per input byte; output size relative to compute; number and type of inputs; whether trusted constant-time identity (`fs-verity`, immutable content store) is available; hash throughput and storage bandwidth; page-cache warmth; number of guards and syscalls; cold premium amortisation; hit rate; and whether validity can be narrowed without semantic analysis.

**FACT from TJ-ECON-001.** `/bin/true`: `H = 2.922 ms` against `D = 0.401 ms`; non-startup fixed sum 0.527 ms alone is larger than native. `gzip-c-64k`: `H = 3.115 ms` against `D = 2.205 ms`. `gzip-c-1m`: `H = 4.693 ms` against `D = 30.942 ms`, with guard validation 1.107 ms and stdio replay 0.585 ms. `gzip-c-16m`: `H = 29.484 ms` against `D = 519.009 ms`, with delivery 15.59 ms (52.9 % of the hit), of which stdio replay is 10.005 ms. Thus validation/delivery is not only a small-workload problem: large outputs make delivery the main hit cost, while fixed startup dominates tiny commands.

**ARGUMENT.** The crossover is not a single command-duration threshold. It is the point where saved computation exceeds the sum of all inspection and delivery terms. A command can be long because it sleeps or waits on I/O while doing little computation; such a command may still lose. Conversely, a short command can win only if it has a trusted cheap input identity and minimal output. **HYPOTHESIS:** for ordinary writable inputs, the useful region is compute-heavy commands with modest output, unless output is elided or delivered by a cheap mechanism; this is not established by the anchor because size and output were confounded.

**Implementation optimisations vs theory.** Faster BLAKE3, SIMD, lazy record decode, SQLite tuning, restore elision and better admission lower constants or avoid bad candidates. They do not remove the information bound, the verify-before-expose requirement, or the fixed process/lookup cost. `docs/VALIDATED_REPLAY_PERFORMANCE.md` §3 explicitly rejects fused hash-and-copy, streaming with a hash trailer, metadata-only fast paths and cached guard results because they weaken the guarantee.

## 5. Practical limitations of automatic dependency observation

| channel | what observation can capture | limitation | classification |
| --- | --- | --- | --- |
| Filesystem content | Open/read paths, file bytes via content guards | Same-size/same-timestamp rewrite defeats metadata; full hashing costs `O(size)`; output restore needs pre-state and metadata guards | Content hashing is fundamental for arbitrary mutable files; specific missing guards are engineering gaps |
| Directories and filesystem features | `getdents` payload, mount/fs identity, directory metadata | Directory padding, one-read-size limits, overlayfs unsupported outputs, ACL/xattr/flag details, race during enumeration | Padding/limit/overlayfs support are engineering gaps; concurrent directory mutation and unsupported fs semantics are fundamental under the current contract |
| Permissions | Mode, owner, umask, ACLs, capabilities, set-id bits, parent authorization, mount context | The P0 audit reproduced wrong restored modes because umask was absent from identity and only pre-state class was compared; complete permission modeling is large and host/ACL dependent | The recorded umask defect is an engineering gap (observable and guardable); full authorization equivalence under arbitrary mount/ACL/idmap configuration is a hard modeling boundary |
| Descriptors and IPC | Descriptor type/flags/offset at trace time, modeled pipe/socket state | Inherited descriptions are shared with the parent; flags can change after trace; pipes/sockets/terminals can be driven by other processes; shared mappings are not fully observed | Owned regular-file descriptors are engineering; inherited shared state and external writers are fundamental for reuse without freezing participants |
| Environment and process identity | Full environment hash, argv, executable/loader, cwd, uid/gid, limits, namespaces | Must include every application-visible variable; runtime reads more state (locale files, tunables, `/proc`, `/sys`) that must also be guarded; environment can encode hidden workflow inputs | Capturing known channels is engineering; guaranteeing completeness of all runtime interpretation is a contract boundary |
| Time and randomness | Syscall reads of clocks/`getrandom` can be classified; vDSO/CPU instructions may be invisible | A clock always advances and entropy is not reproducible; refusal is correct unless a contract fixes them, which changes semantics | Fundamental for transparent reuse |
| Network and remote state | Socket syscalls and endpoints can be observed/refused | Remote responses, DNS, time-varying services and peer state cannot be snapshotted or guarded locally | Fundamental |
| Concurrency and side effects | Recorded writes and modeled outputs can be guarded/restored | External writers race validation-to-restore; signals, device writes, shared memory and service side effects may be observable outside the record | TOCTOU and external shared state are fundamental without an exclusive snapshot/isolation protocol; missing side-effect modeling is engineering plus explicit refusal |
| Failure handling | Errors during backup/link/cleanup can be classified | TJ-T2-002's `link`/`rename` race was misclassified as fatal instead of refusal; candidate PR #86 is unmerged; a 500-trial post-fix sweep was one observation, not proof of elimination | Engineering and availability, not a violation of observation equivalence |

**FACT.** The P0 observation-completeness audit found that restored output mode was replayed while `umask` was absent from the reuse identity; seven reproductions matched content, stdout, stderr and exit while mode differed (`docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md`). The P0-F1 design and evidence record the repair approach (`docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`, `docs/P0_F1_PHASE_D_EVIDENCE.md`). This is evidence that automatic observation is incomplete in practice, and that completeness must be audited channel by channel.

**FACT.** Phase 12's directory guard recorded raw `getdents64` padding that the kernel does not initialize; the repair compared only the initialized prefix and restored reuse up to 10,000 entries (`PROJECT_STATE.md` Phase 12–13). This was an implementation/contract defect, and reading uninitialized padding is declared outside the syscall-mediated contract. It is not a fundamental limit of directory validation once the contract is stated.

**ARGUMENT — what is fundamental.** Fundamental limits are: (a) inputs not mediated by traced syscalls (vDSO time, CPU entropy, shared writable mappings); (b) concurrency between validation and exposure without a freeze/snapshot; (c) remote/nondeterministic state; (d) semantic causality that a trace cannot reveal; and (e) observable side effects that whole-command replay would suppress. Engineering gaps are specific unmodeled syscalls, filesystems, metadata fields, permission layers, guard bugs, and error classification, as long as the channel is observable and can be added to the contract.

## 6. Conditions where explicit caching is impractical

**FACT.** Conventional systems rely on declarations or language/tool structure:

- **ccache/sccache** are compiler wrappers; they key on compiler/options and source/preprocessed content (ccache direct/depend modes, inode cache; sccache preprocessor cache and compiler/environment inputs). They do not transparently cover non-compiler commands.
- **Bazel/remote cache** keys a declared action on its command, arguments, environment, platform and declared input Merkle digests. Dependencies must be in the action graph; conventional Bazel does not discover arbitrary hidden inputs to an unmodified command.
- **Language-level memoization** (`functools.cache`, `lru_cache`) keys only function arguments and assumes the function is pure; file, environment, time and network dependencies are invisible unless the caller encodes them.
- **Container image layer caching** reuses a layer when the instruction and its declared build context match. It does not automatically invalidate a `RUN` step for files or network state that the instruction does not declare; cache mounts and `--no-cache` are explicit workarounds.
- **Page cache and overlayfs** avoid repeated physical I/O and share lower image layers; they do not decide semantic result equivalence, and overlayfs copy-up changes writable state per container/layer.

**ARGUMENT — workloads explicit systems cannot cover transparently.** Ad hoc unmodified commands and shell pipelines outside a build graph; legacy binaries without source or build metadata; scripts whose paths, environment or configuration are computed at runtime; non-compiler data transformations, compression, conversion and analysis run directly; and workflows assembled in a terminal or CI job where the dependency set is not written down. TraceJIT's observation could, in principle, discover dependencies for exactly these cases. But it covers only the subset whose observations are syscall-mediated, deterministic and modeled; TJ-ECON-001 admitted only four of eight benign workloads (`true`, `gzip -c`; `gzip -kf`, `wc`, `cat`, `sed` refused), and other repository records show many allocator-using or clock-reading tools are refused. Transparency does not make an ineligible workload reusable.

**ARGUMENT — is transparency worth its validation cost?** Only when all of the following hold: (1) no correct explicit declaration is already available or the declaration is error-prone; (2) native computation saved exceeds validation, verification, delivery and fixed overhead; (3) the workload repeats enough to amortize the cold trace and capture; (4) the command stays inside a sound observation contract. When a correct explicit cache exists, conventional keying usually costs less at hit time because the dependency set is already known and does not have to be rediscovered from a trace. If the explicit cache is wrong or incomplete, a stale hit is a correctness advantage for the fail-closed system — but the comparison must be against a **correct** explicit baseline with equivalent inputs, not an incomplete key.

**FACT from repository records.** A declared-input baseline in `benchmarks/declared_input/` served a measured stale hit when an undeclared `GZIP` variable changed, while beating TraceJIT hit latency at most sizes except the 16 MiB vs CLI comparison (`PROJECT_STATE.md`, Phase 11). Phase 13 found that discovery beat a conservative declaration at 2,000 files from 50 ms upward, while the conservative declaration won at 100 files (`PROJECT_STATE.md`, Phase 13). These are bounded prior records, not a new measurement. They support the hypothesis that discovery's value is coverage of undeclared dependencies, not lower hit latency.

**FACT — transparency is not unique.** Firebuild also intercepts processes and their children, caches outputs, and replays results when commands, parameters and environment match; it reports automatic behavior-based caching and content validation (`https://github.com/firebuild/firebuild`; `docs/COMPETITIVE_EVIDENCE_AUDIT.md`). TraceJIT's defensible distinction is therefore the strict fail-closed contract and refusal boundary, not automatic discovery by itself.

## 7. Fundamental limits on achievable reuse efficiency and open scientific questions

**ARGUMENT — efficiency ceiling.** For one repeated command, let `p` be the fraction of invocations that pass every guard, `D` native cost, `C` cold cost, `H` hit cost and `N` invocations. Total saving is at most `N·p·(D − H) − (C − D)` (ignoring misses caused by mutation, which add recomputation and retracing). Therefore reuse efficiency is bounded by: (i) the eligible fraction of invocations (deterministic, syscall-mediated, modeled, permitted, supported filesystem); (ii) the fraction `(D − H)/D` that validation, verification and delivery leave; (iii) amortisation of the cold premium; and (iv) cache retention/eviction. If validation reads all `n` input bytes and hashing/writing output costs `s`, `H` cannot fall below the corresponding I/O and fixed work unless a trusted summary or different workload contract exists. No admission policy or cache replacement policy can make an ineligible or `H > D` workload profitable.

**FACT — theoretical limits from established work.**

- General program equivalence is undecidable: no algorithm decides all non-trivial semantic properties of programs (Rice, 1953). Thus no fully general black-box system can prove all dependencies or equivalence from traces alone.
- For equal-size, unit-cost pages with known future requests, Belady's MIN is optimal (Mattson et al., 1970). This is an upper bound for an idealised model, not a practical predictor of future invocations.
- For variable-size/variable-cost offline caching, optimal selection is strongly NP-hard (Chrobak et al., 2012). Exact optimal retention is therefore not a realistic general requirement; practical systems use online heuristics.
- Build-system theory separates the scheduler from the rebuilder; minimal and correct rebuilding is defined relative to a dependency graph and traces. It does not supply automatic discovery of the graph from an unmodified binary (Mokhov, Mitchell & Peyton Jones, 2018).
- Budgeted materialisation over a DAG with coupled reuse values is a separate optimisation problem; TJ-CACHE-001 is a model record (`REVISE`), not a runtime result, and does not solve the transparent-reuse question.

**Open scientific questions vs engineering measurements:**

- **Analytical/open, within this record's scope:** What is the minimum information a sound validator must obtain for a given observation contract, and which Linux observation channels make transparent reuse impossible at acceptable cost? The counting argument and indistinguishability cases here are a starting point, not a complete theory. **HYPOTHESIS (unverified):** a precise characterization linking observable program behaviour, kernel mediation and validation cost would be a genuine contribution beyond “another cache.” I did not find a verified prior paper stating TraceJIT's exact formulation; novelty is unverified.
- **Analytical/open:** When can a cheaper trusted summary (immutable digest, kernel-enforced version, certificate) replace full re-inspection without changing what is guaranteed? `fs-verity` gives one special case; a general account for mutable Linux workflows is not established by the cited records.
- **Engineering measurement, not open science:** actual hit latency, startup cost, delivery share, eligibility census, guard coverage, cache policy performance, crash atomicity and error classification (including TJ-T2-002/PR #86). These require a host and a protocol; TJ-ECON-001 is descriptive, and TJ-E001 remains the frozen, host-blocked economic test. They must not be replaced by another experiment here.
- **Semantic/certificate reuse:** For restricted problem classes, checking a certificate can be cheaper than recomputation; the repository's Phase 14–15 prototypes are synthetic and outside the engine. They do not demonstrate whole-command transparent reuse and are not a route this record revives. Whether a general result exists is theoretical and separate from TraceJIT's engine.

## 8. Strong conventional baselines and equivalent-information requirement

Any future proposal must beat the strongest applicable conventional baseline, not a default or deliberately incomplete one. These are the baselines this record would require.

**ccache or sccache.** Configure the compiler wrapper in its best relevant mode (ccache direct/depend and inode caching; sccache preprocessor cache and local/remote storage), with the complete compiler, options, source, header/includes, environment and working-directory inputs. The baseline must be given the same dependency set that TraceJIT observes, the same hash algorithm/implementation and the same preprocessing budget; otherwise a TraceJIT win may only be a more complete key or faster implementation. A miss or stale hit caused by an intentionally omitted include or environment variable is not a baseline win.

**Bazel or remote action cache.** Use a correct action graph whose action key includes command, arguments, environment, platform and input Merkle digests, with local and/or remote cache warmed according to the comparison. Compare on workloads that Bazel can express; do not compare against a missing or incomplete action key. For unmodified ad-hoc commands that Bazel cannot express, the claim is coverage/transparency, not speed, and must be reported separately with the baseline's scope stated.

**Memoization at the language level.** Use a correct memoization facility (`functools.cache`/`lru_cache` or equivalent) on a pure function with all dependencies passed as arguments, or explicitly supply the same external dependencies. If the workload has hidden file/environment/time/network inputs, a plain argument cache is not a correct baseline for those inputs; compare against a wrapper that passes them explicitly, not against a stale cache. For process-level reuse, language memoization is a lower-level comparator, not a replacement for whole-command tracing.

**Container image layer caching.** Use the real builder cache with the same instruction sequence, build context and cache state; treat `RUN` layers as reusable only when their declared inputs match. Since Docker does not automatically invalidate `RUN` for every undeclared external input, a comparison must also include a correct explicit key or a `--no-cache`/cache-mount policy where needed. Image layer caching is a build-step comparator, not a runtime-command cache.

**Page cache and overlayfs.** Include the OS's own reuse: warm page cache for reads, shared lower layers and copy-up cost for overlay filesystems, and normal filesystem cache state. Compare against native execution with the same warm OS cache and storage, not cold disk for native and warm cache for TraceJIT. Page cache and overlayfs reduce I/O latency but do not decide semantic output reuse, so they set the I/O floor and can erase apparent gains from caching file bytes.

**Firebuild (closest transparent-builder baseline).** Because Firebuild also intercepts unmodified processes and their children and revalidates recorded inputs by content hash, it must be included whenever the claim is “automatic reuse of unmodified commands.” Use a fixed, disclosed version and configuration, and compare under the same observation information; repository records already document version/configuration sensitivity and clock-output differences (`docs/COMPETITIVE_EVIDENCE_AUDIT.md`, `docs/FIREBUILD_CROSS_VERSION_RESULTS.md`). Do not claim a win against a configuration that was not run or an older version with a known limitation if a current configured version does better.

**What “equivalent information and comparable preprocessing resources” means concretely.** For a proposal and its baseline on the same workload and host:

1. **Same dependency information.** The baseline receives every input identity the proposal uses (or that its dependency model requires): executable/toolchain, arguments, environment, cwd, files/headers/directories, credentials/permissions, and output destination pre-state. Discovery cost is counted once, either outside both arms or inside both arms with the same instrumentation budget.
2. **Same preprocessing/instrumentation budget.** If the proposal traces or classifies during the timed run, the baseline gets an equally strong preprocessing/tracing pass or the proposal's discovery phase is separately measured and reported. Comparing a traced candidate to an untraced explicit cache is not equivalent.
3. **Same cryptographic and validation policy.** Same hash algorithm and implementation/hardware acceleration, same content-vs-metadata policy (content unless the baseline also has a trusted immutable digest), same guard coverage and verification before exposure. A weaker key or metadata-only baseline is not a strong comparator.
4. **Same cache and storage conditions.** Same cold/warm state, cache size/eviction policy where relevant, local/remote placement, page-cache warmth, filesystem, output size, restore/durability requirements and concurrency conditions.
5. **Same admission and repetition model.** Same invocation sequence, hit/miss opportunities, trace/capture premium accounting and break-even definition; report cold-inclusive and steady-state separately if both are used.
6. **Correct comparator on coverage.** If a conventional baseline cannot express a dynamic dependency, say so and measure coverage separately. A win caused solely by comparing against an incomplete key, a shell/`sha256sum` implementation, or a baseline denied required dependencies is not evidence for TraceJIT's mechanism (the TJ-ALG-002 closure records this attribution failure).

## 9. Operational conclusion: no-host question vs parked host-dependent work

**ARGUMENT.** Two conclusions can both hold:

1. **A defensible no-host analytical question exists.** Under a stated Linux observation contract, formalize the minimum validation information and cost for sound whole-command reuse, and prove which channels are indistinguishable or unguardable at acceptable cost (vDSO time, hardware entropy, shared mappings, inherited descriptors, concurrent mutation, remote state). That question needs literature, proof and record synthesis — no new host, no measurement campaign, no benchmark, and no change to frozen records. It could yield a negative boundary and a precise correctness criterion, which is scientific value even without a speedup. It must not be called an experiment or used to reopen TJ-E001.
2. **TraceJIT's empirical and economic differentiation is correctly parked until a qualifying host exists.** Any claim that transparent discovery beats a strong conventional cache or Firebuild under equivalent information needs a qualified host, a frozen protocol, a strong baseline and measurement. TJ-E001 is frozen `BLOCKED_ON_HOST_QUALIFICATION`; TJ-ALG-001/002 are killed; no measurement campaign is authorised here. Until a qualifying host is available, no performance, adoption or comparative economic claim should be advanced.

**Bottom line.** If the lab wants a defensible research output now, it is the analytical soundness-boundary/lower-bound question, not another experiment. If it wants evidence of practical differentiation, TraceJIT is correctly parked and waiting for host qualification. The strongest candidate claim remains the fail-closed observation contract and its validation-cost characterization, not “TraceJIT caches transparently” (Firebuild also does that) and not “TraceJIT is faster” (no valid comparison is recorded here).

## 10. Decisions needed from a consultant

1. **Whether to keep one analytical research item active.** Approve the no-host question (sound validation lower bound and observation boundary) as the only active item, or direct a full park until a qualifying host exists. Do not allow this decision to reopen TJ-E001 or imply a campaign.
2. **Whether the strongest claim is acceptable as stated.** Confirm that the differentiation claim is the fail-closed soundness contract and its cost characterization, not automatic transparency alone and not a speed/coverage advantage without a strong baseline.
3. **The mandatory baseline policy.** Confirm that any future empirical proposal must include the applicable strong baseline — including Firebuild for transparent command reuse and warm page-cache/overlayfs native execution where relevant — and must use equivalent information and preprocessing resources; no incomplete-key or default-configuration comparator.
4. **How to handle maintenance items separately.** Decide whether PR #86 (candidate fix for the TJ-T2-002 backup-link race) and other maintenance fixes proceed independently while research stays parked; this analysis takes no action on them.

## 11. References and verification notes

### Repository records

- `research/tj-econ-001/REPORT.md`, `CORRECTION.md`, `BLOCKER-AUDIT.md`, `PROTOCOL.md` — closed TJ-ECON-001 record and correction; corrected values used in §2.
- `research/tj-e001/FREEZE.md`, `STATE.md` (branch `research/tj-e001-eligibility-weighted-economics`, head `6eaccdd`) — frozen `BLOCKED_ON_HOST_QUALIFICATION` status.
- `research/tj-alg-001/SCREEN.md`, `DIAGNOSTIC.md` (branch `research/tj-alg-001`) — killed general mechanism screen; bounded conventional child-stage diagnostic, not TraceJIT-specific acceleration.
- `research/tj-alg-002/CLOSURE.md` (branch `research/tj-alg-002`, head `e85155c`) — `KILLED_AT_DESIGN_GATE_MECHANISM_NOT_SEPARABLE`; no further pursuit.
- `research/tj-t2/report-002-backup-link-abort.md` (branch `research/tj-t2-002-cleanup-abort`) and `research/tj-t2/tj-t2-002/README.md` — 3-in-500 link-versus-rename race and candidate repair.
- `research/p0-observation-audit/INTEGRATION-VERIFY.md`, `INTEGRATION-ASSESSMENT.md` — TJ-P0-INTEGRATION-VERIFY-001 records; closed `VERIFIED_WITH_LIMITS` per the December 15 directive, with approval-artifact limits noted.
- `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md`, `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`, `docs/P0_F1_PHASE_D_EVIDENCE.md` — umask/output-mode observation defect and permission repair record.
- `docs/TOCTOU_CORRECTNESS_BOUNDARY.md` — single validation pass and measured residual race.
- `docs/VALIDATED_REPLAY_PERFORMANCE.md` — verified-replay floor and rejected weaker-replay optimisations.
- `docs/INHERITED_DESCRIPTOR_SEMANTICS.md` — inherited descriptor-flag refusal.
- `docs/COMPETITIVE_EVIDENCE_AUDIT.md`, `docs/FIREBUILD_CROSS_VERSION_RESULTS.md` — Firebuild validation and cross-version limits.
- `docs/FINAL_CORRECTNESS_CONTRACT.md`, `PROJECT_STATE.md`, `docs/PHASE13_REPORT.md` — contract, safety invariants and prior phase records.
- `benchmarks/declared_input/` — declared-input baseline; stale hit on undeclared `GZIP` recorded in `PROJECT_STATE.md` Phase 11.
- `research/tj-cache-001/REPORT.md` — budgeted materialisation model record (`REVISE`), not a runtime result.

### External sources actually looked up

1. H. G. Rice, “Classes of Recursively Enumerable Sets and Their Decision Problems,” *Transactions of the American Mathematical Society* 74(2):358–366, 1953. DOI: `10.1090/S0002-9947-1953-0053041-6`. https://doi.org/10.1090/S0002-9947-1953-0053041-6
2. R. L. Mattson, J. Gecsei, D. R. Slutz, I. L. Traiger, “Evaluation techniques for storage hierarchies,” *IBM Systems Journal* 9(2):78–117, 1970. DOI: `10.1147/sj.92.0078`. https://doi.org/10.1147/sj.92.0078
3. M. Chrobak, G. J. Woeginger, K. Makino, H. Xu, “Caching Is Hard—Even in the Fault Model,” *Algorithmica* 63(4):781–794, 2012. DOI: `10.1007/s00453-011-9502-9`. https://doi.org/10.1007/s00453-011-9502-9
4. A. Mokhov, N. Mitchell, S. Peyton Jones, “Build systems à la carte,” *Proceedings of the ACM on Programming Languages* 2(ICFP), Article 79, 2018. DOI: `10.1145/3236774`. https://doi.org/10.1145/3236774
5. ccache project, “ccache(1) — manual,” latest version, accessed 2026-12-15. https://ccache.dev/manual/latest.html
6. Mozilla sccache project, “How caching works,” `docs/Caching.md`, and “Architecture,” `docs/Architecture.md`, accessed 2026-12-15. https://github.com/mozilla/sccache/blob/main/docs/Caching.md
7. Bazel project, “Remote Caching,” accessed 2026-12-15. https://bazel.build/remote/caching
8. Python Software Foundation, `functools.cache` documentation, accessed 2026-12-15. https://docs.python.org/3/library/functools.html#functools.cache
9. Docker documentation, “Build cache invalidation,” “Optimize cache usage in builds,” and “OverlayFS storage driver,” accessed 2026-12-15. https://docs.docker.com/build/cache/invalidation/ ; https://docs.docker.com/engine/storage/drivers/overlayfs-driver
10. Firebuild project, README and automatic build cache documentation, accessed 2026-12-15. https://github.com/firebuild/firebuild
11. Linux kernel documentation, “Seccomp BPF,” “Landlock: unprivileged access control,” “fs-verity,” and “Overlay Filesystem,” accessed 2026-12-15. https://www.kernel.org/doc/html/latest/userspace-api/seccomp_filter.html ; https://docs.kernel.org/userspace-api/landlock.html ; https://www.kernel.org/doc/html/latest/filesystems/fsverity.html ; https://www.kernel.org/doc/html/latest/filesystems/overlayfs.html
12. Linux manual pages, `inotify(7)` and `fanotify(7)`, accessed 2026-12-15. https://man7.org/linux/man-pages/man7/inotify.7.html ; https://man7.org/linux/man-pages/man7/fanotify.7.html
13. Linux kernel documentation, “Page Cache,” accessed 2026-12-15. https://docs.kernel.org/mm/page_cache.html

**Novelty note.** No novelty claim is made for the observation-contract framing, the lower-bound argument or the baseline taxonomy. The closest transparent automatic cache found in this review is Firebuild; the closest conventional compiler/build-cache baselines are ccache, sccache and Bazel. Whether the exact combination of a fail-closed syscall-observation boundary, audited refusal channels and a validation-cost characterization is new requires a separate literature review and is **unverified** here.

## Addendum (2026-12-17) — matched-information cost model

`research/tj-diff-001/COST_MODEL.md` adds the work-order deliverable: a per-baseline matrix (Firebuild; ccache; sccache; Bazel-style action caching; conventional memoization; container-layer caching; warm page cache; simple reference reuse implementation), an analytic cost model with observation, validation, execution, restoration, reuse probability, invalidation probability and metadata maintenance terms, explicit break-even conditions, a narrow-family screen, and synthetic arithmetic checks in `check_cost_model.py` / `evidence/cost_model_checks.json`. Its screening result is negative for computational advantage under matched information and resources: only a bounded declaration-acquisition window and a fail-closed correctness contract survive. No measurement or performance claim is added.
