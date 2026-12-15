# TJ-HOST-001: zero-cost host options for TJ-E001

Status: read-only investigation record. No workload, benchmark, competitor, or pilot was run.
No frozen file, threshold, population, contract, or decision state was changed. Spend was zero.

Question: which zero-cost host could satisfy the TJ-E001 host qualification at the frozen
protocol, and what would it take to pin one?

**One-line answer: no confirmed zero-cost host qualifies.** The current cloud workspace,
Google AI Pro Colab, Kaggle Notebooks, and the documented shared GSU institutional HPC services
all fail at least the stable-host pin, platform-control, filesystem-metadata, or paid-compute
requirements. The only qualifying class is one specific owner-controlled Linux x86_64 machine
(or long-lived dedicated VM) that meets every condition in §5; none is confirmed in the
repository or in this investigation.

## 1. Evidence base

All TJ-E001 line citations below refer to the frozen PR #83 head
`6eaccddc1defdf69c32fa0ff9ae6bbf4ae8e8fe4` on branch
`research/tj-e001-eligibility-weighted-economics`. The harness acceptance head is
`152167e408d82ddbf64af37e80ddf985ef558e6b`, recorded in `research/tj-e001/FREEZE.md:5`.
The repository paths are under `research/tj-e001/` at that commit. Local workspace observations
were taken read-only on 2026-12-15. External limitations were checked on 2026-12-15 from the
official pages listed in §7. No experiment command was run.

The frozen state is `BLOCKED_ON_HOST_QUALIFICATION`; host and reviewer key are `UNPINNED`;
clearance is 0 of 200 workloads; no pilot or measurement exists (`FREEZE.md:6-10`,
`STATE.md:3`, `corpus/approved-environment.json:5-6`). The 1.10× threshold and every other
registered threshold stay unchanged (`FREEZE.md:11-12`; `protocol.json:211-223`).

## 2. What TJ-E001 requires of a host

### 2.1 Binding state, cost, and qualification package

| Requirement | Exact requirement or quote | Source |
| --- | --- | --- |
| No execution before clearance | “Status: `BLOCKED_ON_HOST_QUALIFICATION`.” “Host and reviewer key are UNPINNED. There is no pinnable host. A cloud-container class is not a pin.” | `FREEZE.md:6-7` |
| Local, unpaid, unprivileged | “Resources \| local host only. No paid compute, no privileged infrastructure, no new dependency, no scheduled-workflow change” | `PROTOCOL.md:33` |
| Prohibitions | “no paid resources”, “no privileged infrastructure”, “no scheduled-workflow change”, “no self-approval” | `PROTOCOL.md:557-558`; `protocol.json:978-982` |
| One host, one build | “One host, one kernel, one compiler build, one operator. Two audited contracts only; other builds refuse.” | `PROTOCOL.md:571-572` |
| Host qualification is more than a hostname | “Host qualification needs more than a machine identity: it needs a tested binary built from pinned base `ed18578`, two complete `contract_builds` entries naming audited allocator and compiler runtime files, Landlock support installed, and the pinned zlib artifact and materialised inputs verified on that host.” | `PINNED-HOST-PREPARATION.md:13-18` |
| Cloud substitute refused | “A cloud-container class is not the registered host pin: substituting it would change the experimental design and introduce uncontrolled variation between instances.” | `PROTOCOL.md:978-983`; `README.md:72-73` |
| Pin artifact status | Artifact is `corpus/approved-environment.json`, status must be `APPROVED`. | `PROTOCOL.md:904`; `approved-environment.json:5-6` |

The required pre-run sequence already says: host qualified and pinned with binary, both complete
`contract_builds`, Landlock, and `APPROVED` pin; reviewer pins the Ed25519 key; independent
implementation review; optional A-17 adoption only for `N = 10`; input materialisation and
preflight on the qualified host; optional Firebuild check; independent clearance grant
(`READINESS.md:133-153`; `STATE.md:639-654`).

### 2.2 Required pin fields and identity checks

`PROTOCOL.md:904-917` requires:

> “Required host fields (`harness/environment.py::REQUIRED_FIELDS`, mirrored in
> `harness/experiment.py::REQUIRED_APPROVED_KEYS`): `kernel`, `machine`, `cpu_model`, `cpu_count`,
> `filesystem` of the binary's containing mount, `tmpdir_filesystem`, `python_version`, `compiler`,
> `tool_versions` for `gcc`, `ar`, `ld`, `make`, `python3`, `tar`, `gzip`, `xz`, `jq` and `node`, the
> effective `path`, and `binary_sha256` for the tested binary built from pinned base `ed18578`.”

> “Required identity fields (`REQUIRED_IDENTITY_KEYS`): `execution_runtime_identity`,
> `runtime_identity_sha256`, `runtime_identity_algorithm` (`blake3`) and `host_fingerprint`.”

