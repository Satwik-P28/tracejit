#!/usr/bin/env python3
"""TJ-EXP-002 live session.

Runs the two experiments fixed in `research/tj-exp-002-protocol.md` against a
freshly built `target/release/tracejit`, and writes every number it observes to
`research/tj-exp-002/session.json`. Nothing here writes product code, touches
`main`, or calls a network service.

    python3 research/tj-exp-002/run_session.py
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / ".tjexp002" / "session"
BIN = REPO / ".tjexp002" / "bin"
TRACEJIT = REPO / "target" / "release" / "tracejit"
SOURCE = REPO / "research" / "tj-exp-002" / "workload.c"
PROBE = "TJ_EXP002_LIVE_PROBE"
PROBE_VALUE = "live-session-probe"
DEMOTABLE = {"EnvironmentValue", "WorkingDirectory", "RuntimeIdentity", "FilesystemContext"}
STRICT_FIELDS = ("type", "mode", "uid", "gid", "atime_ns", "mtime_ns")
OWNER_FIELDS = ("type", "mode", "uid", "gid")


def sh(argv, cwd=None, env=None):
    result = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True)
    return {
        "argv": [str(a) for a in argv],
        "returncode": result.returncode,
        "stdout": result.stdout.strip(),
        "stderr": result.stderr.strip(),
    }


def first_line(text):
    return text.splitlines()[0] if text.splitlines() else ""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(name, blocks, rounds):
    target = BIN / name
    argv = [
        "gcc",
        "-O2",
        f"-DTJEXP2_BLOCKS={blocks}",
        f"-DTJEXP2_ROUNDS={rounds}",
        "-o",
        str(target),
        str(SOURCE),
    ]
    result = subprocess.run(argv, cwd=REPO, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"workload build failed: {result.stderr}")
    return {"path": str(target), "argv": [str(a) for a in argv], "sha256": sha256_file(target)}


def deterministic_input(path, seed=b"tj-exp-002-input-seed", size=16384):
    out = bytearray()
    counter = 0
    while len(out) < size:
        out += hashlib.sha256(seed + counter.to_bytes(8, "big")).digest()
        counter += 1
    path.write_bytes(bytes(out[:size]))
    return {"path": str(path), "size": size, "sha256": sha256_file(path), "seed_rule": "sha256(seed || be64(counter))"}


def base_env(cache, phase_path, home):
    return {
        "HOME": home,
        "LC_ALL": "C",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "TRACEJIT_CACHE_DIR": cache,
        "TRACEJIT_PHASE_TIMING": "1",
        "TRACEJIT_PHASE_TIMING_PATH": phase_path,
        "TRACEJIT_DEBUG_LOOKUP": "1",
    }


def fetch_record(cache_dir, execution_id):
    database = Path(cache_dir) / "db.sqlite3"
    if not database.exists():
        return None
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        row = connection.execute(
            "select record_json from executions where execution_id = ?", (execution_id,)
        ).fetchone()
    finally:
        connection.close()
    return json.loads(row[0]) if row else None


def run(step, ws, cache, phase_path, home, binary, probe=None, admission="always", note=""):
    env = base_env(cache, phase_path, home)
    if probe:
        env[PROBE] = probe
    if os.path.exists(phase_path):
        os.unlink(phase_path)
    argv = [str(TRACEJIT), "run", "--admission", admission, "--json", "--", str(binary), "input.bin", "output.bin"]
    started = time.perf_counter_ns()
    result = subprocess.run(
        argv, cwd=ws, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True
    )
    wall_ns = time.perf_counter_ns() - started
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        report = {"unparsable_stdout": result.stdout}
    phases = None
    if os.path.exists(phase_path):
        with open(phase_path) as handle:
            phases = json.load(handle)
        written = Path(phase_path).with_name(f"{Path(phase_path).stem}.{step}.json")
        shutil.move(phase_path, written)
    debug = [line for line in result.stderr.splitlines() if line.startswith(("lookup key", "candidates", "candidate "))]
    record = fetch_record(cache, report.get("execution_id")) if report.get("execution_id") else None
    return {
        "step": step,
        "note": note,
        "admission": admission,
        "probe_present": probe is not None,
        "wall_ns": wall_ns,
        "exit_code": result.returncode,
        "report": report,
        "phases": phases,
        "debug_lines": debug,
        "stderr_tail": result.stderr.strip().splitlines()[-12:],
        "record_id": report.get("execution_id"),
        "record": record,
    }


def canonical(guard):
    return json.dumps(guard, sort_keys=True)


def guard_kind(guard):
    return next(iter(guard))


def guard_view(record):
    fixed = collections.Counter()
    demotable = collections.Counter()
    for guard in record["guards"]:
        (demotable if guard_kind(guard) in DEMOTABLE else fixed)[canonical(guard)] += 1
    return fixed, demotable


def environment_pairs(record):
    pairs = []
    for key, value in record["identity"]["environment"]:
        name = bytes(key["Unix"]).decode("utf-8", "replace")
        pairs.append({"name": name, "value": None if value is None else bytes(value["Unix"]).decode("utf-8", "replace")})
    return pairs


def env_guard_pairs(record):
    pairs = []
    for guard in record["guards"]:
        if guard_kind(guard) != "EnvironmentValue":
            continue
        payload = guard["EnvironmentValue"]
        pairs.append(
            {
                "name": bytes(payload["key"]["Unix"]).decode("utf-8", "replace"),
                "expected": None if payload.get("expected") is None else bytes(payload["expected"]["Unix"]).decode("utf-8", "replace"),
            }
        )
    return pairs


def compare_records(left, right):
    left_fixed, left_demotable = guard_view(left)
    right_fixed, right_demotable = guard_view(right)
    identity_fields = {}
    for field in ("executable_hash", "argv", "cwd", "runtime_identity", "environment"):
        identity_fields[field] = left["identity"].get(field) == right["identity"].get(field)
    return {
        "left": left["id"],
        "right": right["id"],
        "lookup_key_equal": left.get("lookup_key") == right.get("lookup_key"),
        "group_key_equal": (
            left["identity"]["executable_hash"] == right["identity"]["executable_hash"]
            and left["identity"]["argv"] == right["identity"]["argv"]
            and left.get("contract") == right.get("contract")
        ),
        "command_equal": left["command"] == right["command"],
        "identity_fields_equal": identity_fields,
        "fixed_guard_multiset_equal": left_fixed == right_fixed,
        "fixed_guards_only_in_left": sorted((left_fixed - right_fixed).elements()),
        "fixed_guards_only_in_right": sorted((right_fixed - left_fixed).elements()),
        "demotable_equal": left_demotable == right_demotable,
        "demotable_only_in_left": sorted((left_demotable - right_demotable).elements()),
        "demotable_only_in_right": sorted((right_demotable - left_demotable).elements()),
        "left_guard_count": len(left["guards"]),
        "right_guard_count": len(right["guards"]),
        "left_environment": environment_pairs(left),
        "right_environment": environment_pairs(right),
        "left_environment_guards": env_guard_pairs(left),
        "right_environment_guards": env_guard_pairs(right),
        "classification_equal": left.get("classification") == right.get("classification"),
        "outputs_equal": left.get("outputs") == right.get("outputs"),
        "conversion_opportunity": (left_fixed == right_fixed) and (left_demotable != right_demotable),
    }


def live_fields(path):
    st = os.stat(path)
    mode = st.st_mode
    return {
        "exists": True,
        "type": mode & 0o170000,
        "mode": mode & 0o7777,
        "uid": st.st_uid,
        "gid": st.st_gid,
        "size": st.st_size,
        "atime_ns": st.st_atime_ns,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": st.st_ctime_ns,
        "ino": st.st_ino,
    }


def artifact_fields(artifact):
    return {
        "exists": True,
        "type": artifact.get("unix_file_type"),
        "mode": artifact.get("unix_mode"),
        "uid": artifact.get("unix_uid"),
        "gid": artifact.get("unix_gid"),
        "size": None,
        "atime_ns": artifact.get("unix_accessed_ns"),
        "mtime_ns": artifact.get("unix_modified_ns"),
    }


def equality(live, recorded, content_equal):
    diffs = [field for field in STRICT_FIELDS if live.get(field) != recorded.get(field)]
    return {
        "live": live,
        "recorded": recorded,
        "strict": not diffs,
        "content_owner": not [field for field in OWNER_FIELDS if live.get(field) != recorded.get(field)],
        "content_only": live.get("type") == recorded.get("type") and content_equal,
        "strict_diffs": diffs,
        "content_equal": content_equal,
    }


def stats(values):
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0}
    payload = {
        "n": len(values),
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "mean": statistics.fmean(values),
    }
    if len(values) > 1:
        deviation = statistics.stdev(values)
        payload["stdev"] = deviation
        payload["cv_pct"] = 100.0 * deviation / payload["mean"] if payload["mean"] else None
    return payload


def experiment_one(small, repetition, session):
    root = ROOT / "exp1" / f"rep{repetition}"
    ws = root / "ws"
    cache = root / "cache"
    phase = root / "phases.json"
    ws.mkdir(parents=True, exist_ok=True)
    (root / "cache").parent.mkdir(parents=True, exist_ok=True)
    input_info = deterministic_input(ws / "input.bin")

    def fresh(start_note):
        if os.path.exists(ws / "output.bin"):
            os.unlink(ws / "output.bin")
        return start_note

    steps = []
    fresh("direct baseline; no cache is opened")
    steps.append(run("D", ws, str(cache), str(phase), str(root), small["path"], admission="never", note="direct baseline M"))

    fresh("output absent")
    steps.append(run("M1", ws, str(cache), str(phase), str(root), small["path"], note="cold run, records R1"))

    fresh("output absent")
    steps.append(run("H1", ws, str(cache), str(phase), str(root), small["path"], note="control: same environment must hit"))

    fresh("output absent")
    steps.append(run("X2", ws, str(cache), str(phase), str(root), small["path"], probe=PROBE_VALUE, note="only the probe variable is added"))

    fresh("output absent")
    steps.append(run("X3", ws, str(cache), str(phase), str(root), small["path"], probe=PROBE_VALUE, note="probe present, second run"))

    fresh("output absent")
    steps.append(run("X4", ws, str(cache), str(phase), str(root), small["path"], note="probe absent again"))

    by_step = {step["step"]: step for step in steps}
    r1 = by_step["M1"]["record"]
    r2 = by_step["X2"]["record"] or by_step["X3"]["record"]
    comparison = compare_records(r1, r2) if r1 and r2 else None
    hit = by_step["X3"]
    direct = by_step["D"]
    control = by_step["H1"]
    validation = None
    if hit["phases"]:
        validation = hit["phases"].get("guard_validation_ns", 0) + hit["phases"].get("guard_recheck_ns", 0)
    m_ns = direct["report"].get("runtime_ns")
    h_ns = hit["report"].get("runtime_ns")
    pass_rate = None
    if validation is not None and m_ns and h_ns is not None:
        remainder = m_ns - (h_ns - validation)
        pass_rate = {"V_ns": validation, "H_ns": h_ns, "M_ns": m_ns, "R_ns": h_ns - validation}
        pass_rate["p_star"] = (validation / remainder) if remainder > 0 else None
        pass_rate["denominator_positive"] = remainder > 0

    return {
        "repetition": repetition,
        "input": input_info,
        "steps": [{k: v for k, v in step.items() if k != "record"} for step in steps],
        "record_ids": {step["step"]: step["record_id"] for step in steps},
        "outcomes": {step["step"]: step["report"].get("kind") for step in steps},
        "decisions": {step["step"]: step["report"].get("cache_decision") for step in steps},
        "decision_reasons": {step["step"]: step["report"].get("decision_reason") for step in steps},
        "candidate_counts": {
            step["step"]: next((line.split()[-1] for line in step["debug_lines"] if line.startswith("candidates ")), None)
            for step in steps
        },
        "lookup_keys": {
            step["step"]: next((line.rsplit(" ", 1)[-1] for line in step["debug_lines"] if line.startswith("lookup key")), None)
            for step in steps
        },
        "guard_reports": {step["step"]: step["report"].get("guards") for step in steps},
        "runtimes_ns": {step["step"]: step["report"].get("runtime_ns") for step in steps},
        "wall_ns": {step["step"]: step["wall_ns"] for step in steps},
        "control_hit": control["report"].get("kind") == "Reused",
        "comparison": comparison,
        "economics": pass_rate,
        "miss_cost": {
            "miss_step": "X2",
            "hit_step": "X3",
            "miss_runtime_ns": by_step["X2"]["report"].get("runtime_ns"),
            "hit_runtime_ns": h_ns,
            "miss_minus_hit_runtime_ns": (by_step["X2"]["report"].get("runtime_ns") or 0) - (h_ns or 0),
            "miss_wall_ns": by_step["X2"]["wall_ns"],
            "hit_wall_ns": hit["wall_ns"],
            "miss_minus_hit_wall_ns": by_step["X2"]["wall_ns"] - hit["wall_ns"],
            "miss_minus_direct_ns": (by_step["X2"]["report"].get("runtime_ns") or 0) - (m_ns or 0),
        },
    }


def experiment_two(big, repetition):
    root = ROOT / "exp2" / f"rep{repetition}"
    ws = root / "ws"
    cache = root / "cache"
    phase = root / "phases.json"
    ws.mkdir(parents=True, exist_ok=True)
    input_info = deterministic_input(ws / "input.bin")

    def reset():
        if os.path.exists(ws / "output.bin"):
            os.unlink(ws / "output.bin")

    reset()
    direct = run("D", ws, str(cache), str(phase), str(root), big["path"], admission="never", note="direct baseline M")
    reset()
    cold = run("C1", ws, str(cache), str(phase), str(root), big["path"], note="cold run, records the execution")
    record = cold["record"]
    artifact = record["outputs"][0]
    baseline_sha = sha256_file(ws / "output.bin")

    hits = []
    for index in range(1, 14):
        before_sha = sha256_file(ws / "output.bin")
        before = live_fields(ws / "output.bin")
        test = equality(before, artifact_fields(artifact), before_sha == baseline_sha)
        step = run(f"H{index}", ws, str(cache), str(phase), str(root), big["path"], note="hit; destination untouched since the previous run")
        after = live_fields(ws / "output.bin")
        phases = step["phases"] or {}
        runtime = step["report"].get("runtime_ns")
        restore = phases.get("cas_restore_ns")
        hits.append(
            {
                "index": index,
                "kind": step["report"].get("kind"),
                "decision": step["report"].get("cache_decision"),
                "guards": step["report"].get("guards"),
                "runtime_ns": runtime,
                "cas_restore_ns": restore,
                "restore_share": (restore / runtime) if restore is not None and runtime else None,
                "phases": phases,
                "equality": test,
                "live_before": before,
                "live_after": after,
                "sha_before": before_sha,
                "sha_after": sha256_file(ws / "output.bin"),
                "wall_ns": step["wall_ns"],
                "record_id": step["record_id"],
            }
        )

    metadata_stat_ns = None
    probe_path = ws / "output.bin"
    started = time.perf_counter_ns()
    for _ in range(1000):
        os.stat(probe_path)
    metadata_stat_ns = (time.perf_counter_ns() - started) / 1000

    started = time.perf_counter_ns()
    read_total = 0
    with open(probe_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            read_total += len(chunk)
    content_read_ns = time.perf_counter_ns() - started

    return {
        "repetition": repetition,
        "input": input_info,
        "direct": {k: v for k, v in direct.items() if k != "record"},
        "cold": {k: v for k, v in cold.items() if k != "record"},
        "record_id": cold["record_id"],
        "artifact": {k: v for k, v in artifact.items() if k not in ("content", "permission")},
        "artifact_content_hex": bytes(artifact["content"]).hex(),
        "artifact_permission_origin": artifact.get("permission"),
        "baseline_sha256": baseline_sha,
        "hits": hits,
        "metadata_stat_ns": metadata_stat_ns,
        "content_read_ns": content_read_ns,
        "content_read_bytes": read_total,
        "record_output_count": len(record["outputs"]),
        "record_guard_count": len(record["guards"]),
    }


def main():
    if not TRACEJIT.exists():
        raise SystemExit(f"missing {TRACEJIT}; build the workspace first")
    ROOT.mkdir(parents=True, exist_ok=True)
    BIN.mkdir(parents=True, exist_ok=True)
    for stale in ("exp1", "exp2"):
        shutil.rmtree(ROOT / stale, ignore_errors=True)

    small = build("w-small", 1, 16000)
    big = build("w-big", 256, 1)

    session = {
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "uname": sh(["uname", "-a"])["stdout"],
            "hostname": sh(["hostname"])["stdout"],
            "os_release": sh(["bash", "-c", "grep PRETTY_NAME /etc/os-release"])["stdout"],
            "nproc": sh(["nproc"])["stdout"],
            "uid": sh(["id"])["stdout"],
            "filesystem_workspace": sh(["stat", "-f", "-c", "%n %T %t", str(REPO)])["stdout"],
            "filesystem_tmp": sh(["stat", "-f", "-c", "%n %T %t", "/tmp"])["stdout"],
            "mount_options_workspace": sh(["findmnt", "-no", "OPTIONS", "-T", str(REPO)])["stdout"],
        },
        "toolchain": {
            "rustc": sh(["rustc", "--version"])["stdout"],
            "cargo": sh(["cargo", "--version"])["stdout"],
            "rustc_host": sh(["bash", "-c", "rustc -vV | grep host"])["stdout"],
            "gcc": sh(["gcc", "--version"])["stdout"].splitlines()[0],
            "python": sh(["python3", "--version"])["stdout"],
            "tracejit_version": sh([str(TRACEJIT), "--version"])["stdout"],
            "tracejit_sha256": sha256_file(TRACEJIT),
            "tracejit_doctor": sh([str(TRACEJIT), "doctor"])["stdout"],
        },
        "git": {
            "branch": sh(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=REPO)["stdout"],
            "head": sh(["git", "rev-parse", "HEAD"], cwd=REPO)["stdout"],
            "status": sh(["git", "status", "--porcelain"], cwd=REPO)["stdout"],
        },
        "workloads": {"w-small": small, "w-big": big, "source": str(SOURCE)},
        "protocol_environment": base_env("<per-repetition cache>", "<per-repetition path>", "<per-repetition root>"),
        "probe_variable": {"name": PROBE, "value": PROBE_VALUE},
        "experiment_one": [],
        "experiment_two": [],
    }

    for repetition in (1, 2, 3):
        session["experiment_one"].append(experiment_one(small, repetition, session))
    for repetition in (1, 2, 3):
        session["experiment_two"].append(experiment_two(big, repetition))

    one = session["experiment_one"]
    two = session["experiment_two"]
    session["summary"] = {
        "exp1": {
            "repetitions": len(one),
            "runs_per_repetition": len(one[0]["steps"]),
            "outcomes": {rep["repetition"]: rep["outcomes"] for rep in one},
            "probe_miss": [rep["outcomes"]["X2"] == "Executed" and rep["decisions"]["X2"] != "Reused" for rep in one],
            "conversion_opportunities": [
                rep["comparison"]["conversion_opportunity"] if rep["comparison"] else None for rep in one
            ],
            "fixed_guard_equal": [
                rep["comparison"]["fixed_guard_multiset_equal"] if rep["comparison"] else None for rep in one
            ],
            "p_star": [rep["economics"]["p_star"] if rep["economics"] else None for rep in one],
            "miss_minus_hit_runtime_ns": [rep["miss_cost"]["miss_minus_hit_runtime_ns"] for rep in one],
            "miss_minus_direct_ns": [rep["miss_cost"]["miss_minus_direct_ns"] for rep in one],
            "hit_runtime_ns": stats([rep["runtimes_ns"]["X3"] for rep in one]),
            "hit_runtime_ns_per_rep": [stats([rep["runtimes_ns"]["H1"], rep["runtimes_ns"]["X3"], rep["runtimes_ns"]["X4"]]) for rep in one],
            "miss_runtime_ns": stats([rep["runtimes_ns"]["X2"] for rep in one]),
            "direct_runtime_ns": stats([rep["runtimes_ns"]["D"] for rep in one]),
            "validation_ns": stats([rep["economics"]["V_ns"] if rep["economics"] else None for rep in one]),
        },
        "exp2": {
            "repetitions": len(two),
            "hits_per_repetition": len(two[0]["hits"]),
            "hit_population": sum(len(rep["hits"]) for rep in two),
            "restore_ns": stats([hit["cas_restore_ns"] for rep in two for hit in rep["hits"]]),
            "restore_ns_per_rep": [stats([hit["cas_restore_ns"] for hit in rep["hits"]]) for rep in two],
            "hit_runtime_ns": stats([hit["runtime_ns"] for rep in two for hit in rep["hits"]]),
            "hit_runtime_ns_per_rep": [stats([hit["runtime_ns"] for hit in rep["hits"]]) for rep in two],
            "restore_share": stats([hit["restore_share"] for rep in two for hit in rep["hits"]]),
            "restore_share_per_rep": [stats([hit["restore_share"] for hit in rep["hits"]]) for rep in two],
            "strict_matches": sum(1 for rep in two for hit in rep["hits"] if hit["equality"]["strict"]),
            "content_owner_matches": sum(1 for rep in two for hit in rep["hits"] if hit["equality"]["content_owner"]),
            "content_only_matches": sum(1 for rep in two for hit in rep["hits"] if hit["equality"]["content_only"]),
            "metadata_stat_ns": stats([rep["metadata_stat_ns"] for rep in two]),
            "content_read_ns": stats([rep["content_read_ns"] for rep in two]),
            "direct_runtime_ns": stats([rep["direct"]["report"].get("runtime_ns") for rep in two]),
            "first_hit_restore_ns": [rep["hits"][0]["cas_restore_ns"] for rep in two],
            "first_hit_runtime_ns": [rep["hits"][0]["runtime_ns"] for rep in two],
            "first_hit_share": [rep["hits"][0]["restore_share"] for rep in two],
        },
    }
    session["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    destination = REPO / "research" / "tj-exp-002" / "session.json"
    with open(destination, "w") as handle:
        json.dump(session, handle, indent=2, sort_keys=False)
        handle.write("\n")
    print(json.dumps(session["summary"], indent=2))
    print(f"wrote {destination}")


if __name__ == "__main__":
    sys.exit(main())
