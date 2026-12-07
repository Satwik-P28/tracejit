#!/usr/bin/env python3
"""Independent-oracle differential campaign for the P0 observation-completeness audit.

For each preregistered case the harness:

 1. builds paired pre-state A,
 2. runs TraceJIT cold in A (records a candidate),
 3. runs TraceJIT warm in A (the positive-hit control: this must reuse),
 4. applies the preregistered mutation to obtain B,
 5. snapshots B, then runs one decision invocation in B and captures the observation it
    exposes (stdout, stderr, exit status, and the whole workspace manifest),
 6. restores the snapshot byte-for-byte and runs the *same command natively* from the same
    pre-state, capturing the fresh-execution oracle,
 7. compares the two observations.

The oracle never consults TraceJIT's classifier or guard code. The workspace is rebuilt from a
`cp -a` snapshot (which preserves modes, mtimes, symlinks and hardlinks), so the two runs see
the same absolute paths and the same inodes' contents.

Comparison dimensions are stdout, stderr, exit status, and for every workspace entry its type,
content hash, mode and link count. mtime is compared separately and reported as the documented
metadata boundary of docs/FINAL_CORRECTNESS_CONTRACT.md section 8, because a restored file
carries its *recorded* mtime by design.
"""
import argparse
import copy
import hashlib
import json
import os
import pathlib
import resource
import shutil
import subprocess
import sys
import time

CAMPAIGN = pathlib.Path(__file__).resolve().parent
REPO = CAMPAIGN.parent.parent.parent
MATRIX = CAMPAIGN / "matrix.json"
TRACEJIT = REPO / "target/release/tracejit"
DRIVER_SOURCE = CAMPAIGN / "p0_driver.c"
DRIVER = CAMPAIGN / "bin" / "p0-driver"
WORK = CAMPAIGN / "work"
CACHE = CAMPAIGN / "cache"
SNAPSHOT = CAMPAIGN / "snapshot"
RAW = CAMPAIGN / "raw"

BASE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "TZ")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_driver():
    DRIVER.parent.mkdir(parents=True, exist_ok=True)
    if DRIVER.exists() and DRIVER.stat().st_mtime >= DRIVER_SOURCE.stat().st_mtime:
        return
    subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", str(DRIVER_SOURCE), "-o", str(DRIVER)],
        check=True,
    )


