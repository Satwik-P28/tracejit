#!/usr/bin/env python3
"""Fair cold construction: identical chronological revisions into Git and into generations.

Phase 9's construction comparison was not equivalent: Git was asked to repack an already packed
repository while TraceJIT inserted into an empty store. This script removes that mistake. Both arms
start from nothing and receive the same revisions, in the same order, exported from this repository.

Arms
  G0  fresh `git init`, one `git add -A` + `git commit` per revision (loose objects)
  G1  G0 followed by `git gc`                      (measured separately)
  G2  G0 followed by `git gc --aggressive`         (measured separately)
  T   fresh generation store, one `tracejit generation save` per revision, parented on the previous

Both arms charge hashing, compression and index/metadata construction. Git additionally records
author, committer, message and timestamp for every commit; the generation store records no commit
metadata. That difference is a capability difference, not a compression win, and it is reported
rather than netted out.

After construction every generation is verified, restored into a fresh directory, and compared with
an independent re-export of the same revision. The script then corrupts one required object and
confirms that verification and restoration both refuse.

Usage:
  fair_construction.py [--repo PATH] [--revisions 20] [--out results.json]
                       [--corpus crates] [--label A]
"""

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time


def now():
    return time.perf_counter_ns()


def run(command, **kwargs):
    return subprocess.run(command, capture_output=True, check=True, **kwargs)


def revisions(repo, path, count):
    out = run(
        ["git", "-C", repo, "log", "--format=%H", "--reverse", "--", path]
    ).stdout.decode().split()
    if len(out) <= count:
        return out
    # Evenly spaced, ending at the newest, so the construction sees real history rather than an
    # arbitrary suffix of adjacent near-identical commits.
    step = len(out) / count
    return [out[min(len(out) - 1, int(index * step))] for index in range(count)]


def export(repo, rev, path, destination):
    os.makedirs(destination, exist_ok=True)
    archive = run(["git", "-C", repo, "archive", "--format=tar", rev, path]).stdout
    with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as handle:
        handle.write(archive)
        name = handle.name
    try:
        with tarfile.open(name) as tar:
            tar.extractall(destination)
    finally:
        os.unlink(name)


def hash_tree(root):
    """Independent description of a tree: type, relative path, mode, content digest or target."""
    entries = {}
    for directory, directories, files in os.walk(root):
        directories.sort()
        for name in sorted(files) + sorted(directories):
            full = os.path.join(directory, name)
            relative = os.path.relpath(full, root)
            metadata = os.lstat(full)
            mode = metadata.st_mode & 0o777
            if os.path.islink(full):
                entries[relative] = ("L", mode, os.readlink(full))
            elif os.path.isdir(full):
                entries[relative] = ("D", mode, "")
            else:
                digest = hashlib.blake2b(digest_size=20)
                with open(full, "rb") as handle:
                    for block in iter(lambda: handle.read(1 << 20), b""):
                        digest.update(block)
                entries[relative] = ("F", mode, digest.hexdigest())
    return entries


def directory_bytes(root):
    total = 0
    for directory, _, files in os.walk(root):
        for name in files:
            path = os.path.join(directory, name)
            if not os.path.islink(path):
                total += os.path.getsize(path)
    return total


