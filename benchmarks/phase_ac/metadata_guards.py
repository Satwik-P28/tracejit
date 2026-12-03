#!/usr/bin/env python3
"""Phase AC: adversarial input-metadata matrix for the guard audit.

For each mutation the same change is applied to a native twin and to the traced
workspace, so the oracle compares "what the command does after this mutation"
against "what TraceJIT does after the same mutation".  A HIT whose observation
differs is an incorrect hit; a DEOPT is the conservative, correct outcome.

The command is `gzip -9 -c`, chosen because it has real compute, no workspace
output (so the comparison isolates *input* guards) and it already reuses under
`allocator-entropy-v1` with an unchanged input.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH / "realworld_v2"))

import oracle  # noqa: E402
import runner  # noqa: E402

COMMAND = ["gzip", "-9", "-c", "corpus.txt"]
POLICY = "allocator-entropy-v1"


def fixture() -> bytes:
    return b"".join(f"row {i:06d} value {(i * 7919) % 100003}\n".encode() for i in range(3000))


def mutate(name: str, ws: Path) -> str:
    target = ws / "corpus.txt"
    info = target.stat()
    if name == "unchanged":
        return "no change"
    if name == "mtime_only":
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns + 5 * 10**9))
        return "mtime +5 s, identical content"
    if name == "atime_only":
        os.utime(target, ns=(info.st_atime_ns + 5 * 10**9, info.st_mtime_ns))
        return "atime +5 s, identical content and mtime"
    if name == "ctime_only":
        os.chmod(target, 0o640)
        os.chmod(target, 0o644)
        return "chmod 640 then 644: same mode, new ctime"
    if name == "same_size_same_content_rewrite":
        target.write_bytes(fixture())
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        return "rewrote identical bytes and restored mtime (new ctime, new inode data)"
    if name == "same_size_changed_content_rewrite":
        before = target.read_bytes()
        changed = bytes([before[0] ^ 1]) + before[1:]
        target.write_bytes(changed)
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        assert target.stat().st_size == info.st_size
        assert target.stat().st_mtime_ns == info.st_mtime_ns
        assert target.read_bytes() != before
        return "rewrote changed bytes at identical size and restored mtime"
    if name == "changed_bytes_replacement":
        before = target.read_bytes()
        replacement = ws / "replacement.txt"
        replacement.write_bytes(bytes([before[0] ^ 1]) + before[1:])
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, target)
        assert target.stat().st_size == info.st_size
        assert target.stat().st_mtime_ns == info.st_mtime_ns
        assert target.read_bytes() != before
        return "replaced inode with changed bytes, identical size and mtime"
    if name == "equal_bytes_replacement":
        replacement = ws / "replacement.txt"
        replacement.write_bytes(fixture())
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, target)
        return "unlink + recreate with identical bytes and mtime (new inode)"
    if name == "permission_change":
        os.chmod(target, 0o600)
        return "mode 0644 -> 0600"
    if name == "hardlink_substitution":
        other = ws / "other.txt"
        other.write_bytes(fixture())
        os.utime(other, ns=(info.st_atime_ns, info.st_mtime_ns))
        target.unlink()
        os.link(other, target)
        return "input replaced by a hard link to an identical copy (nlink 2)"
    if name == "symlink_replacement":
        other = ws / "other.txt"
        other.write_bytes(fixture())
        os.utime(other, ns=(info.st_atime_ns, info.st_mtime_ns))
        target.unlink()
        os.symlink("other.txt", target)
        return "input replaced by a symlink to an identical copy"
    raise SystemExit(f"unknown mutation {name}")


MUTATIONS = [
    "unchanged",
    "mtime_only",
    "atime_only",
    "ctime_only",
    "same_size_same_content_rewrite",
    "same_size_changed_content_rewrite",
    "changed_bytes_replacement",
    "equal_bytes_replacement",
    "permission_change",
    "hardlink_substitution",
    "symlink_replacement",
]


def traced_observation(report, decision, stdout, stderr, workspace):
    """Use independently reported child status; malformed reports cannot pass."""
    if decision.get("parse_error") or not isinstance(report, dict):
        raise ValueError("missing or malformed TraceJIT report")
    if type(report.get("exit_code")) is not int:
        raise ValueError("missing or invalid independently reported child exit status")
    return oracle.process_observation(report["exit_code"], stdout, stderr, workspace)


def gate(rows):
    return bool(rows and rows[0]["mutation"] == "unchanged"
                and rows[0]["reused"] and all(r["observation_matches_native"] for r in rows)
                and not any(r["incorrect_hit"] for r in rows))


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "corpus.txt").write_bytes(fixture())
        tree = oracle.observe_workspace(root)
        native = oracle.process_observation(0, b"stdout", b"", tree)
        traced = traced_observation({"exit_code": 7}, {}, b"stdout", b"", tree)
        result = oracle.compare(native, traced)
        assert not result["match"]
        assert result["covered_differences"] == [{"field": "exit_status", "native": 0, "traced": 7}]
        for report, decision in [(None, {}), ({}, {}), ({"exit_code": True}, {}), ({"exit_code": 0}, {"parse_error": "bad"})]:
            try:
                traced_observation(report, decision, b"", b"", tree)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid report accepted")
        ok = {"mutation": "unchanged", "reused": True, "observation_matches_native": True, "incorrect_hit": False}
        assert gate([ok])
        assert not gate([{**ok, "reused": False}])
        assert not gate([{**ok, "observation_matches_native": False, "incorrect_hit": True}])
        assert not gate([ok, {"mutation": "changed", "reused": False, "observation_matches_native": False, "incorrect_hit": False}])
        for mutation in ("same_size_changed_content_rewrite", "changed_bytes_replacement"):
            (root / "corpus.txt").write_bytes(fixture())
            before = (root / "corpus.txt").stat()
            mutate(mutation, root)
            after = (root / "corpus.txt").stat()
            assert before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
            assert (root / "corpus.txt").read_bytes() != fixture()
    print("Metadata oracle: exit-status mismatch, malformed reports, no-hit and changed-content controls passed")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracejit", type=Path, default=runner.REPO / "target/release/tracejit")
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/ac-metadata-guards"))
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        self_test()
        return 0

    payload = fixture()
    rows = []
    for name in MUTATIONS:
        root = args.scratch / name
        shutil.rmtree(root, ignore_errors=True)
        native_ws = root / "native"
        traced_ws = root / "traced"
        for ws in (native_ws, traced_ws):
            ws.mkdir(parents=True)
            (ws / "corpus.txt").write_bytes(payload)
            os.utime(ws / "corpus.txt", ns=(1_600_000_000 * 10**9, 1_600_000_000 * 10**9))
        env = runner.cache_env(dict(os.environ), root / "cache")
        _, cold, cold_report, cold_stdout, cold_stderr = runner.run_traced(args.tracejit, COMMAND, traced_ws, env, POLICY)
        cold_obs = traced_observation(cold_report, cold, cold_stdout, cold_stderr, oracle.observe_workspace(traced_ws))
        if cold_obs["exit_status"] != 0 or runner.is_hit(cold):
            raise RuntimeError("cold prime did not execute successfully")
        description = mutate(name, native_ws)
        mutate(name, traced_ws)
        native = subprocess.run(COMMAND, cwd=native_ws, env=env, capture_output=True)
        native_obs = oracle.process_observation(
            native.returncode, native.stdout, native.stderr, oracle.observe_workspace(native_ws)
        )
        _, warm, warm_report, warm_stdout, warm_stderr = runner.run_traced(
            args.tracejit, COMMAND, traced_ws, env, POLICY
        )
        warm_obs = traced_observation(warm_report, warm, warm_stdout, warm_stderr, oracle.observe_workspace(traced_ws))
        compare = oracle.compare(native_obs, warm_obs)
        hit = runner.is_hit(warm)
        rows.append(
            {
                "mutation": name,
                "description": description,
                "cold_decision": (cold or {}).get("cache_decision"),
                "warm_decision": (warm or {}).get("kind"),
                "warm_cache_decision": (warm or {}).get("cache_decision"),
                "native_exit_status": native_obs["exit_status"],
                "traced_exit_status": warm_obs["exit_status"],
                "reused": hit,
                "observation_matches_native": compare["match"],
                "covered_differences": compare["covered_differences"],
                "incorrect_hit": hit and not compare["match"],
            }
        )
        shutil.rmtree(root, ignore_errors=True)

    summary = {
        "command": COMMAND,
        "policy": POLICY,
        "mutations": len(rows),
        "incorrect_hits": sum(1 for row in rows if row["incorrect_hit"]),
        "positive_control_hit": rows[0]["reused"],
        "mismatches": sum(not row["observation_matches_native"] for row in rows),
        "gate_passed": gate(rows),
        "reused_after_mutation": sum(1 for row in rows if row["reused"]),
        "deoptimised": sum(1 for row in rows if row["warm_cache_decision"] == "Deoptimized"),
    }
    text = json.dumps({"summary": summary, "rows": rows}, indent=2, sort_keys=True)
    target = args.output or HERE.parent / "results/phaseac/metadata_guards.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text + "\n")
    for row in rows:
        print(f"{row['mutation']:34s} {str(row['warm_cache_decision']):12s} "
              f"reused={row['reused']} match={row['observation_matches_native']} "
              f"incorrect={row['incorrect_hit']}")
    print(json.dumps(summary, sort_keys=True))
    return 0 if gate(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
