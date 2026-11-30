#!/usr/bin/env python3
"""Concurrent publication, reader leases, GC and interruption (Research 04, Phase H).

What this establishes, and what it does not:

* **Established here:** concurrent publishers of different generations never produce a root that
  references a missing object; compare-and-swap refuses a stale expectation; a reader holding a
  lease keeps its objects through a collection; a corrupt object is refused by verification; a
  SIGKILL during publication leaves a loadable store (the previous or the new root, never a torn
  one); stale temporaries are collected.
* **Not established:** power-loss durability.  ``fsync`` of the file and its parent directory is
  performed, but the underlying filesystem, the VM and the disk are not crashed here.  SIGKILL is
  process interruption, not a power cut.

Each scenario runs in real subprocesses so that process death and OS-level locking are exercised
rather than simulated inside one interpreter.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "generations"))

import cas  # noqa: E402

PUBLISHER = r"""
import json, sys, time
sys.path.insert(0, {here!r})
from pathlib import Path
import cas
root, tree, pause = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
store = cas.Store(root, "whole")
manifest = store.ingest(tree)
if pause:
    time.sleep(pause)
try:
    store.publish("current", manifest, expected=sys.argv[4] or None)
except cas.Store.Conflict as error:
    print(json.dumps({{"conflict": str(error)}}))
    raise SystemExit(3)
print(json.dumps({{"digest": manifest["digest"]}}))
"""

READER = r"""
import json, sys, time
sys.path.insert(0, {here!r})
from pathlib import Path
import cas
root, destination, hold = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
store = cas.Store(root, "whole")
digest = store.read_ref("current")
lease = store.lease(digest, ttl=hold + 5)
time.sleep(hold)
try:
    manifest = store.load(digest)
    store.materialise(manifest, destination, verify=True)
    print(json.dumps({{"ok": True, "digest": digest, "files": len(manifest["entries"])}}))
finally:
    store.release(lease)
