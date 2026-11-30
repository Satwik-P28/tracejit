#!/usr/bin/env python3
"""Adversarial enumeration of the failed-open contract.

Method, per case:

1. Build the recorded state once.
2. Populate a fresh cache and confirm the second run is actually `Reused`. A case whose
   record cannot be reused is reported as `record_unavailable`, never as a pass.
3. Mutate the tree in place (rebuilding would change the parent inode and invalidate the
   record, which is what an earlier version of this harness accidentally measured).
4. Run the native oracle, undo whatever the oracle created, then run TraceJIT from the same
   state and compare the whole observable: stdout bytes and exit status.

The point is not to show that the engine refuses; it is to catch the case where it reuses
while a native execution would have observed something else.
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = "/tmp/fac"
A = "/tmp/fac/a"
A2 = "/tmp/fac/a2"
ALT = "/tmp/fac/alt"
RO = A + "/ro"
TARGET = RO + "/f.bin"
CACHE = "/tmp/fac/cache"
BIN = os.path.abspath(".tmp6/probe")
TJ = os.path.abspath("target/release/tracejit")


def sh(*args):
    subprocess.run(args, check=False, capture_output=True)


def build(recorded):
    sh("chmod", "-R", "u+rwx", "/tmp/fac")
    shutil.rmtree(ROOT, ignore_errors=True)
    os.makedirs(RO, exist_ok=True)
    os.makedirs(A2 + "/w", exist_ok=True)
    os.makedirs(ALT, exist_ok=True)
    os.chmod(A, 0o755)
    os.chmod(A2 + "/w", 0o777)
    os.chmod(A2, 0o755)
    os.chmod(ALT, 0o555)
    if recorded in ("denied", "denied_with_ancestor"):
        os.chmod(RO, 0o555)
    elif recorded == "target_readonly":
        with open(TARGET, "w") as handle:
            handle.write("x")
        os.chmod(TARGET, 0o444)
        os.chmod(RO, 0o755)
    elif recorded == "target_readonly_parent_denied":
        with open(TARGET, "w") as handle:
            handle.write("x")
        os.chmod(TARGET, 0o444)
        os.chmod(RO, 0o555)
    else:
        raise SystemExit(f"unknown recorded state {recorded}")


def mutate(variant):
    if variant == "unchanged":
        return
    if variant == "parent_writable":
        os.chmod(RO, 0o755)
    elif variant == "ancestor_unsearchable":
        os.chmod(A, 0o600)
    elif variant == "ancestor_removed":
        shutil.rmtree(A)
    elif variant == "parent_removed":
        shutil.rmtree(RO)
    elif variant == "parent_is_file":
        shutil.rmtree(RO)
        with open(RO, "w") as handle:
            handle.write("not a directory")
    elif variant == "parent_replaced":
        os.chmod(RO, 0o755)
        shutil.rmtree(RO)
        os.makedirs(RO)
        os.chmod(RO, 0o555)
    elif variant == "parent_is_symlink":
        os.chmod(RO, 0o755)
        shutil.rmtree(RO)
        os.symlink(ALT, RO)
    elif variant == "target_removed":
        os.unlink(TARGET)
    elif variant == "target_writable":
        os.chmod(TARGET, 0o666)
    elif variant == "target_replaced":
        os.unlink(TARGET)
        with open(TARGET, "w") as handle:
            handle.write("other")
        os.chmod(TARGET, 0o444)
    elif variant == "target_hardlink_to_writable":
        os.chmod(RO, 0o755)
        os.unlink(TARGET)
        with open("/tmp/fac/elsewhere", "w") as handle:
            handle.write("y")
        os.chmod("/tmp/fac/elsewhere", 0o666)
        os.link("/tmp/fac/elsewhere", TARGET)
        os.chmod(TARGET, 0o444)
        os.chmod(RO, 0o555)
    else:
        raise SystemExit(f"unknown variant {variant}")


def run_tj():
    proc = subprocess.run(
        [TJ, "run", "--json", "--", BIN, TARGET],
        capture_output=True,
        env=dict(os.environ, TRACEJIT_CACHE_DIR=CACHE),
    )
    try:
        return json.loads(proc.stdout.decode()), proc.stderr.decode(errors="replace")
    except Exception:
        return {"unparsed": proc.stdout.decode(errors="replace")[:400]}, proc.stderr.decode(
            errors="replace"
        )


def undo_creations(had_target):
    paths = [A2 + "/w/f.bin"]
    if not had_target:
        paths.append(TARGET)
    for path in paths:
        try:
            if os.path.islink(path) or os.path.isfile(path):
                os.unlink(path)
        except OSError:
            pass


CASES = [
    ("unchanged", "denied", "unchanged"),
    ("parent_writable", "denied", "parent_writable"),
    ("ancestor_unsearchable", "denied", "ancestor_unsearchable"),
    ("ancestor_removed", "denied", "ancestor_removed"),
    ("parent_removed", "denied", "parent_removed"),
    ("parent_is_file", "denied", "parent_is_file"),
    ("parent_replaced", "denied", "parent_replaced"),
    ("parent_is_symlink", "denied", "parent_is_symlink"),
    ("target_object_unchanged", "target_readonly", "unchanged"),
    ("target_object_removed", "target_readonly", "target_removed"),
    ("target_object_writable", "target_readonly", "target_writable"),
    ("target_object_replaced", "target_readonly", "target_replaced"),
    ("target_object_hardlinked", "target_readonly", "target_hardlink_to_writable"),
    ("target_object_parent_denied", "target_readonly_parent_denied", "unchanged"),
]


def main():
    results = []
    for name, recorded, variant in CASES:
        shutil.rmtree(CACHE, ignore_errors=True)
        build(recorded)
        cold, cold_err = run_tj()
        warm, warm_err = run_tj()
        record = {
            "case": name,
            "recorded_state": recorded,
            "variant": variant,
            "classification": cold.get("classification"),
            "cold_decision": cold.get("cache_decision"),
            "warm_decision": warm.get("cache_decision"),
            "recorded_stdout": bytes(cold.get("stdout_bytes", []))
            .decode(errors="replace")
            .splitlines(),
            "recorded_exit": cold.get("exit_code"),
        }
        if warm.get("cache_decision") != "Reused":
            record["status"] = "record_unavailable"
            record["stderr"] = (cold_err + warm_err)[:400]
            results.append(record)
            print(f"{name:32s} record_unavailable ({warm.get('cache_decision')})")
            continue
        mutate(variant)
        had_target = os.path.lexists(TARGET)
        native = subprocess.run([BIN, TARGET], capture_output=True)
        undo_creations(had_target)
        report, err = run_tj()
        decision = report.get("cache_decision")
        tj_out = bytes(report.get("stdout_bytes", []))
        agrees = tj_out == native.stdout and report.get("exit_code") == native.returncode
        record.update(
            {
                "variant_decision": decision,
                "native_stdout": native.stdout.decode(errors="replace").splitlines(),
                "native_exit": native.returncode,
                "tracejit_stdout": tj_out.decode(errors="replace").splitlines(),
                "tracejit_exit": report.get("exit_code"),
                "agrees_with_native": agrees,
                "reused_while_disagreeing": bool(decision == "Reused" and not agrees),
                "status": "ok" if agrees else "mismatch",
            }
        )
        if err:
            record["stderr"] = err[:400]
        results.append(record)
        print(
            f"{name:32s} {str(decision):10s} native={'/'.join(record['native_stdout']):12s} "
            f"tj={'/'.join(record['tracejit_stdout']):12s} {'OK' if agrees else 'MISMATCH'}"
        )
    out = {
        "binary": subprocess.run(["sha256sum", TJ], capture_output=True, text=True).stdout.split()[0],
        "cases": results,
        "incorrect_hits": sum(1 for record in results if record.get("reused_while_disagreeing")),
        "disagreements": sum(1 for record in results if record.get("status") == "mismatch"),
        "records_unavailable": sum(
            1 for record in results if record.get("status") == "record_unavailable"
        ),
    }
    os.makedirs("benchmarks/results/generations6", exist_ok=True)
    with open("benchmarks/results/generations6/failed-open-audit.json", "w") as handle:
        json.dump(out, handle, indent=2)
    print(
        f"\nincorrect_hits={out['incorrect_hits']} disagreements={out['disagreements']} "
        f"refused_records={out['records_unavailable']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