> “Required builds: `contract_builds` with one complete entry for `allocator-entropy-v1` and one for
> `compiler-runtime-v1`, each naming `build_id`, `executable_path`, `executable_sha256`,
> `runtime_path` and `runtime_sha256`, with no `UNPINNED` value.”

`harness/environment.py:36-60, 134-150, 216-235` implements collection: `platform.release()`,
`platform.machine()`, CPU model/count, filesystem of the binary's mount and of `TMPDIR`, Python and
tool versions, binary SHA-256, effective `PATH`. `verify_environment` compares every required and
identity field and refuses on the first difference (`PROTOCOL.md:921-923`;
`harness/experiment.py:207-216`). `require_identity_evidence` recomputes the BLAKE3 runtime-identity
digest and host fingerprint (`PROTOCOL.md:924-925`; `harness/experiment.py:163-183`), and
`_require_contract_pins` re-hashes every named executable and runtime file and refuses a missing
file, digest mismatch, or a `build_id` equal to the tested binary (`PROTOCOL.md:926-927`;
`harness/experiment.py:432-463`).

The runtime identity is not only the host-name string. It includes, in production order:
`os`, `architecture`, `kernel_release`, `kernel_version`, `hostname`, `domain_name`, `uid`, `euid`,
`gid`, `egid`, stack/nofile/as/rss soft and hard limits, and `stdin`
(`IDENTITY-SOURCES.md:44-56`; `harness/production_identity.py:56-75`). A changed hostname, kernel,
uid, rlimit, path, tool version, filesystem, or clock/mount state can therefore break the pin even
when the workstation has the same hardware.

### 2.3 Kernel, seccomp, and Landlock

TJ-E001 itself requires Landlock support in the host qualification but does not name a minimum
kernel version or a numeric Landlock ABI in §16:

- “Landlock support installed” (`PINNED-HOST-PREPARATION.md:13-16`).
- “a host with Landlock support” (`approved-environment.json:6`; `protocol.json:990`).
- “confirm Landlock support, and write the approved pin with status `APPROVED`”
  (`PINNED-HOST-PREPARATION.md:99-102`).
- The pin collector does not itself probe Landlock or seccomp: `environment.py::collect` records
  only the host fields above (`harness/environment.py:216-235`). The reviewer must establish
  Landlock support separately before writing `APPROVED`.

The production safety contract that defines eligible classes supplies the concrete capability
floor:

> “PROVEN requires Linux x86_64, successful seccomp-BPF installation, and Landlock ABI 3 or newer
> so file truncation is enforceable.” (`SAFETY.md:98-101`)

The pinned sandbox code agrees: `SandboxCapabilities::can_prove` returns true only when seccomp is
present and `landlock_abi >= 3` (`crates/tracejit-sandbox/src/lib.rs:27-28, 96-133`). `PROVEN` is a
valid eligible class alongside `GUARDED` (`PROTOCOL.md:144`), so the host must at least support the
production enforcement path required for `PROVEN`; a kernel without seccomp plus Landlock ABI 3+
cannot provide that class. Landlock availability also depends on kernel configuration and ABI
(`SAFETY.md:108-110`). No TJ-E001 record lists a minimum numeric kernel release; the requirement
is the capability set, plus a fixed kernel that matches the approved pin.

### 2.4 Filesystem type, guarantees, and exact metadata

No specific filesystem type is required. The protocol freezes the actual type and mount options:

- “`filesystem` of the binary's containing mount, `tmpdir_filesystem`”
  (`PROTOCOL.md:907-908`).
- “CPU model and count, kernel, filesystem and mount options, runtime and tool versions,
  `TMPDIR` filesystem; recorded in `environment.json`” (`PROTOCOL.md:385`).
- `harness/environment.py:85-102` reads `/proc/mounts` and records `fstype (mount options)` for the
  longest matching mount containing the binary and `TMPDIR`; `collect` uses the binary's resolved
  parent and `TMPDIR`/`tempfile.gettempdir()` (`harness/environment.py:216-227`).

The guarantees are strict because input preflight compares every entry:

> “Preflight is strictly read-only and **fails on any discrepancy**: a changed byte, size, mode,
> owner, timestamp, symlink target, an unexpected file within a configuration or an unexpected
> configuration root.” (`PROTOCOL.md:321-326`)

`corpus/prepare.py:21-24` says “Registered metadata is kind, bytes, SHA-256, mode, owner uid, owner
gid, modification time and symlink target. Generated entries use one fixed timestamp. Ownership is
the pinned execution-host user; it is verified, never changed.” Preflight checks kind, bytes,
SHA-256, symlink target, mode, owner `uid:gid`, and `mtime_ns` (`corpus/prepare.py:552-609`), and the
committed manifests record nanosecond timestamps (`1_704_067_200_000_000_000`) and fixed ownership
`uid = 263745097`, `gid = 1001` (`corpus/input-manifest.json:25-26`;
`corpus/derived-manifest.json:231-232`; `corpus/pinned-artifacts.json:25-26`).