def tracejit_arm(binary, repo, path, revs, scratch):
    store = os.path.join(scratch, "store")
    env = dict(os.environ)
    env["TRACEJIT_GENERATION_DIR"] = store
    saves = []
    names = []
    for index, rev in enumerate(revs):
        source = os.path.join(scratch, f"export-{index}")
        export(repo, rev, path, source)
        name = f"r{index:03d}"
        command = [binary, "generation", "save", source, "--name", name, "--json"]
        if names:
            command += ["--parent", names[-1]]
        started = now()
        completed = subprocess.run(command, capture_output=True, env=env)
        elapsed = now() - started
        if completed.returncode != 0:
            raise SystemExit(
                f"generation save failed for {rev}: {completed.stderr.decode('utf-8', 'replace')}"
            )
        report = json.loads(completed.stdout)
        saves.append(elapsed)
        names.append(name)
        shutil.rmtree(source)

    stats = json.loads(run([binary, "generation", "stats", "--json"], env=env).stdout)

    verified = 0
    restore_times = []
    mismatches = []
    for index, rev in enumerate(revs):
        completion = subprocess.run(
            [binary, "generation", "verify", names[index], "--json"],
            capture_output=True,
            env=env,
        )
        if completion.returncode == 0:
            verified += 1
        destination = os.path.join(scratch, f"restore-{index}")
        started = now()
        completed = subprocess.run(
            [binary, "generation", "restore", names[index], destination],
            capture_output=True,
            env=env,
        )
        restore_times.append(now() - started)
        if completed.returncode != 0:
            mismatches.append(f"{names[index]}: restore failed")
            continue
        reference = os.path.join(scratch, f"reference-{index}")
        export(repo, rev, path, reference)
        if hash_tree(reference) != hash_tree(destination):
            mismatches.append(f"{names[index]}: restored tree differs from the export")
        shutil.rmtree(reference)
        shutil.rmtree(destination)

    # Corrupt one required object and require a refusal, not a partial restore.
    pack = os.path.join(store, "pack/pack-0.bin")
    original = open(pack, "rb").read()
    corrupted = bytearray(original)
    # The first generation's objects start at offset 0, so the first few bytes belong to r000.
    # Flipping a byte in the middle of a pack that later generations extended can land in an object
    # r000 does not reference, which would make the "corruption" test vacuous.
    corrupted[4] ^= 0xFF
    open(pack, "wb").write(bytes(corrupted))
    verify_after = subprocess.run(
        [binary, "generation", "verify", names[0], "--json"], capture_output=True, env=env
    ).returncode
    refusal_destination = os.path.join(scratch, "refused")
    restore_after = subprocess.run(
        [binary, "generation", "restore", names[0], refusal_destination],
        capture_output=True,
        env=env,
    ).returncode
    open(pack, "wb").write(original)

    return {
        "arm": "T-generation-adaptive",
        "revisions": len(revs),
        "construction_wall_ns": sum(saves),
        "per_revision_ns": saves,
        "p50_append_ns": statistics.median(saves),
        "retained_bytes": stats["retained_bytes"],
        "pack_bytes": stats["pack_bytes"],
        "manifest_bytes": stats["manifest_bytes"],
        "delta_objects": stats["delta_objects"],
        "max_delta_depth": stats["max_delta_depth"],
        "generations": stats["generations"],
        "verified": verified,
        "restore_times_ns": restore_times,
        "p50_restore_ns": statistics.median(restore_times) if restore_times else 0,
        "mismatches": mismatches,
        "corrupt_verify_exit": verify_after,
        "corrupt_restore_exit": restore_after,
        "corrupt_restore_created_destination": os.path.exists(refusal_destination),
    }


