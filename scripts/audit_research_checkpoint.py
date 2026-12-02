#!/usr/bin/env python3
"""Read-only audit of discovery checkpoints. Never imports or executes generated candidates."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import sqlite3
import tarfile
import tempfile
import unittest

MAX_BYTES = 512 * 1024 * 1024
STATE_FILES = {"engine_state.json", "compute_ledger.json", "circuit_breaker.json",
               "tick.json", "skip_log.jsonl", "latest.json", "latest.md"}

def require(condition, message):
    if not condition:
        raise ValueError(message)

def audit(path):
    members = {}
    total = 0
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            allowed = (name.parts and name.parts[0] in {"ledger", "generated"}) or (
                len(name.parts) == 2 and name.parts[0] == "state" and name.parts[1] in STATE_FILES)
            require(allowed and not name.is_absolute() and ".." not in name.parts,
                    f"unexpected checkpoint path: {name}")
            require(member.isdir() or member.isfile(), f"nonregular member: {name}")
            key = str(name)
            require(key not in members, f"duplicate checkpoint member: {name}")
            members[key] = member
            total += member.size
            require(total <= MAX_BYTES and len(members) <= 100000, "checkpoint exceeds audit budget")
        def read(name):
            require(name in members and members[name].isfile(), f"missing file: {name}")
            with archive.extractfile(members[name]) as stream:
                return stream.read()
        state = json.loads(read("state/engine_state.json"))
        require(isinstance(state, dict), "state must be an object")
        cycles = state.get("discovery_cycles")
        seen = state.get("seen_candidate_hashes")
        require(type(cycles) is int and cycles >= 1, "no recorded discovery cycle")
        require(isinstance(seen, list) and seen and all(isinstance(x, str) and x for x in seen),
                "no candidate identities")
        require(len(seen) == len(set(seen)), "duplicate candidate identities")
        generated = state.get("generated_policy") or {}
        if generated.get("status") == "passed":
            require(generated.get("checked") == generated.get("native_checked")
                    and type(generated.get("checked")) is int and generated["checked"] > 0,
                    "generated candidate has no matching native checks")
            for field in ("source", "rust_source"):
                name = PurePosixPath(generated[field])
                require(not name.is_absolute() and ".." not in name.parts, "unsafe generated path")
                require(bool(read("generated/" + str(name))), "empty generated source")
        db_name = "ledger/evidence.sqlite"
        # Checkpoint is an inert artifact; only copy SQLite bytes to a fresh temp directory.
        require(db_name + "-wal" not in members or members[db_name + "-wal"].size == 0,
                "uncheckpointed SQLite WAL")
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "evidence.sqlite"
            db.write_bytes(read(db_name))
            with sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
                require(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
                        "SQLite integrity check failed")
        report = {"checkpoint_sha256": hashlib.file_digest(open(path, "rb"), "sha256").hexdigest(),
                  "discovery_cycles": cycles, "distinct_candidates": len(seen),
                  "generated_status": generated.get("status", "absent"),
                  "verification_epoch": state.get("verification_epoch"),
                  "scope": "structural integrity and state continuity only"}
        return report, set(seen)

def compare(new, old):
    a, a_seen = new
    b, b_seen = old
    require(a["discovery_cycles"] >= b["discovery_cycles"], "cycle counter rolled back")
    require(b_seen <= a_seen, "candidate lineage lost")

class AuditTests(unittest.TestCase):
    def fixture(self, folder, name, seen, cycles, extra=None):
        db = folder / "fixture.sqlite"
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS evidence (id INTEGER)")
        path = folder / name
        files = {"state/engine_state.json": json.dumps({"discovery_cycles": cycles,
                 "seen_candidate_hashes": seen}).encode(), "ledger/evidence.sqlite": db.read_bytes()}
        files.update(extra or {})
        with tarfile.open(path, "w:gz") as t:
            for key, data in files.items():
                info = tarfile.TarInfo(key)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        return path
    def test_continuity_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            a = audit(self.fixture(folder, "a.tar.gz", ["a"], 1))
            b = audit(self.fixture(folder, "b.tar.gz", ["a", "b"], 2))
            compare(b, a)
            with self.assertRaises(ValueError):
                compare(a, b)
    def test_traversal_and_duplicate_candidates(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            with self.assertRaises(ValueError):
                audit(self.fixture(folder, "a.tar.gz", ["a"], 1, {"generated/../escape": b"x"}))
            with self.assertRaises(ValueError):
                audit(self.fixture(folder, "b.tar.gz", ["a", "a"], 1))
    def test_corrupt_database(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(sqlite3.DatabaseError):
                audit(self.fixture(Path(temp), "a.tar.gz", ["a"], 1,
                      {"ledger/evidence.sqlite": b"not a database"}))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", nargs="?", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(AuditTests)).wasSuccessful() else 1
    require(args.checkpoint is not None, "checkpoint required")
    current = audit(args.checkpoint)
    report = current[0]
    if args.previous:
        previous = audit(args.previous)
        compare(current, previous)
        report["previous_sha256"] = previous[0]["checkpoint_sha256"]
        report["candidate_delta"] = report["distinct_candidates"] - previous[0]["distinct_candidates"]
        report["cycle_delta"] = report["discovery_cycles"] - previous[0]["discovery_cycles"]
    print(json.dumps(report, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
