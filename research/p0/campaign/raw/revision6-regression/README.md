# Round-6 regression records (review of `962d51a`)

These are the machine-readable records of the targeted regression suites that the review of
`962d51a` asked to be committed. They are **not** a campaign: the 111-record acceptance campaign, its
corpora and its differential were not re-run, and the counts in
`docs/P0_F1_PHASE_D_EVIDENCE.md` §11 stay those of `143a45a` / binary `d7a137cb`.

- Tree: this branch after the round-6 repairs (see `docs/P0_F1_PHASE_D_EVIDENCE.md` §13).
- Binary: release build of this tree, sha256
  `f87a4cb1e371a4f98796b827c5a7a166ea55371961cb9e428fd5244cc7ff3434`.
- Host: Linux x86_64, ext4, unprivileged. `TMPDIR` pointed at the ext4 workspace volume, because
  `/tmp` is overlayfs on the build host and the filesystem-type allowlist refuses an output there.

Recompute from the repository root with the same binary:

```bash
export TMPDIR="$PWD/target/testtmp"   # any ext4 directory
out=research/p0/campaign/raw/revision6-regression
python3 research/p0/campaign/minimal_repro.py  --expect sound --trials 2 --out "$out/minimal.json"
python3 research/p0/campaign/umask_return_repro.py --expect sound --trials 2 --out "$out/umask.json"
python3 research/p0/campaign/revision2_repro.py --expect sound --out "$out/revision2.json"
python3 research/p0/campaign/revision3_repro.py --expect sound --out "$out/revision3.json"
python3 research/p0/campaign/revision4_repro.py --expect sound --out "$out/revision4.json"
python3 research/p0/campaign/revision5_repro.py --expect sound --out "$out/revision5.json"
```

Measured results, 0 failures in every file:

| File | Trials | Result |
| --- | --- | --- |
| `minimal.json` | 14 | 14 sound |
| `umask.json` | 6 | 6 sound |
| `revision2.json` | 20 | 20 sound |
| `revision3.json` | 4 | 4 sound |
| `revision4.json` | 4 | 4 sound |
| `revision5.json` | 2 | 2 sound |

Skipped cases and their reasons are recorded inside `revision3.json`, `revision4.json` and
`revision5.json`; they are unchanged in kind from the earlier revisions (they need capabilities this
host does not have, or a structurally impossible record).