The runner restores the pristine pre-state before every invocation and requires exact equality of
the restored tree, including modification times (`harness/runner.py:116-130, 164-171, 562-589`).
The filesystem must therefore support symlinks, executable/mode bits, nanosecond `mtime`, and
preservation of the registered `uid`/`gid`; it must not rewrite metadata on copy or mount. The
pinned host execution user must be able to materialise the tree with the registered ownership
without the experiment using privilege. The protocol does not name ext4, XFS, tmpfs, or another
type; if a candidate uses a different type, the actual type and mount options become part of the
pin and must be stable.

### 2.5 CPU, memory, timing, and noise

There is no CPU class or minimum core count in the frozen protocol. The pin requires only a
positive integer `cpu_count` and records `cpu_model` (`harness/environment.py:139-140, 224-225`;
`PROTOCOL.md:385, 390`). No minimum RAM or disk size is stated either; the fixed input manifest is
3,048 entries and 39,415,338 regular-file bytes (`PROTOCOL.md:344-348`), plus derived fixtures,
per-trial work trees, cache, and evidence. Pressure or variance still fails the timing rules.

The timing and noise requirements are explicit:

- “Clock \| `CLOCK_MONOTONIC` per invocation; boundaries are arm invocation to process reap;
  resolution 1 ns, reported in µs.” (`PROTOCOL.md:386`; `harness/timing.py:1-4, 21-34`).
- “Host gate \| a fixed 1 MiB non-economic probe is measured before the schedule and after every
  trial; a drift above 10 % stops the run and retains the evidence.” (`PROTOCOL.md:393`).
- The implementation fixes `HOST_DRIFT_LIMIT = 0.10` and `PROBE_BYTES = 1 << 20`; its probe is
  `sha256sum` over a fixed 1 MiB file, with baseline at `start()` and `check()` after every trial
  (`harness/experiment.py:52-53, 219-277`; `harness/runner.py:690-710`).
- “Timeouts \| 300 s per invocation and 3600 s per workload-trial; a timeout is a retained outcome,
  not a retry.” (`PROTOCOL.md:395`).
- Ten independent paired trials per workload and repetition count, fixed seed `20261209`,
  paired bootstrap of the median with 10,000 resamples (`PROTOCOL.md:387-397`).

No protocol clause requires a specific CPU governor, turbo setting, core pinning, isolated CPU, or
particular hardware vendor. It does require a single stable host whose recorded environment and
probe drift stay fixed across the run. A shared or migrating VM that changes CPU model/count,
kernel, hostname, uid, filesystem, or latency can fail either the field-by-field pin or the 10 %
stability gate.

### 2.6 Build conditions and contract builds

- “Binary \| production revision, build flags and SHA-256 recorded at run start; the tested binary
  is built from the pinned base, not from this branch.” (`PROTOCOL.md:384`).
- Tested binary SHA-256 is a required pin field (`PROTOCOL.md:910`; `status: APPROVED` on
  `approved-environment.json`).
- Both complete `contract_builds` entries are required, with actual executable and runtime paths
  and SHA-256 values, no `UNPINNED` values (`PROTOCOL.md:915-917`).
- “A nonempty `build_id` string alone is not a build binding. A controlled contract without a
  complete, matching `contract_builds` entry is refused before any trial.”
  (`PINNED-HOST-PREPARATION.md:56-59`).
- `_require_contract_pins` re-hashes the named files and refuses missing files, digest mismatch, or
  a `build_id` equal to the tested binary (`harness/experiment.py:432-463`;
  `PROTOCOL.md:926-927`).

The derived-fixture toolchain is also pinned. The committed `derived-manifest.json` records
`gcc 13.3.0`, `GNU ar ... 2.42`, `GNU ld ... 2.42`, and Python `3.12.3`
(`corpus/derived-manifest.json:5-17`), and preflight checks that the rebuild's toolchain equals both
the manifest and the current host (`corpus/prepare.py:650-654`). The host pin records the full tool
list `gcc`, `ar`, `ld`, `make`, `python3`, `tar`, `gzip`, `xz`, `jq`, `node` and effective `PATH`
(`harness/environment.py:228-233`). No audited runtime build exists on the present host
(`PROTOCOL.md:960-966`; `READINESS.md:135-137`).

### 2.7 Input materialisation

The frozen sequence on the qualified host is:

1. Place `zlib-1.3.1.tar.gz` with SHA-256
   `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` in a clean artifact
   directory outside the study tree (`PINNED-HOST-PREPARATION.md:86-88`;
   `corpus/prepare.py:50-51, 308-316`).