def git_arm(repo, path, revs, scratch):
    work = os.path.join(scratch, "git-work")
    os.makedirs(work)
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = env["GIT_COMMITTER_NAME"] = "tracejit"
    env["GIT_AUTHOR_EMAIL"] = env["GIT_COMMITTER_EMAIL"] = "tracejit@example.invalid"
    env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "2026-01-01T00:00:00 +0000"
    run(["git", "init", "-q"], cwd=work, env=env)
    commits = []
    hashes = []
    for index, rev in enumerate(revs):
        source = os.path.join(scratch, f"git-export-{index}")
        export(repo, rev, path, source)
        # Clear the work tree but keep .git, so every commit records exactly this revision.
        for name in os.listdir(work):
            if name == ".git":
                continue
            target = os.path.join(work, name)
            shutil.rmtree(target) if os.path.isdir(target) else os.unlink(target)
        for name in os.listdir(source):
            shutil.copytree(os.path.join(source, name), os.path.join(work, name))
        shutil.rmtree(source)
        started = now()
        run(["git", "add", "-A"], cwd=work, env=env)
        run(["git", "commit", "-q", "--allow-empty", "-m", rev], cwd=work, env=env)
        commits.append(now() - started)
        hashes.append(run(["git", "rev-parse", "HEAD"], cwd=work, env=env).stdout.decode().strip())

    loose_bytes = directory_bytes(os.path.join(work, ".git"))
    # Both packing arms start from the same loose repository. Packing an already packed repository
    # is what made the Phase 9 comparison incomparable, so it is not repeated here.
    aggressive_work = os.path.join(scratch, "git-work-aggressive")
    shutil.copytree(work, aggressive_work, symlinks=True)
    started = now()
    run(["git", "gc", "-q"], cwd=work, env=env)
    gc_ns = now() - started
    gc_bytes = directory_bytes(os.path.join(work, ".git"))
    started = now()
    run(["git", "gc", "--aggressive", "-q"], cwd=aggressive_work, env=env)
    aggressive_ns = now() - started
    aggressive_bytes = directory_bytes(os.path.join(aggressive_work, ".git"))

    checkout_times = []
    for index, rev in enumerate(hashes):
        destination = os.path.join(scratch, f"git-checkout-{index}")
        os.makedirs(destination)
        started = now()
        archive = run(["git", "-C", work, "archive", "--format=tar", rev]).stdout
        with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as handle:
            handle.write(archive)
            name = handle.name
        try:
            with tarfile.open(name) as tar:
                tar.extractall(destination)
        finally:
            os.unlink(name)
        checkout_times.append(now() - started)
        shutil.rmtree(destination)

    return {
        "arm": "G-git",
        "revisions": len(revs),
        "commits": hashes,
        "construction_wall_ns": sum(commits),
        "per_revision_ns": commits,
        "p50_append_ns": statistics.median(commits),
        "loose_bytes": loose_bytes,
        "gc_ns": gc_ns,
        "gc_bytes": gc_bytes,
        "aggressive_ns": aggressive_ns,
        "aggressive_bytes": aggressive_bytes,
        "p50_checkout_ns": statistics.median(checkout_times),
        "checkout_times_ns": checkout_times,
        "records_commit_metadata": True,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--revisions", type=int, default=20)
    parser.add_argument("--corpus", default="crates")
    parser.add_argument("--label", default="A")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    repo = os.path.abspath(args.repo)
    revs = revisions(repo, args.corpus, args.revisions)
    if len(revs) < 2:
        sys.exit(f"not enough history for {args.corpus}")

    scratch = tempfile.mkdtemp(prefix="tracejit-p10-fair-")
    try:
        git = git_arm(repo, args.corpus, revs, scratch)
        trace = tracejit_arm(args.binary, repo, args.corpus, revs, scratch)
        result = {
            "label": args.label,
            "corpus_path": args.corpus,
            "revisions": len(revs),
            "first_revision": revs[0],
            "last_revision": revs[-1],
            "repository": repo,
            "git": git,
            "generation": trace,
            "construction_wall_ratio_generation_over_git": (
                trace["construction_wall_ns"] / git["construction_wall_ns"]
                if git["construction_wall_ns"]
                else None
            ),
            "retained_bytes_ratio_generation_over_git_gc": (
                trace["retained_bytes"] / git["gc_bytes"] if git["gc_bytes"] else None
            ),
            "logical_bytes": directory_of_revs(repo, args.corpus, revs),
        }
        with open(args.out, "w") as handle:
            json.dump(result, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print(
            f"{args.label} ({args.corpus}, {len(revs)} revs): construction "
            f"git {git['construction_wall_ns']/1e6:.0f} ms vs generation "
            f"{trace['construction_wall_ns']/1e6:.0f} ms; retained git-gc "
            f"{git['gc_bytes']/2**20:.2f} MiB vs generation "
            f"{trace['retained_bytes']/2**20:.2f} MiB; mismatches "
            f"{len(trace['mismatches'])}",
            file=sys.stderr,
        )
        print(json.dumps(result["generation"]["verified"]))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def directory_of_revs(repo, path, revs):
    """Largest revision's logical tree size, for scale."""
    total = 0
    out = run(["git", "-C", repo, "ls-tree", "-r", "-l", revs[-1], path]).stdout.decode()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1] == "blob":
            total += int(parts[3])
    return total


if __name__ == "__main__":
    main()
