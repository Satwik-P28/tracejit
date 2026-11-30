#!/usr/bin/env python3
"""Phase 8 holdout storage arms over an independent project's history.

Corpus: the state of an external repository's tree at N commits sampled through its history
(`--repo`, default a shallow promisor clone of the Bitcoin BIPs repository). Every revision is a
genuine tree snapshot, so consecutive revisions share most files and differ in a few. Nothing here
was used to choose the Phase 7 representation, so it is a holdout for the adaptive pack.

Class A only: every arm reconstructs identical file contents and revisions. Nothing here stores
TraceJIT execution certificates, metadata, directory structure or symlinks, so the numbers are a
content-history comparison, not a full execution-generation store. That is stated in the report;
it is not silently treated as equivalent.

Arms:
  snapshot          one concatenated blob per revision
  zstd-snapshot     same, zstd -3
  cas               one file per distinct content
  zstd-cas          same, zstd -3
  packed            append-only pack, full objects
  packed-zstd       append-only pack, zstd-compressed full objects
  packed-delta      append-only pack, copy/insert deltas
  packed-delta-zstd append-only pack, zstd-compressed deltas
  packed-adaptive   append-only pack, smallest of all four (P3)
  git               ordinary `git gc`
  git-aggressive    `git gc --aggressive`
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = os.environ.get("P8_CORPUS_ROOT", "/tmp/p8/holdout-corpus")
BENCH = os.path.abspath("target/release/packbench")
WORK = os.environ.get("P8_WORK", "/tmp/p8/holdout-storage")
RESULTS = os.environ.get("P8_RESULTS", "benchmarks/results/generations8")
REPO = os.environ.get("P8_REPO", "/tmp/p8-bips")
PATH_FILTER = os.environ.get("P8_PATH", "")
REVISIONS = int(sys.argv[1]) if len(sys.argv) > 1 else 40


def git(*args, cwd=None):
    return subprocess.run(
        ["git"] + list(args), capture_output=True, check=True, cwd=cwd
    ).stdout


def build_corpus():
    selector = ["rev-list", "--reverse", "HEAD"]
    if PATH_FILTER:
        selector += ["--", PATH_FILTER]
    commits = git(*selector, cwd=REPO).decode().split()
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
        selector = ["ls-tree", "-r", "--name-only", commit]
        if PATH_FILTER:
            selector += ["--", PATH_FILTER]
        files = git(*selector, cwd=REPO).decode().split()
        for path in files:
            blob = subprocess.run(
                ["git", "-C", REPO, "show", f"{commit}:{path}"], capture_output=True
            ).stdout
            target = os.path.join(revision, path.replace("/", "__"))
            with open(target, "wb") as handle:
                handle.write(blob)
            total += len(blob)
    return chosen, total


def git_arm(label, aggressive):
    repo = os.path.join(WORK, label)
    shutil.rmtree(repo, ignore_errors=True)
    os.makedirs(repo)
    git("init", "-q", cwd=repo)
    for index in range(len(os.listdir(ROOT))):
        revision = os.path.join(ROOT, f"rev{index:04d}")
        # Replace the working tree exactly: a path absent from this revision must be deleted,
        # or git would commit a file the other arms never saw and the comparison would flatter
        # TraceJIT.
        for entry in os.listdir(repo):
            if entry == ".git":
                continue
            path = os.path.join(repo, entry)
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        for entry in sorted(os.listdir(revision)):
            shutil.copy2(os.path.join(revision, entry), os.path.join(repo, entry))
        git("add", "-A", cwd=repo)
        git(
            "-c",
            "user.name=Phase7",
            "-c",
            "user.email=phase7@example.invalid",
            "commit",
            "-q",
            "-m",
            f"revision {index}",
            "--allow-empty",
            cwd=repo,
        )
    if aggressive:
        git("gc", "--aggressive", "--prune=now", cwd=repo)
    else:
        git("gc", "--prune=now", cwd=repo)
    size = 0
    for root, _dirs, files in os.walk(os.path.join(repo, ".git")):
        # Do not reuse the parameter name here: an earlier version shadowed it and labelled
        # every git row after the last file walked (it reported "master" twice).
        for file_name in files:
            size += os.path.getsize(os.path.join(root, file_name))
    return {
        "arm": label,
        "physical_bytes": size,
        "note": "git object database plus refs/index; no working tree",
    }


def main():
    chosen, total = build_corpus()
    print(
        f"corpus: {len(chosen)} revisions, {total} logical bytes, "
        f"from {chosen[0][:8]}..{chosen[-1][:8]}"
    )

    arms = [
        "snapshot",
        "zstd-snapshot",
        "cas",
        "zstd-cas",
        "packed",
        "packed-zstd",
        "packed-delta",
        "packed-delta-zstd",
        "packed-adaptive",
    ]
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
            f"{arm:20s} physical={row['physical_bytes']/1e6:7.3f}MB "
            f"ratio={row['ratio']:.4f} deltas={row['deltas']} compressed={row['compressed']} "
            f"insert={row['insert_ns']/1e9:6.2f}s reconstruct={row['reconstruct_ns']/1e9:6.2f}s"
        )
    for name, aggressive in (("git", False), ("git-aggressive", True)):
        results.append(git_arm(name, aggressive))
        print(f"{name:20s} physical={results[-1]['physical_bytes']/1e6:7.3f}MB")

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "storage-arms.json"), "w") as handle:
        json.dump(
            {
                "class": "A content history only (independent holdout)",
                "corpus": {
                    "root": f"{REPO} {' '.join(['--'] + [PATH_FILTER] if PATH_FILTER else [])}",
                    "revisions": len(chosen),
                    "logical_bytes": total,
                    "first_commit": chosen[0],
                    "last_commit": chosen[-1],
                },
                "arms": results,
            },
            handle,
            indent=2,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