2. Run `corpus/prepare.py author` into a clean isolated root outside the study tree; the candidate
   manifest is for comparison only and must not be committed after the freeze
   (`PINNED-HOST-PREPARATION.md:89-91`; `PROTOCOL.md:317-326`).
3. Run `corpus/prepare.py build-derived` with `--out` outside the study tree; reproduce
   `corpus/derived-manifest.json` and retain `build-log.json`
   (`PINNED-HOST-PREPARATION.md:92-95`; `PROTOCOL.md:337-342`).
4. Run `corpus/prepare.py preflight --root <root> --derived-build <derived>`; it is read-only and
   any discrepancy stops the run; never regenerate an expected hash
   (`PINNED-HOST-PREPARATION.md:96-98`; `PROTOCOL.md:318-326`).
5. Run `corpus/validate.py preflight` for the 200 static command mappings; this proves mappings
   only, not command execution (`PROTOCOL.md:328-335`; `STATE.md:612-613`).
6. Preflight runs again inside the frozen entry point and refuses on any problem
   (`harness/experiment.py:535-541`).

The current preparation record is not host qualification: 74 of 76 configurations match content
digests, the only metadata difference is owner `uid 58736151` vs committed `263745097` (gid 1001
matches), the pinned zlib archive and its 290 entries are absent, and preflight exited non-zero
with 2,767 discrepancies (`INPUT-PREPARATION.md:58-67`; `PINNED-HOST-PREPARATION.md:69-82`).
The frozen protocol records that the pinned zlib artifact is absent and inputs are not
host-materialised or host-verified (`PROTOCOL.md:960-966`).

### 2.8 Reviewer key, grant, and other gates that a host cannot replace

- Reviewer key artifact: `corpus/reviewer-key.json`, status `APPROVED`, algorithm `ed25519`,
  nonempty `key_id`, and a 64-lowercase-hex 32-byte public key (`PROTOCOL.md:937-944`;
  `corpus/reviewer-key.json:4-10`).
- The independent reviewer generates the key pair offline; the secret key never enters the
  repository, this host, or the execution environment. The operator must not generate, hold, copy,
  request, or write a key pair (`REVIEWER-KEY-REGISTRATION.md:11-15, 33-35`;
  `PROTOCOL.md:940-942`). It is currently `UNPINNED` with `public_key: null`
  (`corpus/reviewer-key.json:4-10`; `REVIEWER-KEY-REGISTRATION.md:65-70`).
- The clearance grant is signed over the canonical payload, checked against the pinned key, and
  re-checks study, record revision `1.3.27`, scope, workload/repetition order, schedule digest,
  trial count, and every frozen artifact digest (`PROTOCOL.md:945-951`;
  `harness/grant.py:17-29, 88-113`).
- A grant binds the environment fingerprint, binary digest, reviewed commit/tree, clean worktree,
  schedule, and exactly 10 trials (`PROTOCOL.md:391`; `harness/grant.py:17-29`).
- Guard instrumentation is separately unapproved: “an economic controlled record requires an
  approved research-only instrumentation procedure, and `protocol.json` registers none”
  (`PROTOCOL.md:406-413`). The review confirms “INSTRUMENTATION-AMENDMENT.md remains REGISTERED FOR
  REVIEW. NOT APPLIED. PROVIDER NOT APPROVED” and no controlled economic record can yet be produced
  (`GUARD-INSTRUMENTATION-REVIEW.md:65-71`; `STATE.md:631-635`).
- Amendment A-17 (`(5, 10)` pilot repetitions) is prepared, not adopted (`FREEZE.md:8`;
  `PROTOCOL.md:872-876`). The pilot remains `N = 5` only.
- Firebuild is a conditional secondary comparison, not a prerequisite; if unavailable, the report
  records `COMPETITOR UNAVAILABLE` and claims no superiority (`PROTOCOL.md:472-483`;
  `READINESS.md:148-150`).

### 2.9 What the protocol does not specify

The frozen text does not state a numeric minimum kernel release, a numeric Landlock ABI in
TJ-E001 §16, a specific filesystem type, a CPU class or minimum core count, a RAM or disk minimum,
a governor/turbo/affinity policy, or a blanket root ban beyond “no privileged infrastructure”.
The concrete capability floor comes from the production `PROVEN` contract (Linux x86_64, seccomp,
Landlock ABI 3+; `SAFETY.md:98-101`); the concrete ownership floor comes from the committed input
manifests (`uid 263745097`, `gid 1001`); the timing floor comes from the 1 MiB probe and 10 %
drift gate; and every other recorded host field is fixed field-by-field once the approved pin is
written. No threshold, including 1.10×, is changed by this record.

## 3. Compute options available to Satwik

### 3.1 This cloud workspace

Confirmed in this session (read-only commands, 2026-12-15):

