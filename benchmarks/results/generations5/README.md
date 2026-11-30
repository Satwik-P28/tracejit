# generations5: Phase 5 semantic-recovery evidence

Produced by the product binary on the host described in `environment.json`. Nothing in this
directory was hand-edited; the JSON files are the output of the scripts named below.

| file | what it holds |
| --- | --- |
| `environment.json` | repository commits, binary sha256, toolchain versions, host manifest, unavailable tools with the reason, and the exact commands used |
| `semantic-ab.json` | baseline (`a57e7c2`) versus Phase 5 arm for four workloads, plus the adversarial mutation sequence for the denied-create contract |

## Arms

* `baseline_a57e7c2` — `git worktree add /tmp/base5 a57e7c2 && (cd /tmp/base5 && cargo build --release -p tracejit-cli)`,
  sha256 `5af3330cc48f78c3651564ff540a2128639d3ffc0c5f4e2911b4fb6fe67f4064`.
* `phase5` — this working tree, `cargo build --release --workspace`, sha256
  `1d966952a6939a7f16cce08c86dbf3360d08921ea6c447bcd820a7b1ac442ab7`.

## Method

For each workload and each arm: a fresh `TRACEJIT_CACHE_DIR`, then the identical argv twice. The
first execution's report supplies the classification and its reasons; the second run is the reuse
attempt and supplies the warm decision. `--contract allocator-entropy-v1` is used only where the
workload allocates, because glibc's 8-byte `tcache_key` `getrandom` probe is a real observation that
this contract controls and nothing else does.

No timing is recorded in this directory. It would be a two-run difference on a shared 2-vCPU
container, which is not a measurement.

## Adversarial sequence

One cache, one command (`./deny`, which attempts `open("/tmp/tjp/ro/cache.bin", O_WRONLY|O_CREAT)`),
mutations between runs. Each step is a single invocation, read the way a user reads it: the child's
stdout on stdout, the cache decision (`HIT`/`DEOPT`/`MISS`) on stderr.

| step | cache | child stdout |
| --- | --- | --- |
| cold, parent mode 0555 | `MISS` | `denied 13 Permission denied` |
| immediate repeat | `HIT` | `denied 13 Permission denied` |
| parent becomes 0755 | `DEOPT` | `created` |
| parent 0555 again, target removed | `HIT` | `denied 13 Permission denied` |
| immediate repeat | `HIT` | `denied 13 Permission denied` |

`DEOPT` on the writable step is the point: the previous record is withdrawn, the command runs, and
the new observation (`created`) is what the user sees.

## Not measured here

Storage, packed generations, verification latency, crash injection and external competitors are not
in this directory. They were not attempted in this round; `docs/research/PHASE5_REPORT.md` §9 lists
them as untested rather than implying a result.