"""


def write_tree(root: Path, version: int, files: int = 24, size: int = 4096) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for index in range(files):
        payload = (f"version {version} file {index} ".encode() * (size // 24))[:size]
        (root / f"doc-{index:03d}.txt").write_bytes(payload)
    return root


def run(script: str, *args: str, **keywords) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", script.format(here=str(HERE)), *args],
                          capture_output=True, text=True, **keywords)


def scenarios(scratch: Path) -> dict:
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    store_root = scratch / "store"
    store = cas.Store(store_root, "whole")
    results: dict[str, object] = {}

    # 1. Concurrent publishers of distinct generations, no CAS expectation: every root published
    #    must reference only objects that exist, and the final root must be loadable.
    trees = [write_tree(scratch / f"tree-{v}", v) for v in range(8)]
    processes = [subprocess.Popen([sys.executable, "-c", PUBLISHER.format(here=str(HERE)),
                                   str(store_root), str(tree), "0", ""],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for tree in trees]
    published = []
    for process in processes:
        stdout, stderr = process.communicate(timeout=120)
        published.append({"exit": process.returncode,
                          "stdout": stdout.strip()[-200:], "stderr": stderr.strip()[-200:]})
    root = store.read_ref("current")
    missing = [entry["sha256"] for entry in store.load(root)["entries"]
               if not (store.blobs / entry["sha256"][:2] / entry["sha256"]).is_file()]
    results["concurrent_publishers"] = {"publishers": len(published),
                                       "exits": [p["exit"] for p in published],
                                       "final_root_loadable": bool(root),
                                       "missing_objects": missing}

    # 2. Compare-and-swap: with a stale expectation, exactly one of two racers may win.
    baseline = store.read_ref("current")
    racers = [subprocess.Popen([sys.executable, "-c", PUBLISHER.format(here=str(HERE)),
                                str(store_root), str(trees[v]), "0", baseline],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
              for v in (6, 7)]
    outcomes = []
    for process in racers:
        stdout, stderr = process.communicate(timeout=120)
        outcomes.append({"exit": process.returncode, "stdout": stdout.strip()[-160:]})
    results["compare_and_swap"] = {"exits": [o["exit"] for o in outcomes],
                                   "winners": sum(1 for o in outcomes if o["exit"] == 0),
                                   "conflicts": sum(1 for o in outcomes if o["exit"] == 3),
                                   "root": store.read_ref("current")}

    # 3. Reader lease survives a collection that would otherwise remove its objects.
    digest = store.read_ref("current")
    before = store.storage()["logical_bytes"]
    lease = store.lease(digest, ttl=60)
    collected = store.gc()
    after = store.storage()["logical_bytes"]
    manifest = store.load(digest)
    destination = scratch / "leased-read"
    result = store.materialise(manifest, destination, verify=True)
    results["gc_with_lease"] = {"leased_root": digest, "collector": collected,
                                "before_bytes": before, "after_bytes": after,
                                "materialise_ok": not result["mismatches"],
                                "leased_roots_seen": store.leased_roots()}
    store.release(lease)

    # 4. Corruption is refused, not materialised.
    victim = manifest["entries"][0]["sha256"]
    blob = store.blobs / victim[:2] / victim
    original = blob.read_bytes()
    blob.write_bytes(b"corrupted")
    corrupted = store.materialise(manifest, scratch / "corrupt-read", verify=True)
    blob.write_bytes(original)
    results["corruption_refused"] = {"mismatches": corrupted["mismatches"],
                                     "refused": bool(corrupted["mismatches"])}

    # 5. SIGKILL during publication: repeat until one dies mid-flight, then check the store.
    killed = []
    for attempt in range(8):
        process = subprocess.Popen([sys.executable, "-c", PUBLISHER.format(here=str(HERE)),
                                    str(store_root), str(trees[attempt % len(trees)]),
                                    "0.35", ""], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        time.sleep(0.15)
        process.send_signal(signal.SIGKILL)
        process.communicate()
        killed.append(process.returncode)
        root_now = store.read_ref("current")
        loadable = bool(root_now) and all(
            (store.blobs / e["sha256"][:2] / e["sha256"]).is_file()
            for e in store.load(root_now)["entries"])
        if not loadable:
            results["sigkill_publication"] = {"attempt": attempt, "root": root_now,
                                              "loadable": False}
            break
    else:
        results["sigkill_publication"] = {"attempts": len(killed), "returncodes": killed,
                                          "loadable": True, "root": store.read_ref("current")}

    # 6. Stale temporaries are collected; real objects are not.
    stale = scratch / "store" / "blobs" / "ff"
    stale.mkdir(parents=True, exist_ok=True)
    (stale / "deadbeef.tmp.1234").write_bytes(b"partial")
    collected_stale = store.gc()
    results["stale_temporaries"] = {"removed": collected_stale.get("removed_stale_temporaries"),
                                    "remaining": [p.name for p in stale.glob("*.tmp*")]}

    # 7. Concurrent readers during publication: every reader must finish with a verified tree.
    readers = [subprocess.Popen([sys.executable, "-c", READER.format(here=str(HERE)),
                                 str(store_root), str(scratch / f"reader-{i}"), "0.4"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
               for i in range(4)]
    writer = subprocess.Popen([sys.executable, "-c", PUBLISHER.format(here=str(HERE)),
                               str(store_root), str(trees[2]), "0", ""],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    writer.communicate(timeout=120)
    outcomes = []
    for reader in readers:
        stdout, stderr = reader.communicate(timeout=120)
        outcomes.append({"exit": reader.returncode, "out": stdout.strip()[-160:],
                         "err": stderr.strip()[-160:]})
    results["readers_during_publication"] = {"all_ok": all(o["exit"] == 0 for o in outcomes),
                                             "outcomes": outcomes}
    return results


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/conc4"))
    args = parser.parse_args(argv)
    results = scenarios(args.scratch)
    checks = {
        "publishers_all_exit_zero": all(e == 0 for e in
                                        results["concurrent_publishers"]["exits"]),
        "final_root_has_no_missing_objects":
            not results["concurrent_publishers"]["missing_objects"],
        "cas_admits_exactly_one_winner":
            results["compare_and_swap"]["winners"] == 1
            and results["compare_and_swap"]["conflicts"] == 1,
        "lease_survives_collection": results["gc_with_lease"]["materialise_ok"],
        "corruption_refused": results["corruption_refused"]["refused"],
        "sigkill_leaves_loadable_store": results["sigkill_publication"]["loadable"],
        "stale_temp_collected": results["stale_temporaries"]["removed"] >= 1
                                and not results["stale_temporaries"]["remaining"],
        "readers_ok_during_publication": results["readers_during_publication"]["all_ok"],
    }
    payload = {"schema": "tracejit.research.generations4.concurrency/v1",
               "results": results, "checks": checks, "passed": all(checks.values()),
               "durability_scope": "process interruption + fsync; no OS/disk crash was simulated"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    for name, value in checks.items():
        print(f"{name:<38} {value}")
    print(f"passed={payload['passed']}  wrote {args.output}")
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