- `uname -a`: Linux `7.0.0-38-generic` x86_64; hostname is the per-chat container ID.
- `lscpu`: KVM guest, 2 exposed CPUs, AMD Ryzen 7 3800X model string; `free -h`: 3.8 GiB RAM,
  no swap; no effective or permitted capabilities (`CapEff: 0`, `CapPrm: 0`).
- `id`: `uid=66209299(fb3f0bf73d7bf3556ce4d7df21) gid=1001(freebuff)`.
- Root filesystem `/` is `overlay` (about 10 GiB, 9.3 GiB free); `/workspace` is `/dev/vdc` on
  `ext4` (about 16 GiB, 12.5 GiB free); `/tmp` resolves to the overlay root filesystem.
- `/proc/sys/kernel/seccomp/actions_avail` lists
  `kill_process kill_thread trap errno user_notif trace log allow`. `/sys/kernel/security/lsm` gave
  no visible Landlock entry, and the committed protocol records that the preparation host has no
  Landlock (`PROTOCOL.md:960-966`).

Committed preparation evidence on the same kernel line records a different execution uid
(`58736151`, `gid 1001`) and a failing preflight (`INPUT-PREPARATION-RECORD.json:9-19, 59,
76-87`). The workspace is an ephemeral per-chat KVM container; it cannot preserve a fixed hostname,
uid, kernel, CPU count, mount set, or uptime across sessions. It has no capability to install a
stable host kernel or grant the required owner identity. It is therefore not a pinnable host.

### 3.2 Google AI Pro account and Colab

Documented official behavior (checked 2026-12-15):

- Colab offers CPU runtimes and optional GPU/TPU accelerators. Google AI Pro includes expanded
  Colab access with **200 compute units per month**; accelerator type, availability, session
  lifetime, idle timeout, and overall quota vary over time and are not guaranteed
  (`https://gemini.google/subscriptions/`; `https://research.google.com/colaboratory/faq.html`).
- Google's FAQ says paid plans have the same dynamic resource behavior; paid users whose compute
  unit balance is exhausted revert to free-tier policies. Free notebooks run at most 12 hours
  depending on availability and usage; general notebooks run at most 12 hours; Colab Pro+ is the
  plan that advertises up to 24 hours of continuous execution; idle runtimes time out
  (`https://research.google.com/colaboratory/faq.html`). Exact idle timeout and paid session
  limits are not published by Google.
- Colab runs code in a Google-managed VM private to the account; VMs are deleted when idle and
  have a service-enforced maximum lifetime. Guaranteed resources without Colab-enforced limits are
  offered through paid GCP Marketplace or Colab Enterprise, not through the ordinary Colab
  notebook runtime (`https://research.google.com/colaboratory/faq.html`).
- Using the Google AI Pro benefit is paid compute, even if the subscription is already purchased;
  the frozen protocol prohibits paid resources/paid compute (`PROTOCOL.md:33`;
  `protocol.json:978`). The free Colab tier still has dynamic queues, lifetime limits, and no
  stable host identity.

Satwik's current Google AI Pro entitlement is not verified in the repository or by this
investigation; only the published plan behavior is documented. A Colab CPU-only runtime would
avoid GPU consumption but not the VM replacement, dynamic resource, paid-plan, or pin problems.

### 3.3 Kaggle Notebooks

Documented official behavior (checked 2026-12-15; user-supplied points are marked):

- Kaggle Notebooks run in a remote **Docker container** backed by remote hardware; notebook
  versions record the Docker image, and Kaggle updates images about every two weeks
  (`https://www.kaggle.com/docs/notebooks`).
- CPU session: 4 CPU cores, 30 GiB RAM; CPU platforms “may be variable during regular notebook
  runs” (Intel Skylake, Broadwell, AMD) and only some competition submissions are guaranteed Intel
  Skylake (`https://www.kaggle.com/docs/notebooks`).
- T4 ×2 GPU session: 2 NVIDIA Tesla T4 GPUs, 4 CPU cores, 29 GiB RAM (confirmed in the 2026
  Kaggle CLI docs and current product behavior; some legacy text on the notebooks page still
  mentions a single P100). TPU v5e-8 is the current TPU option
  (`https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md`;
  `https://www.kaggle.com/product-announcements/607202`).
- Session limits: 12 hours execution for CPU and GPU sessions, 9 hours for TPU sessions; 20 GiB
  auto-saved disk in `/kaggle/working`; interactive notebook editor idle limit is 20 minutes while
  the efficient-GPU page mentions a 60-minute interactive-session idle limit
  (`https://www.kaggle.com/docs/notebooks`; `https://www.kaggle.com/docs/efficient-gpu-usage`).
- Weekly quotas: GPU quota resets weekly and is “30 hours or sometimes higher depending on demand
  and resources”; TPU is up to 20 hours per week and up to 9 hours per session
  (`https://www.kaggle.com/docs/efficient-gpu-usage`; `https://www.kaggle.com/docs/tpu`).