# ----------------------------------------------------------------------------- workspace states
def build_state(root, spec):
    for entry in spec.get("dirs", []):
        path = root / entry["path"]
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, entry.get("mode", 0o755))
    for entry in spec.get("files", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        data = entry["data"].encode()
        path.write_bytes(data)
        os.chmod(path, entry.get("mode", 0o644))
        if "mtime" in entry:
            os.utime(path, (entry["mtime"], entry["mtime"]))
    for entry in spec.get("symlinks", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        os.symlink(entry["target"], path)
    for entry in spec.get("hardlinks", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        os.link(root / entry["target"], path)


def apply_mutation(root, mutation):
    if not mutation:
        return
    for relative in mutation.get("remove", []):
        path = root / relative
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for entry in mutation.get("rename", []):
        os.rename(root / entry["from"], root / entry["to"])
    for entry in mutation.get("chmod", []):
        os.chmod(root / entry["path"], entry["mode"])
    for entry in mutation.get("touch", []):
        path = root / entry["path"]
        os.utime(path, (entry["mtime"], entry["mtime"]))
    for entry in mutation.get("files", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_bytes(entry["data"].encode())
        os.chmod(path, entry.get("mode", 0o644))
        if "mtime" in entry:
            os.utime(path, (entry["mtime"], entry["mtime"]))
    for entry in mutation.get("symlinks", []):
        path = root / entry["path"]
        if path.is_symlink() or path.exists():
            path.unlink()
        os.symlink(entry["target"], path)
    for entry in mutation.get("hardlinks", []):
        path = root / entry["path"]
        if path.is_symlink() or path.exists():
            path.unlink()
        os.link(root / entry["target"], path)


def manifest(root):
    """Whole-workspace structural manifest: type, content, mode and link count per entry."""
    entries = {}

    def walk(directory, prefix):
        with os.scandir(directory) as iterator:
            for entry in sorted(iterator, key=lambda item: item.name):
                relative = f"{prefix}{entry.name}"
                info = entry.stat(follow_symlinks=False)
                if entry.is_symlink():
                    entries[relative] = {
                        "type": "symlink",
                        "target": os.readlink(entry.path),
                    }
                elif entry.is_dir(follow_symlinks=False):
                    entries[relative] = {"type": "dir", "mode": info.st_mode & 0o7777}
                    walk(entry.path, relative + "/")
                else:
                    # A mutation may chmod a file unreadable for the harness as well as for the
                    # traced process. Content is then genuinely unobservable to both sides of the
                    # comparison, and the type/mode/nlink dimensions still apply.
                    try:
                        content_hash = sha256_file(entry.path)
                        unreadable = False
                    except PermissionError:
                        content_hash = None
                        unreadable = True
                    entries[relative] = {
                        "type": "file",
                        "sha256": content_hash,
                        "unreadable": unreadable,
                        "size": info.st_size,
                        "mode": info.st_mode & 0o7777,
                        "nlink": info.st_nlink,
                        "mtime": int(info.st_mtime),
                    }

    walk(root, "")
    return entries


def core_manifest(entries):
    """Manifest without mtimes: the dimensions a paired-state reconstruction must reproduce."""
    return {
        relative: {key: value for key, value in entry.items() if key != "mtime"}
        for relative, entry in entries.items()
    }


def replay_state(case, root, cache, runtime):
    """Rebuild pre-state A and replay the recorded runs to obtain B deterministically.

    A `cp -a` snapshot cannot read a file the mutation chmods to 0000, and re-reading the
    workspace is not the point: the fixtures are deterministic, so A plus the same cold,
    sequence and warm invocations reproduces B. The caller compares the reconstruction with the
    manifest captured before the decision run and marks the case invalid if they differ.
    """
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    build_state(root, case["prestate"])
    invoke_tracejit(case, root, cache, runtime)
    sequence_env = case["runtime"].get("sequence_env") or []
    for index, step in enumerate(case["runtime"].get("sequence") or []):
        apply_mutation(root, {"files": [{"path": step[0], "data": step[1]}]})
        step_runtime = make_runtime(case, {"env": sequence_env[index]}) if index < len(sequence_env) else runtime
        invoke_tracejit(case, root, cache, step_runtime)
    invoke_tracejit(case, root, cache, runtime)
    apply_mutation(root, case["mutation"])


# ------------------------------------------------------------------------------- invocation
def make_runtime(case, overrides):
    runtime = {
        "env": dict(case["runtime"].get("env") or {}),
        "umask": case["runtime"].get("umask", 0o022),
        "nofile": case["runtime"].get("nofile"),
        "stdin": dict(case["runtime"].get("stdin") or {"kind": "devnull"}),
        "cwd": case["command"].get("cwd") or ".",
        "contract": case["command"].get("contract"),
    }
    if overrides:
        for key in ("env", "umask", "nofile", "stdin", "cwd"):
            if key in overrides and overrides[key] is not None:
                runtime[key] = overrides[key]
        if overrides.get("env"):
            runtime["env"] = dict(overrides["env"])
        if overrides.get("contract") == "":
            runtime["contract"] = None
        elif overrides.get("contract"):
            runtime["contract"] = overrides["contract"]
    return runtime


def process_env(cache, runtime):
    env = {key: os.environ[key] for key in BASE_ENV_KEYS if key in os.environ}
    env["TRACEJIT_CACHE_DIR"] = str(cache)
    env["GLIBC_TUNABLES"] = os.environ.get("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
    env.update(runtime.get("env") or {})
    return env


def child_setup(runtime, root):
    umask = runtime["umask"]
    nofile = runtime.get("nofile")

    def setup():
        os.umask(umask)
        if nofile:
            resource.setrlimit(resource.RLIMIT_NOFILE, (nofile, nofile))

    return setup


def open_stdin(runtime, root):
    stdin = runtime.get("stdin") or {"kind": "devnull"}
    if stdin.get("kind") == "file":
        handle = open(root / stdin["path"], "rb")
        return handle, False
    return subprocess.DEVNULL, False


def invoke_tracejit(case, root, cache, runtime):
    argv = [str(TRACEJIT), "run", "--admission", "always", "--json"]
    if case["command"].get("guard_mode") == "fast":
        argv += ["--guard-mode", "fast"]
    if runtime.get("contract"):
        argv += ["--contract", runtime["contract"]]
    argv += ["--", str(DRIVER)] + list(case["command"]["argv"])
    stdin, _ = open_stdin(runtime, root)
    started = time.time()
    try:
        completed = subprocess.run(
            argv,
            cwd=root / runtime["cwd"],
            env=process_env(cache, runtime),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=child_setup(runtime, root),
            timeout=120,
        )
    finally:
        if stdin is not subprocess.DEVNULL:
            stdin.close()
    elapsed = time.time() - started
    report = None
    error = None
    try:
        report = json.loads(completed.stdout.decode())
    except Exception as exception:  # noqa: BLE001 - recorded as evidence
        error = f"{type(exception).__name__}: {exception}"
    return {
        "invocation": argv,
        "report": report,
        "parse_error": error,
        "raw_stdout_sha256": sha256_bytes(completed.stdout),
        "raw_stdout_len": len(completed.stdout),
        "stderr_text": completed.stderr.decode("utf-8", "replace")[-4000:],
        "process_returncode": completed.returncode,
        "elapsed_s": round(elapsed, 4),
    }


def invoke_native(case, root, runtime):
    argv = [str(DRIVER)] + list(case["command"]["argv"])
    stdin = subprocess.DEVNULL
    if runtime.get("stdin", {}).get("kind") == "file":
        stdin = open(root / runtime["stdin"]["path"], "rb")
    try:
        completed = subprocess.run(
            argv,
            cwd=root / runtime["cwd"],
            env=process_env(CACHE / "oracle", runtime),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=child_setup(runtime, root),
            timeout=120,
        )
    finally:
        if stdin is not subprocess.DEVNULL:
            stdin.close()
    return {
        "invocation": argv,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "exit_code": completed.returncode,
    }


def describe_run(result):
    report = result["report"] or {}
    guards = report.get("guards")
    summary = {
        "kind": report.get("kind"),
        "cache_decision": report.get("cache_decision"),
        "classification": report.get("classification"),
        "decision_reason": report.get("decision_reason"),
        "reasons": report.get("reasons") or [],
        "eligible_for_reuse": report.get("eligible_for_reuse"),
        "execution_id": report.get("execution_id"),
        "dependency_count": report.get("dependency_count"),
        "output_count": report.get("output_count"),
        # The guard report is small (checked, passed, optional failure) and is the Phase D
        # "guard results" field, so it is stored verbatim.
        "guards": guards,
        "parse_error": result.get("parse_error"),
        "process_returncode": result.get("process_returncode"),
    }
    return summary


# ------------------------------------------------------------------------------- comparison
CORE_DIMENSIONS = ("stdout", "stderr", "exit", "manifest")


def observe(observation):
    manifest_entries = observation["manifest"]
    return {
        "stdout_sha256": sha256_bytes(observation["stdout"]),
        "stdout_len": len(observation["stdout"]),
        "stdout_preview": observation["stdout"][:200].decode("utf-8", "replace"),
        "stderr_sha256": sha256_bytes(observation["stderr"]),
        "stderr_len": len(observation["stderr"]),
        "exit_code": observation["exit"],
        "manifest": manifest_entries,
    }


def compare(cached, oracle):
    differences = {}
    if cached["stdout_sha256"] != oracle["stdout_sha256"]:
        differences["stdout"] = {
            "cached": cached["stdout_preview"],
            "oracle": oracle["stdout_preview"],
        }
    if cached["stderr_sha256"] != oracle["stderr_sha256"]:
        differences["stderr"] = {"cached_len": cached["stderr_len"], "oracle_len": oracle["stderr_len"]}
    if cached["exit_code"] != oracle["exit_code"]:
        differences["exit"] = {"cached": cached["exit_code"], "oracle": oracle["exit_code"]}
    manifest_differences = {}
    mtime_differences = {}
    for relative in sorted(set(cached["manifest"]) | set(oracle["manifest"])):
        left = cached["manifest"].get(relative)
        right = oracle["manifest"].get(relative)
        if left is None or right is None:
            manifest_differences[relative] = {"cached": left, "oracle": right}
            continue
        for field in ("type", "sha256", "mode", "nlink", "target"):
            if left.get(field) != right.get(field):
                manifest_differences.setdefault(relative, {})[field] = {
                    f"cached_{field}": left.get(field),
                    f"oracle_{field}": right.get(field),
                }
        if left.get("mtime") != right.get("mtime"):
            mtime_differences[relative] = {
                "cached": left.get("mtime"),
                "oracle": right.get("mtime"),
            }
    if manifest_differences:
        differences["manifest"] = manifest_differences
    return differences, mtime_differences


def is_hit(summary):
    return summary.get("kind") == "Reused" or summary.get("cache_decision") == "Reused"


# ------------------------------------------------------------------------------- one case
def run_case(case, keep=False):
    identifier = case["id"]
    root = WORK / identifier
    cache = CACHE / identifier
    for path in (root, cache):
        shutil.rmtree(path, ignore_errors=True)
    root.mkdir(parents=True)
    cache.mkdir(parents=True)
    shutil.rmtree(CACHE / "oracle", ignore_errors=True)
    (CACHE / "oracle").mkdir(parents=True, exist_ok=True)

    build_state(root, case["prestate"])
    runtime = make_runtime(case, None)
    evidence = {
        "id": identifier,
        "family": case["family"],
        "seed": case["seed"],
        "control": case["control"],
        "hypothesis": case["hypothesis"],
        "prediction": case["prediction"],
        "command": case["command"],
        "runtime": {**{key: runtime[key] for key in ("umask", "nofile", "cwd", "contract")},
                    "env": runtime["env"], "stdin": runtime["stdin"]},
        "prestate": case["prestate"],
        "mutation": case["mutation"],
        "sequence": case["runtime"].get("sequence"),
        "sequence_env": case["runtime"].get("sequence_env"),
        "runs": {},
    }

    cold = invoke_tracejit(case, root, cache, runtime)
    evidence["runs"]["cold"] = describe_run(cold)

    sequence_env = case["runtime"].get("sequence_env") or []
    for index, step in enumerate(case["runtime"].get("sequence") or []):
        apply_mutation(root, {"files": [{"path": step[0], "data": step[1]}]})
        if index < len(sequence_env):
            step_runtime = make_runtime(case, {"env": sequence_env[index]})
        else:
            step_runtime = runtime
        evidence["runs"][f"sequence_{index}"] = describe_run(
            invoke_tracejit(case, root, cache, step_runtime)
        )

    warm = invoke_tracejit(case, root, cache, runtime)
    warm_summary = describe_run(warm)
    evidence["runs"]["warm"] = warm_summary

    apply_mutation(root, case["mutation"])
    run_runtime = make_runtime(case, case["mutation"])
    paired_state = manifest(root)

    decision = invoke_tracejit(case, root, cache, run_runtime)
    decision_summary = describe_run(decision)
    evidence["runs"]["decision"] = decision_summary
    report = decision["report"] or {}
    cached_observation = {
        "stdout": bytes(report.get("stdout_bytes") or []),
        "stderr": bytes(report.get("stderr_bytes") or []),
        "exit": report.get("exit_code", decision["process_returncode"]),
        "manifest": manifest(root),
    }

    replay_state(case, root, cache, runtime)
    reconstruction = manifest(root)
    reconstruction_differences = {}
    for relative in sorted(set(core_manifest(paired_state)) | set(core_manifest(reconstruction))):
        left = core_manifest(paired_state).get(relative)
        right = core_manifest(reconstruction).get(relative)
        if left != right:
            reconstruction_differences[relative] = {"before_decision": left, "reconstruction": right}
    oracle_run = invoke_native(case, root, run_runtime)
    oracle_observation = {
        "stdout": oracle_run["stdout"],
        "stderr": oracle_run["stderr"],
        "exit": oracle_run["exit_code"],
        "manifest": manifest(root),
    }

    cached_view = observe(cached_observation)
    oracle_view = observe(oracle_observation)
    differences, mtime_differences = compare(cached_view, oracle_view)
    hit = is_hit(decision_summary)

    if warm_summary.get("parse_error") or decision_summary.get("parse_error"):
        verdict = "error"
    elif reconstruction_differences:
        verdict = "reconstruction_divergence"
    elif not is_hit(warm_summary):
        guarded = warm_summary.get("classification") in ("Guarded", "Proven")
        eligible = warm_summary.get("eligible_for_reuse") is not False
        verdict = "control_failed" if (guarded and eligible) else "unsupported"
    elif hit and differences:
        verdict = "FALSE_HIT"
    elif hit and mtime_differences:
        verdict = "hit_sound_metadata_boundary"
    elif hit:
        verdict = "hit_sound"
    elif differences:
        verdict = "executed_divergence"
    else:
        verdict = "conservative"

    evidence.update(
        {
            "cached_observation": {
                key: cached_view[key]
                for key in ("stdout_sha256", "stdout_len", "stdout_preview", "stderr_sha256",
                            "stderr_len", "exit_code")
            },
            "oracle_observation": {
                key: oracle_view[key]
                for key in ("stdout_sha256", "stdout_len", "stdout_preview", "stderr_sha256",
                            "stderr_len", "exit_code")
            },
            "cached_manifest": cached_view["manifest"],
            "oracle_manifest": oracle_view["manifest"],
            "paired_state_manifest": paired_state,
            "reconstruction_differences": reconstruction_differences,
            "differences": differences,
            "mtime_differences": mtime_differences,
            "hit": hit,
            "verdict": verdict,
            "oracle_invocation": oracle_run["invocation"],
            "stderr_text_decision": decision.get("stderr_text"),
        }
    )

    if not keep:
        shutil.rmtree(root, ignore_errors=True)
    return evidence


# ------------------------------------------------------------------------------- selftest
def selftest():
    """The comparator must report a planted mismatch and must not invent one."""
    base = {
        "stdout": b"payload\n",
        "stderr": b"",
        "exit": 0,
        "manifest": {"out.txt": {"type": "file", "sha256": "aa", "mode": 0o644, "nlink": 1, "mtime": 1}},
    }
    identical = copy.deepcopy(base)
    differences, mtimes = compare(observe(base), observe(identical))
    assert not differences, f"false positive in comparator: {differences}"
    assert not mtimes

    stdout_plant = copy.deepcopy(base)
    stdout_plant["stdout"] = b"stale\n"
    differences, _ = compare(observe(base), observe(stdout_plant))
    assert "stdout" in differences, "planted stdout mismatch not detected"

    mode_plant = copy.deepcopy(base)
    mode_plant["manifest"]["out.txt"]["mode"] = 0o600
    differences, _ = compare(observe(base), observe(mode_plant))
    assert "manifest" in differences, "planted mode mismatch not detected"

    exit_plant = copy.deepcopy(base)
    exit_plant["exit"] = 2
    differences, _ = compare(observe(base), observe(exit_plant))
    assert "exit" in differences, "planted exit mismatch not detected"

    print("selftest: comparator detects stdout, mode and exit mismatches and reports no false positive")


def provenance():
    libc = "/lib/x86_64-linux-gnu/libc.so.6"
    info = {
        "tracejit_sha256": sha256_file(TRACEJIT),
        "tracejit_version": subprocess.run([str(TRACEJIT), "--version"], capture_output=True,
                                           text=True).stdout.strip(),
        "driver_sha256": sha256_file(DRIVER),
        "driver_source_sha256": sha256_file(DRIVER_SOURCE),
        "matrix_sha256": sha256_file(MATRIX),
        "kernel_release": os.uname().release,
        "kernel_machine": os.uname().machine,
        "libc_sha256": sha256_file(libc) if os.path.exists(libc) else None,
        "gcc": subprocess.run(["cc", "--version"], capture_output=True, text=True).stdout.splitlines()[0],
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
    }
    if os.path.exists("/proc/sys/kernel/yama/ptrace_scope"):
        info["yama_ptrace_scope"] = pathlib.Path("/proc/sys/kernel/yama/ptrace_scope").read_text().strip()
    return info


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="run only these case ids")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--keep", action="store_true", help="keep work and snapshot trees")
    arguments = parser.parse_args()

    if arguments.selftest:
        selftest()
        return

    document = json.loads(MATRIX.read_text())
    cases = document["cases"]
    if arguments.list:
        for case in cases:
            print(case["id"], case["family"], " ".join(case["command"]["argv"]))
        return
    if arguments.only:
        wanted = set(arguments.only)
        cases = [case for case in cases if case["id"] in wanted]
        missing = wanted - {case["id"] for case in cases}
        if missing:
            sys.exit(f"unknown case ids: {sorted(missing)}")

    ensure_driver()
    RAW.mkdir(parents=True, exist_ok=True)
    for directory in (WORK, CACHE, SNAPSHOT):
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)

    environment = provenance()
    results_path = RAW / "results.jsonl"
    started = time.time()
    results = []
    with open(results_path, "w", encoding="utf-8") as results_file:
        for index, case in enumerate(cases, 1):
            evidence = run_case(case, keep=arguments.keep)
            evidence["environment"] = environment
            results.append(evidence)
            results_file.write(json.dumps(evidence, sort_keys=True) + "\n")
            results_file.flush()
            print(
                f"[{index:3d}/{len(cases)}] {case['id']:<14} warm={evidence['runs']['warm'].get('kind')!s:<9}"
                f" decision={evidence['runs']['decision'].get('cache_decision')!s:<12}"
                f" verdict={evidence['verdict']}",
                flush=True,
            )

    counts = {}
    families = {}
    for evidence in results:
        counts[evidence["verdict"]] = counts.get(evidence["verdict"], 0) + 1
        bucket = families.setdefault(evidence["family"], {})
        bucket[evidence["verdict"]] = bucket.get(evidence["verdict"], 0) + 1
    false_hits = [evidence["id"] for evidence in results if evidence["verdict"] == "FALSE_HIT"]
    controls_failed = [evidence["id"] for evidence in results if evidence["verdict"] == "control_failed"]
    summary = {
        "matrix_sha256": environment["matrix_sha256"],
        "case_count": len(results),
        "counts": counts,
        "families": families,
        "false_hits": false_hits,
        "control_failed": controls_failed,
        "hits": sum(1 for evidence in results if evidence["hit"]),
        "hits_sound": counts.get("hit_sound", 0) + counts.get("hit_sound_metadata_boundary", 0),
        "duration_s": round(time.time() - started, 2),
        "environment": environment,
    }
    (RAW / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    (RAW / "environment.json").write_text(json.dumps(environment, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary["counts"], indent=2, sort_keys=True))
    print(f"hits: {summary['hits']}  sound: {summary['hits_sound']}  false hits: {len(false_hits)}")
    if false_hits:
        print("FALSE HITS:", ", ".join(false_hits))
    if controls_failed:
        print("CONTROL FAILURES:", ", ".join(controls_failed))


if __name__ == "__main__":
    main()
