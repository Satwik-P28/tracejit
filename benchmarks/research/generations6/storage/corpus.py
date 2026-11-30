#!/usr/bin/env python3
"""Build a real chronological corpus from this repository and run the storage arms.

Corpus: the state of `docs/` at N commits spaced through the repository's own history. Every
revision is a genuine tree snapshot from a commit that changed the docs, so consecutive
revisions share most files and differ in a few — the shape delta compression is for.
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = "/tmp/p6/corpus"
BENCH = os.path.abspath("target/release/packbench")
WORK = "/tmp/p6/storage"
REVISIONS = int(sys.argv[1]) if len(sys.argv) > 1 else 40


def git(*args):
    return subprocess.run(["git"] + list(args), capture_output=True, check=True).stdout


def main():
    commits = git("rev-list", "--reverse", "HEAD", "--", "docs").decode().split()
    if not commits:
        raise SystemExit("no history")
    step = max(1, len(commits) // REVISIONS)
    chosen = commits[::step][:REVISIONS]
    shutil.rmtree(ROOT, ignore_errors=True)
    os.makedirs(ROOT)
    total = 0
    for index, commit in enumerate(chosen):
        revision = os.path.join(ROOT, f"rev{index:04d}")
        os.makedirs(revision)
        files = git("ls-tree", "-r", "--name-only", commit, "--", "docs").decode().split()
        for path in files:
            blob = subprocess.run(
                ["git", "show", f"{commit}:{path}"], capture_output=True
            ).stdout
            target = os.path.join(revision, path.replace("/", "__"))
            with open(target, "wb") as handle:
                handle.write(blob)
            total += len(blob)
    print(f"corpus: {len(chosen)} revisions, {total} logical bytes, from {commits[0][:8]}..{commits[-1][:8]}")

    arms = ["snapshot", "zstd-snapshot", "cas", "zstd-cas", "packed", "packed-delta"]
    results = []
    for arm in arms:
        work = os.path.join(WORK, arm)
        proc = subprocess.run([BENCH, arm, ROOT, work], capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"{arm}: FAILED {proc.stderr[-400:]}")
            continue
        row = json.loads(proc.stdout)
        row["arm"] = arm
        results.append(row)
        print(
            f"{arm:14s} logical={row['logical_bytes']/1e6:7.2f}MB "
            f"physical={row['physical_bytes']/1e6:7.2f}MB "
            f"ratio={row['ratio']:.3f} objects={row['objects']} deltas={row['deltas']} "
            f"insert={row['insert_ns']/1e9:6.2f}s reconstruct={row['reconstruct_ns']/1e9:6.2f}s"
        )
    os.makedirs("benchmarks/results/generations6", exist_ok=True)
    with open("benchmarks/results/generations6/storage-arms.json", "w") as handle:
        json.dump(
            {
                "corpus": {
                    "root": "docs/ at sampled commits of this repository",
                    "revisions": len(chosen),
                    "logical_bytes": total,
                    "first_commit": commits[0],
                    "last_commit": commits[-1],
                },
                "arms": results,
            },
            handle,
            indent=2,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