- Private notebooks are supported; the Notebook setting includes private/public visibility
  (`https://www.kaggle.com/docs/notebooks`). Confirmed: **phone verification is required for all
  GPU access**; TPU access additionally requires **identity verification**, per Kaggle staff
  announcements (`https://www.kaggle.com/product-announcements/670573`;
  `https://www.kaggle.com/discussions/product-feedback/751699`).
- Satwik's phone-verified account is confirmed by the task statement, not by a repository file.
  GPU and TPU quotas do not help a CPU-syscall study; either way the container, variable CPU
  platform, and non-persistent session cannot provide a pinned host.

### 3.4 GSU institutional access

Public GSU pages confirm ARCTIC (Advanced Research Computing Technology, Innovation &
Collaboration) operates shared HPC clusters, managed Kubernetes, storage, and an Open OnDemand
portal (`https://arctic.gsu.edu/systems-and-services`). Access is through project/account
membership in ELPIS; GSU-affiliated faculty/staff can get PI status and limited free startup
access, students can get access through a project or educational allocation, and additional
resources require a Research Allocation Committee request
(`https://arctic.gsu.edu/about-arctic/faqs`). Public pages do not publish a kernel release,
Landlock ABI, seccomp configuration, root policy, uid mapping, dedicated-node guarantee, or
toolchain for a specific node. The shared clusters schedule jobs onto managed compute nodes and
offer a condominium model where a researcher invests in nodes; ordinary shared use does not give
a single stable host.

Whether Satwik has a personal GSU ARCTIC account, a PI, an educational allocation, or a specific
lab workstation/server is **unverified**; no committed file records one. A shared institutional
HPC allocation cannot qualify as documented. A separately assigned, owner-controlled GSU lab
machine would have to be verified as one specific host against every condition in §2, and none is
confirmed here.

## 4. Scoring against the frozen requirements

Statuses used: **CANNOT** = fails a requirement as documented; **QUALIFIES WITH CONDITIONS** = could
meet it only after specific host conditions are established and independently approved. No listed
option reaches “qualifies” unconditionally. “Owner-provided dedicated host (not currently
confirmed)” is included only to name the qualifying class.

| Option | Stable single host and field-by-field pin | Kernel x86_64, seccomp, Landlock ABI 3+ for PROVEN | Filesystem metadata and exact input ownership | CPU, timing, session, and noise | Pinned builds and toolchain | No paid / privileged infrastructure | Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **This cloud workspace** | **CANNOT**: ephemeral KVM container; hostname, uid, CPU count, and mounts are session-local; no caps | **CANNOT**: observed x86_64/seccomp, but no visible Landlock and frozen record says host has no Landlock; collector does not probe it | **CANNOT**: current uid `66209299` vs committed `263745097`; `/tmp` overlay; inputs 74/76 and preflight fails | **CANNOT**: shared 2-vCPU host, no control of scheduling or lifetime; stability gate cannot be guaranteed across a full run | **CANNOT**: no audited builds; no stable toolchain/PATH pin; binary not pinned | **CANNOT** as a qualified host: no privileged capability, but the container class itself is excluded; billing is not the deciding issue | **CANNOT QUALIFY** |
| **Google AI Pro / Colab** | **CANNOT**: managed VM replaced by service; host/uid/kernel not a fixed personal machine | **CANNOT**: kernel/ABI not chosen or guaranteed by the user; no reviewer-verifiable dedicated host | **CANNOT**: temporary VM filesystem, no commit to exact owner/uid/mtime or stable mount; new VM loses state | **CANNOT**: dynamic availability, unpublished idle/paid limits, at most 12 h general runtime, compute-unit exhaustion | **CANNOT**: dynamic image and resources, no audited contract builds or stable toolchain | **CANNOT**: Google AI Pro benefit is paid compute; free tier still fails the pin | **CANNOT QUALIFY** |
| **Kaggle Notebooks** | **CANNOT**: Docker container on shared remote hardware; CPU platform varies; image updates about every two weeks | **CANNOT**: no published kernel/Landlock/seccomp guarantee; container boundary is not a dedicated host | **CANNOT**: container storage and user identity are not pinned; `/kaggle/working` is only auto-saved session data; exact metadata not guaranteed | **CANNOT**: 12 h CPU/GPU or 9 h TPU sessions, weekly quotas, 20/60 min idle conflict, shared variable CPU | **CANNOT**: ephemeral container image; no audited builds; derived toolchain cannot be fixed to the committed fingerprint | **Passes zero-cost** (free account, phone-verified GPU), but zero-cost does not cure host failure | **CANNOT QUALIFY** |
| **GSU shared institutional HPC (documented)** | **CANNOT**: shared cluster/Kubernetes, project allocations, jobs may land on different nodes; no dedicated host evidence | **CANNOT**: kernel/Landlock/seccomp/root policy not published or guaranteed; shared node cannot be audited as one host | **CANNOT**: shared storage and personal project uid/gid; no evidence of exact committed metadata or owner `263745097:1001` | **CANNOT**: shared batch queue and contention; no fixed CPU model or host-noise guarantee | **CANNOT**: unknown module/toolchain versions; no audited allocator/compiler builds on a fixed host | Limited free startup possible for GSU affiliates, but shared infrastructure is not a pinned host | **CANNOT QUALIFY** as documented; a personal lab machine is **unverified** |
| **One owner-provided dedicated machine (not currently confirmed)** | **QUALIFIES WITH CONDITIONS**: one fixed physical or long-lived dedicated VM; stable hostname/kernel/uid/rlimits | **QUALIFIES WITH CONDITIONS**: Linux x86_64, seccomp works, Landlock ABI 3+ probe succeeds, kernel fixed | **QUALIFIES WITH CONDITIONS**: metadata-preserving filesystem, exact uid `263745097`/gid `1001`, exact manifests pass preflight | **QUALIFIES WITH CONDITIONS**: fixed CPU model/count, stable load, 1 MiB probe drift stays ≤10 %, timeouts respected | **QUALIFIES WITH CONDITIONS**: binary built from `ed18578`; two audited contract builds; committed toolchain fingerprint matches | **QUALIFIES WITH CONDITIONS** if already owned (no new spend) and experiment runs unprivileged | **QUALIFIES WITH CONDITIONS** — requires owner to provide and verify the machine |

