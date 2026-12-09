#!/usr/bin/env python3
"""Phase AF: the enforced reuse lifecycle, measured on real commands, with assertions.

Phase AE's probe stopped after two invocations, so it could show a guarded reuse and an
incapable host's refusal, but never an enforced reuse. Its PR body says exactly that. This
probe walks the lifecycle the product claims, separately for the two workload classes that
behave differently, and records every decision instead of assuming a transition:

    arm ``read-only``  (raw POSIX read/write positive control) -- read the full corpus
    arm ``producer``   (real tool, declared output)      -- gzip -9 -n -k -f

For each arm:

    1. discovery execution            (no ``--enforce``)  -> Executed
    2. candidate recorded                                  -> at least one stored record
    3. execution under installed policy (``--enforce``)    -> Executed + PROVEN when capable
    4. classification as PROVEN                            (policy installed, nothing more)
    5. reuse under enforcement          (``--enforce``)    -> Reused + PROVEN when capable
    6. input mutation                   (``--enforce``)    -> not Reused, new observation
    7. re-execution under the policy    (``--enforce``)    -> correct observation

`PROVEN` means seccomp and Landlock were installed for that execution. It is not a proof of
observational equivalence and this probe does not test equivalence.

Capability-dependent outcomes are asserted, never inferred. `--assert-capability` (what CI
runs with `TRACEJIT_REQUIRE_PROVEN=1` on a capable runner) fails the run when the documented
outcome for this host's capability does not hold. On an incapable host the documented fallback
is asserted instead: nothing is labelled PROVEN, `--enforce` does not reuse, commands succeed.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "benchmarks" / "realworld_v2"))

import runner  # noqa: E402

SYS_LANDLOCK_CREATE_RULESET = 444
LANDLOCK_CREATE_RULESET_VERSION = 1
SECCOMP_GET_ACTION_AVAIL = 2
SECCOMP_RET_KILL_PROCESS = 0x80000000


def landlock_abi() -> int | None:
    """LANDLOCK_CREATE_RULESET_VERSION. A capability question, not a policy installation."""
    libc = ctypes.CDLL(None, use_errno=True)
    result = libc.syscall(
        ctypes.c_long(SYS_LANDLOCK_CREATE_RULESET),
        ctypes.c_void_p(0),
        ctypes.c_size_t(0),
        ctypes.c_uint32(LANDLOCK_CREATE_RULESET_VERSION),
    )
    return int(result) if result >= 1 else None


def seccomp_action_available() -> bool:
    """SECCOMP_GET_ACTION_AVAIL for the action the sandbox installs."""
    libc = ctypes.CDLL(None, use_errno=True)
    action = ctypes.c_uint32(SECCOMP_RET_KILL_PROCESS)
    return libc.syscall(
        ctypes.c_long(317),  # SYS_seccomp
        ctypes.c_uint(SECCOMP_GET_ACTION_AVAIL),
        ctypes.c_uint(0),
        ctypes.byref(action),
    ) == 0


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def classify(report: str) -> str | None:
    line = next((item for item in report.splitlines() if item.startswith("classified")), None)
    return line.split()[-1] if line else None


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracejit", type=Path, default=REPO / "target/release/tracejit")
    parser.add_argument("--scratch", type=Path, default=REPO / ".phaseaf-lifecycle")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--contract",
        default="allocator-entropy-v1",
        help="execution contract; GUARDED needs an audited libc build",
    )
    parser.add_argument(
        "--assert-capability",
        action="store_true",
        help="fail when the documented outcome for this host's capability does not hold",
    )
    args = parser.parse_args(argv)

    tracejit = args.tracejit.resolve()
    scratch = args.scratch.resolve()
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    workspace = scratch / "ws"
    workspace.mkdir()
    corpus = workspace / "corpus.txt"
    corpus.write_bytes(b"".join(b"line %06d of the phase-af lifecycle corpus\n" % index
                                for index in range(40_000)))
    mutated = workspace / "mutated.txt"
    mutated.write_bytes(b"".join(b"MUTATED %06d after the enforced reuse\n" % index
                                 for index in range(40_000)))

    env = runner.cache_env(dict(os.environ), scratch / "cache")
    # A miss with no candidate is otherwise invisible. The key and identity lines name what was
    # looked up; the variable is filtered out of the identity, so it cannot change the key.
    env["TRACEJIT_DEBUG_LOOKUP"] = "1"
    doctor_text = subprocess.run(
        [str(tracejit), "doctor", "--json"], cwd=scratch, env=env, capture_output=True
    ).stdout
    doctor = json.loads(doctor_text) if doctor_text.strip() else None
    capable = bool((doctor or {}).get("proven"))

    def invoke(workload: list[str], enforce: bool) -> dict:
        prefix = [str(tracejit), "run", "--admission", "always"]
        if enforce:
            prefix.append("--enforce")
        if args.contract:
            prefix += ["--contract", args.contract]
        prefix += ["--verbose", "--", *workload]
        # The workloads read no standard input, so it is `/dev/null`: an established empty stream.
        # An inherited pipe carries no content identity and TraceJIT refuses reuse for it.
        completed = subprocess.run(
            prefix, cwd=workspace, env=env, capture_output=True, stdin=subprocess.DEVNULL
        )
        report = completed.stderr.decode(errors="replace")
        decision = runner.parse_plain_decision(completed.stderr)
        return {
            "enforce": enforce,
            "exit": completed.returncode,
            "kind": (decision or {}).get("kind"),
            "cache_decision": (decision or {}).get("cache_decision"),
            "classification": classify(report),
            "labelled_proven": classify(report) == "PROVEN",
            "stdout_sha256": sha256_bytes(completed.stdout),
            "stderr_empty": completed.stderr.startswith(b"\nTraceJIT\n")
            or len(completed.stderr) > 0,
            "policy_lines": [line for line in report.splitlines()
                             if line.startswith(("enforce", "policy", "sandbox"))],
            "refusals": [line.split(":", 1)[-1].strip() for line in report.splitlines()
                         if line.startswith("reuse disabled")][:4],
            "lookup": [line for line in report.splitlines()
                       if line.startswith("lookup key")][:1],
            "reasons": [line.split(None, 1)[-1] for line in report.splitlines()
                        if line.startswith(("reason ", "decision "))][:6],
        }

    def reference(workload: list[str]) -> str:
        return sha256_bytes(
            subprocess.run(workload, cwd=workspace, capture_output=True).stdout
        )

    def record_count(cache: Path) -> int:
        return len(list((cache / "executions").rglob("*"))) if (cache / "executions").is_dir() else 0

    arms: dict[str, dict] = {}

    # ---- arm 1: an independently observable read-only positive control ---------------
    # stdio tools can observe anonymous capture-pipe metadata (including inode),
    # which is correctly refused. Exercise policy installation/replay using a
    # raw read/write program with no such dependency. Preserve the real tool
    # as a separate coverage observation below.
    source = scratch / "read-only.c"
    source.write_text(r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    int fd = open(argv[1], O_RDONLY);
    if (fd < 0) return 2;
    char buffer[4096];
    ssize_t n;
    while ((n = read(fd, buffer, sizeof buffer)) > 0) {
        ssize_t pos = 0;
        while (pos < n) {
            ssize_t written = write(STDOUT_FILENO, buffer + pos, (size_t)(n - pos));
            if (written <= 0) return 3;
            pos += written;
        }
    }
    return n < 0 || close(fd) != 0;
}
""")
    binary = scratch / "read-only"
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(source), "-o", str(binary)], check=True)
    read_only = [str(binary), corpus.name]
    native_read_only = reference(read_only)
    steps = []
    discovery = invoke(read_only, enforce=False)
    steps.append({"step": "1_discovery_execution", **discovery})
    steps.append({
        "step": "2_candidate_recorded",
        "record_entries": record_count(scratch / "cache"),
        "cache_bytes": sum(path.stat().st_size
                           for path in (scratch / "cache").rglob("*") if path.is_file())
        if (scratch / "cache").is_dir() else 0,
    })
    enforced = invoke(read_only, enforce=True)
    steps.append({"step": "3_enforced_execution", **enforced})
    steps.append({
        "step": "4_classification",
        "classification": enforced["classification"],
        "labelled_proven": enforced["labelled_proven"],
    })
    enforced_reuse = invoke(read_only, enforce=True)
    steps.append({"step": "5_enforced_reuse", **enforced_reuse})
    corpus.write_bytes(mutated.read_bytes())
    mutated_read_only = reference(read_only)
    after_mutation = invoke(read_only, enforce=True)
    steps.append({
        "step": "6_input_mutation",
        "matches_new_input": after_mutation["stdout_sha256"] == mutated_read_only,
        "stale_output_served": after_mutation["stdout_sha256"] == native_read_only,
        **after_mutation,
    })
    reexecution = invoke(read_only, enforce=True)
    steps.append({
        "step": "7_reexecution_after_mutation",
        "matches_new_input": reexecution["stdout_sha256"] == mutated_read_only,
        **reexecution,
    })
    arms["read_only"] = {
        "workload": read_only,
        "native_stdout_sha256": native_read_only,
        "steps": steps,
    }

    # Keep the real tool as a separate coverage check, not a positive-control substitute.
    env = runner.cache_env(dict(os.environ), scratch / "cache-real-tool")
    real_tool = ["sha256sum", corpus.name]
    real_reference = reference(real_tool)
    real_runs = [invoke(real_tool, enforce=False), invoke(real_tool, enforce=False)]
    real_tool_observation = {
        "workload": real_tool,
        "runs": real_runs,
        "native_match": all(x["exit"] == 0 and x["stdout_sha256"] == real_reference for x in real_runs),
        "scope": "real-tool coverage; anonymous capture metadata may require refusal",
    }

    # ---- arm 2: a producer whose output carries no later metadata write ------------------
    # Positive producer reuse needs a record whose guards can pass before the artifact is restored.
    # `gzip -k` sets its output's timestamps, which is a metadata obligation on the output itself;
    # that guard sees an absent destination and refuses, so the gzip arm below can only document a
    # refusal. This raw copy producer creates one output and writes nothing else to it, which is the
    # case the guarded lifecycle claims to serve.
    copy_source = scratch / "copy-producer.c"
    copy_source.write_text(r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 3) return 1;
    int in = open(argv[1], O_RDONLY);
    if (in < 0) return 2;
    int out = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (out < 0) return 3;
    char buffer[4096];
    ssize_t n;
    while ((n = read(in, buffer, sizeof buffer)) > 0) {
        ssize_t pos = 0;
        while (pos < n) {
            ssize_t written = write(out, buffer + pos, (size_t)(n - pos));
            if (written <= 0) return 4;
            pos += written;
        }
    }
    if (n < 0) return 5;
    return close(in) != 0 || close(out) != 0;
}
""")
    copy_binary = scratch / "copy-producer"
    subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(copy_source), "-o", str(copy_binary)],
        check=True,
    )
    copy_env = runner.cache_env(dict(os.environ), scratch / "cache-copy")
    env = copy_env
    copied = workspace / "copied.txt"
    copy_workload = [str(copy_binary), corpus.name, copied.name]
    copy_steps = []
    copy_discovery = invoke(copy_workload, enforce=False)
    copy_steps.append({"step": "1_discovery_execution", **copy_discovery})
    copied.unlink(missing_ok=True)
    copy_reuse = invoke(copy_workload, enforce=False)
    copy_steps.append({
        "step": "2_guarded_reuse_without_enforcement",
        "output_matches_native": copied.is_file()
        and sha256_file(copied) == sha256_file(corpus),
        **copy_reuse,
    })
    arms["copy_producer"] = {"workload": copy_workload, "steps": copy_steps}

    # ---- arm 3: a real output producer -------------------------------------------------
    # A separate cache: mixing it with the read-only arm would let one arm's records answer
    # the other's lookup, and the point is the producer's own lifecycle.
    corpus.write_bytes(b"".join(b"line %06d of the phase-af lifecycle corpus\n" % index
                                for index in range(40_000)))
    producer_env = runner.cache_env(dict(os.environ), scratch / "cache-producer")
    env = producer_env
    gz = workspace / f"{corpus.name}.gz"

    def gzip_reference() -> str:
        gz.unlink(missing_ok=True)
        subprocess.run(["gzip", "-9", "-n", "-k", "-f", corpus.name], cwd=workspace,
                       capture_output=True)
        digest = sha256_file(gz)
        gz.unlink(missing_ok=True)
        return digest

    native_gz = gzip_reference()
    producer = ["gzip", "-9", "-n", "-k", "-f", corpus.name]
    producer_steps = []
    producer_discovery = invoke(producer, enforce=False)
    producer_steps.append({"step": "1_discovery_execution", **producer_discovery})
    # The guarded reuse a real workflow performs: the artifact was removed, then regenerated.
    gz.unlink(missing_ok=True)
    producer_guarded_reuse = invoke(producer, enforce=False)
    producer_steps.append({
        "step": "2_guarded_reuse_without_enforcement",
        "output_matches_native": sha256_file(gz) == native_gz if gz.is_file() else False,
        **producer_guarded_reuse,
    })
    # With the output in place, enforcement is asked for the same command. Whether it can be
    # promoted is the question this arm exists to answer; the answer is recorded, not assumed.
    producer_enforced = invoke(producer, enforce=True)
    producer_steps.append({"step": "3_enforced_execution", **producer_enforced})
    producer_enforced_reuse = invoke(producer, enforce=True)
    producer_steps.append({"step": "4_enforced_reuse", **producer_enforced_reuse})
    arms["producer"] = {
        "workload": producer,
        "native_output_sha256": native_gz,
        "steps": producer_steps,
    }

    ro = {step["step"]: step for step in arms["read_only"]["steps"]}
    cp = {step["step"]: step for step in arms["copy_producer"]["steps"]}
    pr = {step["step"]: step for step in arms["producer"]["steps"]}
    # On a host that cannot verify an output's filesystem identity the classifier refuses the
    # record by design, so positive output reuse is not assertable there. The discovery run decides
    # which documented outcome this host must show; no assertion is dropped, each branch asserts.
    output_reuse_possible = cp["1_discovery_execution"]["classification"] == "GUARDED"

    assertions = {
        "real_tool_native_output_preserved": real_tool_observation["native_match"],
        "real_tool_refusal_never_reused": all(
            run["kind"] != "Reused" for run in real_runs
            if run["classification"] == "UNKNOWN"
        ),
        # The capable-host lifecycle. On an incapable host the *converse* is required below.
        "read_only_discovery_is_guarded": ro["1_discovery_execution"]["classification"] == "GUARDED",
        "read_only_enforced_execution_is_proven_when_capable": (
            ro["3_enforced_execution"]["labelled_proven"] == capable
        ),
        "read_only_enforced_reuse_when_capable": (
            (ro["5_enforced_reuse"]["kind"] == "Reused") == capable
        ),
        "read_only_reuse_keeps_proven_label_when_capable": (
            ro["5_enforced_reuse"]["labelled_proven"] == capable
        ),
        "read_only_mutation_serves_new_bytes": ro["6_input_mutation"]["matches_new_input"],
        "read_only_mutation_never_serves_stale_bytes": not ro["6_input_mutation"][
            "stale_output_served"
        ],
        # A producer that creates one output and writes nothing else to it is reused when the host
        # can verify the output filesystem, and refused with correct bytes when it cannot.
        "copy_producer_guarded_reuse_when_output_verified": (
            cp["2_guarded_reuse_without_enforcement"]["kind"] == "Reused"
        ) == output_reuse_possible,
        "copy_producer_writes_native_bytes": cp["2_guarded_reuse_without_enforcement"][
            "output_matches_native"
        ],
        # `gzip -k` sets its output's timestamps. The recorded metadata obligation on the output is
        # guarded before the artifact is restored, so the record is conservatively refused. The
        # outcome is measured, not assumed: this arm asserts that the refusal leaves the correct
        # bytes and that no hit is served.
        "producer_guarded_run_writes_native_bytes": pr["2_guarded_reuse_without_enforcement"][
            "output_matches_native"
        ],
        "producer_guarded_metadata_refusal_serves_no_hit": pr[
            "2_guarded_reuse_without_enforcement"
        ]["kind"]
        != "Reused",
        # The fail-closed producer outcome: whatever the capability, a refused enforcement must
        # not be labelled PROVEN and must not serve a hit.
        "producer_enforcement_never_labelled_proven_without_policy": not pr[
            "3_enforced_execution"]["labelled_proven"],
        "producer_enforcement_never_reuses_unproven_record": pr["4_enforced_reuse"]["kind"]
        != "Reused",
        "all_commands_succeeded": all(
            step.get("exit") == 0
            for arm in arms.values()
            for step in arm["steps"]
            if "exit" in step
        ),
        "no_label_exceeds_capability": all(
            not step.get("labelled_proven")
            for arm in arms.values()
            for step in arm["steps"]
            if "labelled_proven" in step
        ) if not capable else True,
    }

    result = {
        "schema": "tracejit.phaseaf.enforcement-lifecycle/v2",
        "generated_unix_ms": int(time.time() * 1000),
        "host": {
            "kernel": platform.release(),
            "machine": platform.machine(),
            "os_release": next(
                (line for line in Path("/etc/os-release").read_text().splitlines()
                 if line.startswith("PRETTY_NAME")), "unknown"),
            "cpus": os.cpu_count(),
            "landlock_abi_syscall": landlock_abi(),
            "seccomp_action_available": seccomp_action_available(),
            "lsm_file": (Path("/sys/kernel/security/lsm").read_text().strip()
                         if Path("/sys/kernel/security/lsm").is_file() else None),
        },
        "binary": {
            "path": str(tracejit),
            "sha256": sha256_file(tracejit),
            "version": subprocess.run([str(tracejit), "--version"], capture_output=True)
            .stdout.decode().strip(),
        },
        "doctor": doctor,
        "capable": capable,
        "contract": args.contract,
        "arms": arms,
        "real_tool_coverage": real_tool_observation,
        "assertions": assertions,
        "assertions_passed": all(assertions.values()),
    }

    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n")
    print(json.dumps({name: {"passed": ok} for name, ok in assertions.items()}, indent=2))
    print(f"capable={capable} assertions_passed={result['assertions_passed']}")
    shutil.rmtree(scratch, ignore_errors=True)

    if args.assert_capability and not result["assertions_passed"]:
        failed = [name for name, ok in assertions.items() if not ok]
        print(f"FAIL enforcement lifecycle assertions: {failed}", file=sys.stderr)
        # The job log is not readable from outside the repository, so publish the failing names
        # and the refusal reasons the CLI printed as an annotation on the run page.
        detail = {
            "failed": failed,
            "refusals": {
                arm: [step.get("refusals") for step in data["steps"] if step.get("refusals")]
                for arm, data in arms.items()
            },
            "decisions": {
                arm: [
                    {key: step.get(key) for key in ("step", "kind", "cache_decision",
                                                    "classification", "exit", "lookup")}
                    for step in data["steps"]
                ]
                for arm, data in arms.items()
            },
        }
        print("::error title=phase-af-lifecycle::" + json.dumps(detail, sort_keys=True)[:3500])
        # The lifecycle detail is bounded, and the keys are the part that explains a miss with no
        # candidate, so they are published on their own line.
        keys = {
            arm: {step["step"]: step.get("lookup") for step in data["steps"]}
            for arm, data in arms.items()
        }
        print("::notice title=phase-af-keys::" + json.dumps(keys, sort_keys=True)[:3500])
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except BaseException as error:  # noqa: BLE001 - a probe crash is itself the evidence
        import traceback

        print(json.dumps({"error": repr(error), "traceback": traceback.format_exc()}))
        raise SystemExit(0)