**Reviewer key (all options): external and currently `UNPINNED`.** No compute option can
self-supply the independent reviewer's Ed25519 public key or signature; the operator must not
write one (`REVIEWER-KEY-REGISTRATION.md:9-35`; `PROTOCOL.md:940-944`). This gate remains even if
a host qualifies.

**Additional non-host gates (all options):** independent executable implementation review of
revision `1.3.27`; approval/application of the guard-instrumentation amendment or a provider
(`PROTOCOL.md:406-413`; `GUARD-INSTRUMENTATION-REVIEW.md:65-71`); optional A-17 adoption only if
the pilot is to run at `N = 10`; Firebuild availability check (optional); and an independently
issued clearance grant (`READINESS.md:133-153`; `STATE.md:639-654`). These do not change any
threshold.

## 5. If no free option can qualify: what the owner must provide

**Plainly: no free option identified in §3 can satisfy the existing host qualification.** A
container or shared VM that cannot give a stable, pinned, audited host is a cannot; an ephemeral
notebook, GPU pool, or shared HPC node is not made into a pin by installing the binary inside it.

The owner must provide **one specific, owner-controlled Linux x86_64 machine** (a physical
workstation/laptop or a long-lived dedicated VM under his control, already owned so no new spend),
and then satisfy this short list without changing any protocol threshold:

1. **Fix the host identity:** one machine, no replacement/migration during the study; fixed
   hostname, kernel release/version, CPU model/count, uid/euid/gid/egid, rlimits, `PATH`, and
   toolchain; no kernel, driver, or package upgrade during the run.
2. **Provide the enforcement kernel:** Linux x86_64 with working seccomp-BPF and Landlock ABI 3
   or newer available (for `PROVEN`), a fixed kernel with no upgrade, and a separately recorded
   probe showing both capabilities. A container cannot add capabilities the kernel does not grant.
3. **Use the registered execution identity:** run as the pinned user whose materialised inputs are
   owned by `uid 263745097`, `gid 1001` (or otherwise produce an input tree with exactly that
   ownership without using privilege). The experiment itself stays unprivileged; no root or
   privileged infrastructure is allowed.
4. **Provide stable filesystems:** a metadata-preserving filesystem for the binary mount and
   `TMPDIR` that keeps symlinks, modes, nanosecond mtimes, and exact uid/gid, with enough
   persistent space and RAM for the 39,415,338-byte input set, six derived fixtures, per-trial
   work trees, cache, and retained evidence. Record the actual filesystem types and mount options.
5. **Install the pinned toolchain:** the committed derived-fixture fingerprint (`gcc 13.3.0`,
   GNU `ar`/`ld` 2.42, Python 3.12.3) plus `make`, `python3`, `tar`, `gzip`, `xz`, `jq`, `node`,
   and a fixed `PATH`; otherwise the committed manifest cannot be reproduced by preflight.
6. **Place and verify the pinned artifact:** put `zlib-1.3.1.tar.gz` with SHA-256
   `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` outside the study tree;
   run `author`, `build-derived` with `--out` outside the tree, `preflight`, and static
   `validate.py preflight`; require zero discrepancies and never regenerate a manifest/hash.
7. **Build and bind the binaries:** build the tested TraceJIT binary from pinned base `ed18578`,
   record its SHA-256, and provide complete audited `contract_builds` entries for
   `allocator-entropy-v1` and `compiler-runtime-v1` with existing executable/runtime paths and
   SHA-256 values (neither `build_id` may equal the tested binary hash).
8. **Obtain independent approval and keep the remaining gates:** independent reviewer confirms
   Landlock/seccomp, the collected host pin, binary, and builds, then records
   `corpus/approved-environment.json` with status `APPROVED`; a separate reviewer-owned Ed25519
   key is pinned in `corpus/reviewer-key.json`; then the independent implementation review,
   instrumentation/provider gate, optional Firebuild check, and a signed clearance grant must
   pass before any trial. A-17 remains unadopted; pilot scope stays `N = 5`, `S_net(10) >= 1.10`
   and all other thresholds stay as frozen.

The shortest zero-cost path is therefore not a new service: it is for the owner to identify one
existing machine he controls (or one assigned dedicated institutional workstation, if confirmed)
and run the eight checks above. No such machine is confirmed by the committed record; until one
exists and is independently approved, `BLOCKED_ON_HOST_QUALIFICATION` remains correct.

## 6. What was not changed and what was not run

- No file under `research/tj-e001/` was edited; this record is the only file in the change.
- `FREEZE.md`, the protocol, harness, queue/decision-state records, thresholds, population,
  contracts, A-17 status, and all existing records are untouched.
- No workload, pilot, benchmark, competitor, timing run, input materialisation, or grant was
  executed. No network download of paid data occurred. Spend was zero.
- The one-line conclusion depends only on the committed frozen files cited in §2 and the public
  official service documentation cited in §3 and §7; Satwik's Colab entitlement and GSU access
  are explicitly unverified.

## 7. Sources

### Committed frozen files (read from `6eaccddc`)

- `research/tj-e001/FREEZE.md`
- `research/tj-e001/PROTOCOL.md`
- `research/tj-e001/protocol.json`
- `research/tj-e001/STATE.md`
- `research/tj-e001/READINESS.md`
- `research/tj-e001/PINNED-HOST-PREPARATION.md`
- `research/tj-e001/INPUT-PREPARATION.md`
- `research/tj-e001/INPUT-PREPARATION-RECORD.json`
- `research/tj-e001/REVIEWER-KEY-REGISTRATION.md`
- `research/tj-e001/GUARD-INSTRUMENTATION-REVIEW.md`
- `research/tj-e001/corpus/approved-environment.json`
- `research/tj-e001/corpus/reviewer-key.json`
- `research/tj-e001/corpus/input-manifest.json`
- `research/tj-e001/corpus/derived-manifest.json`
- `research/tj-e001/corpus/pinned-artifacts.json`
- `research/tj-e001/corpus/prepare.py`
- `research/tj-e001/harness/environment.py`
- `research/tj-e001/harness/experiment.py`
- `research/tj-e001/harness/runner.py`
- `research/tj-e001/harness/timing.py`
- `research/tj-e001/harness/production_identity.py`
- `research/tj-e001/harness/adapter.py`
- `research/tj-e001/harness/grant.py`
- `research/tj-e001/IDENTITY-SOURCES.md`
- `SAFETY.md` and `crates/tracejit-sandbox/src/lib.rs` at the same pinned head.

### Local read-only observations (2026-12-15)

`uname -a`, `/etc/os-release`, `nproc`, `lscpu`, `id`, `/proc/sys/kernel/seccomp/actions_avail`,
`df -T`, `/proc/self/status`, `free -h`, and `/sys/kernel/security/` checks in this workspace.
No process workload or benchmark was run.

### External official documentation (retrieved 2026-12-15)

- Google Colab FAQ: `https://research.google.com/colaboratory/faq.html`
- Google AI plans / Colab compute units: `https://gemini.google/subscriptions/`
- Kaggle Notebook documentation: `https://www.kaggle.com/docs/notebooks`
- Kaggle efficient GPU usage and weekly quota: `https://www.kaggle.com/docs/efficient-gpu-usage`
- Kaggle TPU documentation: `https://www.kaggle.com/docs/tpu`
- Kaggle CLI kernel docs (T4 ×2 and TPU v5e-8 identifiers): `https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md`
- Kaggle TPU v5e-8 announcement: `https://www.kaggle.com/product-announcements/607202`
- Kaggle TPU identity-verification announcement: `https://www.kaggle.com/product-announcements/670573`
- Kaggle staff note on phone/identity verification: `https://www.kaggle.com/discussions/product-feedback/751699`
- GSU ARCTIC systems and services: `https://arctic.gsu.edu/systems-and-services`
- GSU ARCTIC FAQs: `https://arctic.gsu.edu/about-arctic/faqs`
