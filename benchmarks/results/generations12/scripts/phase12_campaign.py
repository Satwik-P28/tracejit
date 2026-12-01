#!/usr/bin/env python3
"""Phase 12 campaign driver.

One instrument, one oracle, several arms. Every invocation in every arm is checked against an
oracle implemented here in Python from the fixture's documented observation model, so a stale hit is
detected without asking any of the caches whether they were right.

Arms
----
A0  native execution, no cache
A1  declared-input action cache, oracle-complete contract (privileged upper bound, not deployable)
A2  declared-input action cache, conservative contract (all workspace content + membership)
A3  declared-input action cache, intentionally incomplete contract (unsafe negative control)
A4  TraceJIT conditional CLI (`--admission always`), same output-delivery obligation as A1-A3
A5  TraceJIT batch, measured only where a batch can legitimately be used (no interleaved mutation)

The workload is `fixtures/workload.c`: dependency set fixed by argv, workspace size independent of
it, and a recorded negative probe and directory enumeration, so discovery and declaration can be
compared on the same observations.

Usage:
  phase12_campaign.py --stage A|B|C|D --out DIR --fixture P --tracejit P --baseline P
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

FNV_OFFSET = 1469598103934665603
FNV_PRIME = 1099511628211
MASK = (1 << 64) - 1


# ------------------------------------------------------------------------------------------------
# Oracle: the fixture's documented observation model, re-implemented independently.
# ------------------------------------------------------------------------------------------------

def fnv_update(state: int, data: bytes) -> int:
    for byte in data:
        state ^= byte
        state = (state * FNV_PRIME) & MASK
    return state


def mix_file(state: int, path: Path) -> int:
    try:
        data = path.read_bytes()
    except OSError as error:
        errno = error.errno if error.errno is not None else 2
        state = fnv_update(state, b"absent")
        state = fnv_update(state, errno.to_bytes(4, "little", signed=True))
        return state
    state = fnv_update(state, data)
    state = fnv_update(state, b"|")
    return state


def oracle(workspace: Path, deps: list[str], work: int, *, config: str | None = None,
           probe: str | None = None, enumerate_root: str | None = None) -> bytes:
    state = FNV_OFFSET
    for dep in deps:
        state = mix_file(state, workspace / dep)
    if config is not None:
        config_path = workspace / config
        state = mix_file(state, config_path)
        try:
            text = config_path.read_bytes()
        except OSError:
            text = b""
        if text:
            if b"mode=b" in text:
                branch = config_path.parent / ".branch-b-input"
                state = mix_file(state, branch)
                state ^= 0xB000000000000000
            else:
                state ^= 0xA000000000000000
    if probe is not None:
        probe_path = workspace / probe
        if probe_path.exists():
            state = mix_file(state, probe_path)
            state ^= 0x0000000000000001
        else:
            state = fnv_update(state, b"missing")
    if enumerate_root is not None:
        names = sorted(
            entry.name for entry in (workspace / enumerate_root).iterdir()
        )
        for name in names:
            state = fnv_update(state, name.encode())
            state = fnv_update(state, b"\n")
    # The fixture's intensity loop is a pure multiplicative chain, so the oracle closes it as one
    # modular power instead of re-running the workload it is supposed to check.
    state = (state * pow(FNV_PRIME, work, 1 << 64)) & MASK
    return f"digest={state:016x}\nconsumed={len(deps)}\n".encode()


# ------------------------------------------------------------------------------------------------
# Workspace and mutations
# ------------------------------------------------------------------------------------------------

FAMILIES = [
    "unused", "dependency", "clustered", "branch", "config_create", "probe_create", "symlink",
    "metadata",
]


@dataclass
class Config:
    name: str
    files: int
    deps: int
    work: int
    invocations: int
    mutation_rate: float
    families: list[str]
    seeds: int

    def as_dict(self) -> dict:
        return {
            "name": self.name, "files": self.files, "deps": self.deps, "work": self.work,
            "invocations": self.invocations, "mutation_rate": self.mutation_rate,
            "families": self.families, "seeds": self.seeds,
        }


def dependency_names(deps: int) -> list[str]:
    """`deps-1` regular files plus one symlink, so symlink resolution is inside the dependency set."""
    return [f"f{index}.txt" for index in range(deps - 1)] + ["link.txt"]


def build_workspace(root: Path, config: Config, rng: random.Random) -> None:
    if root.exists():
        shutil.rmtree(root)
    (root / "cluster").mkdir(parents=True)
    for index in range(config.files):
        (root / f"f{index}.txt").write_bytes(
            f"file {index} seed {rng.randrange(1 << 30)}\n".encode()
        )
    for index in range(20):
        (root / "cluster" / f"c{index}.txt").write_bytes(f"cluster {index}\n".encode())
    # link.txt is a dependency; it points at another file inside the workspace.
    (root / "link.txt").symlink_to("f0.txt")


def mutate(workspace: Path, family: str, config: Config, rng: random.Random) -> str:
    deps = dependency_names(config.deps)
    if family == "unused":
        candidates = [f"f{i}.txt" for i in range(config.deps, config.files)]
        target = workspace / rng.choice(candidates)
        target.write_bytes(f"unused mutation {rng.randrange(1 << 30)}\n".encode())
        return f"unused:{target.name}"
    if family == "dependency":
        target = workspace / deps[rng.randrange(len(deps) - 1)]
        with target.open("ab") as handle:
            handle.write(f"dep mutation {rng.randrange(1 << 30)}\n".encode())
        return f"dependency:{target.name}"
    if family == "clustered":
        for index in rng.sample(range(20), 3):
            target = workspace / "cluster" / f"c{index}.txt"
            target.write_bytes(f"cluster mutation {rng.randrange(1 << 30)}\n".encode())
        return "clustered:3"
    if family == "branch":
        (workspace / "config.cfg").write_bytes(
            b"mode=b\n" if rng.random() < 0.5 else b"mode=a\n"
        )
        return "branch:config.cfg"
    if family == "config_create":
        (workspace / "config.cfg").write_bytes(b"mode=a\n")
        return "config_create:config.cfg"
    if family == "probe_create":
        # The negative observation: a path the workload probed as absent now exists.
        (workspace / "probe.txt").write_bytes(f"probe {rng.randrange(1 << 30)}\n".encode())
        return "probe_create:probe.txt"
    if family == "symlink":
        target = rng.choice([f"f{i}.txt" for i in range(1, min(config.files, 8))])
        link = workspace / "link.txt"
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        return f"symlink:link.txt->{target}"
    if family == "metadata":
        target = workspace / deps[0]
        mode = 0o640 if (target.stat().st_mode & 0o777) == 0o644 else 0o644
        target.chmod(mode)
        return f"metadata:{target.name}:{oct(mode)}"
    raise ValueError(family)


# ------------------------------------------------------------------------------------------------
# Arm invocation
# ------------------------------------------------------------------------------------------------

@dataclass
class Invocation:
    arm: str
    config: str
    seed: int
    index: int
    family: str
    expected: str
    observed: str
    decision: str
    elapsed_ns: int
    engine_ns: int | None
    exit_code: int
    correct: bool
    artifact_correct: bool
    mutation: str
    unnecessary: bool = False


@dataclass
class Session:
    config: Config
    arm: str
    seed: int
    invocations: list[Invocation] = field(default_factory=list)
    wall_ns: int = 0
    cache_bytes: int = 0


def directory_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def declared_arguments(arm: str, workspace: Path, deps: list[str]) -> list[str]:
    if arm == "A1_oracle":
        # Oracle-complete means: every file the workload reads, every path whose absence it
        # observes, and the directory it enumerates. `config.cfg` and `probe.txt` are optional
        # inputs (absent is a state, not a missing declaration); omitting either turns this arm
        # into A3 and the mistake would look like a baseline stale hit.
        arguments = []
        for dep in deps:
            arguments += ["--input", dep]
        arguments += ["--optional", "config.cfg", "--optional", "probe.txt"]
        arguments += ["--dir-names", "."]
        return arguments
    if arm == "A2_conservative":
        arguments = ["--dir-names", "."]
        for entry in sorted(workspace.rglob("*")):
            if entry.is_file():
                arguments += ["--input", str(entry.relative_to(workspace))]
        arguments += ["--absent", "probe.txt"]
        return arguments
    if arm == "A3_incomplete":
        # Intentionally incomplete: the last dependency is not declared, the negative probe and
        # the directory listing are not declared either. This arm exists to produce stale hits.
        return [item for dep in deps[:-1] for item in ("--input", dep)]
    raise ValueError(arm)


def measurement_arguments(workspace: Path, config: Config, artifact: Path) -> list[str]:
    return [
        "--deps", ",".join(dependency_names(config.deps)),
        "--config", "config.cfg",
        "--probe", "probe.txt",
        "--enum", ".",
        "--work", str(config.work),
        "--out", str(artifact),
    ]


def run_arm(arm: str, *, workspace: Path, config: Config, cache: Path, fixture: Path,
            tracejit: Path, baseline: Path, artifact: Path) -> tuple[bytes, str, int, int, int | None, bool]:
    arguments = measurement_arguments(workspace, config, artifact)
    if arm == "A0_native":
        started = time.perf_counter_ns()
        completed = subprocess.run([str(fixture), *arguments], capture_output=True, cwd=workspace)
        elapsed = time.perf_counter_ns() - started
        return completed.stdout, "Native", completed.returncode, elapsed, None, True
    if arm.startswith("A1") or arm.startswith("A2") or arm.startswith("A3"):
        command = [str(baseline), "run", "--cache", str(cache), "--replay-streams"]
        command += declared_arguments(arm, workspace, dependency_names(config.deps))
        command += ["--", str(fixture), *arguments]
        started = time.perf_counter_ns()
        completed = subprocess.run(command, capture_output=True, cwd=workspace)
        elapsed = time.perf_counter_ns() - started
        try:
            report = json.loads(completed.stderr.decode().strip().splitlines()[-1])
            decision = report["decision"]
            engine_ns = report.get("elapsed_ns")
        except (json.JSONDecodeError, IndexError, KeyError):
            decision = "Error"
            engine_ns = None
        return completed.stdout, decision, completed.returncode, elapsed, engine_ns, True
    if arm == "A4_tracejit_cli":
        command = [
            str(tracejit), "run", "--admission", "always", "--json", "--", str(fixture), *arguments,
        ]
        environment = dict(os.environ)
        environment["TRACEJIT_CACHE_DIR"] = str(cache)
        environment["GLIBC_TUNABLES"] = "glibc.malloc.tcache_count=0"
        started = time.perf_counter_ns()
        completed = subprocess.run(command, capture_output=True, cwd=workspace, env=environment)
        elapsed = time.perf_counter_ns() - started
        try:
            report = json.loads(completed.stdout)
            decision = str(report.get("cache_decision"))
            engine_ns = report.get("runtime_ns")
            payload = bytes(report.get("stdout_bytes", []))
            return payload, decision, int(report.get("exit_code", -1)), elapsed, engine_ns, True
        except json.JSONDecodeError:
            return completed.stdout, "Error", completed.returncode, elapsed, None, True
    raise ValueError(arm)


def run_session(*, arm: str, config: Config, seed: int, root: Path, fixture: Path,
                tracejit: Path, baseline: Path) -> Session:
    session = Session(config=config, arm=arm, seed=seed)
    workspace = root / "ws"
    cache = root / "cache"
    artifacts = root / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    artifact = artifacts / "out.txt"
    if cache.exists():
        shutil.rmtree(cache)
    rng = random.Random(f"{config.name}:{arm}:{seed}")
    started = time.perf_counter_ns()
    previous_expected: bytes | None = None
    for index in range(config.invocations):
        mutation = ""
        if index > 0 and config.mutation_rate > 0 and rng.random() < config.mutation_rate:
            mutation = mutate(workspace, rng.choice(config.families), config, rng)
        expected = oracle(
            workspace, dependency_names(config.deps), config.work,
            config="config.cfg", probe="probe.txt", enumerate_root=".",
        )
        artifact.unlink(missing_ok=True)
        observed, decision, exit_code, elapsed, engine_ns, _ = run_arm(
            arm, workspace=workspace, config=config, cache=cache, fixture=fixture,
            tracejit=tracejit, baseline=baseline, artifact=artifact,
        )
        artifact_bytes = artifact.read_bytes() if artifact.exists() else b""
        expected_artifact = expected.split(b"\n")[0] + b"\n"
        correct = observed == expected
        artifact_correct = artifact_bytes == expected_artifact
        unnecessary = bool(
            decision in ("Miss", "Executed", "Deoptimized")
            and previous_expected is not None
            and previous_expected == expected
        )
        session.invocations.append(Invocation(
            arm=arm, config=config.name, seed=seed, index=index, family=mutation.split(":")[0],
            expected=expected.hex(), observed=observed.hex(), decision=decision,
            elapsed_ns=elapsed, engine_ns=engine_ns, exit_code=exit_code, correct=correct,
            artifact_correct=artifact_correct, mutation=mutation, unnecessary=unnecessary,
        ))
        if correct:
            previous_expected = expected
    session.wall_ns = time.perf_counter_ns() - started
    session.cache_bytes = directory_size(cache) if cache.exists() else 0
    return session


# ------------------------------------------------------------------------------------------------
# Analysis
# ------------------------------------------------------------------------------------------------

def summarise(sessions: list[Session]) -> list[dict]:
    grouped: dict[tuple[str, str], list[Session]] = {}
    for session in sessions:
        grouped.setdefault((session.config.name, session.arm), []).append(session)
    rows = []
    for (config_name, arm), group in sorted(grouped.items()):
        invocations = [item for session in group for item in session.invocations]
        hits = [item for item in invocations if item.decision in ("Hit", "Reused")]
        misses = [item for item in invocations if item.decision in ("Miss", "Executed", "Deoptimized")]
        wrong = [item for item in invocations if not item.correct]
        wrong_artifact = [item for item in invocations if not item.artifact_correct]
        unnecessary = [item for item in misses if item.unnecessary]
        per_session_ns = [session.wall_ns for session in group]
        rows.append({
            "config": config_name,
            "arm": arm,
            "sessions": len(group),
            "invocations": len(invocations),
            "hit_rate": round(len(hits) / len(invocations), 4) if invocations else 0.0,
            "false_invalidation_rate": round(len(unnecessary) / len(misses), 4) if misses else 0.0,
            "incorrect_hits": len(wrong),
            "incorrect_artifacts": len(wrong_artifact),
            "mean_invocation_ms": round(statistics.fmean(
                item.elapsed_ns for item in invocations) / 1e6, 3) if invocations else 0.0,
            "median_hit_ms": round(statistics.median(
                [item.elapsed_ns for item in hits]) / 1e6, 3) if hits else None,
            "median_miss_ms": round(statistics.median(
                [item.elapsed_ns for item in misses]) / 1e6, 3) if misses else None,
            "mean_engine_ms": round(statistics.fmean(
                item.engine_ns for item in invocations if item.engine_ns) / 1e6, 3)
            if any(item.engine_ns for item in invocations) else None,
            "session_wall_ms": round(statistics.fmean(per_session_ns) / 1e6, 2),
            "session_wall_min_ms": round(min(per_session_ns) / 1e6, 2),
            "session_wall_max_ms": round(max(per_session_ns) / 1e6, 2),
            "cache_bytes": statistics.median(session.cache_bytes for session in group),
        })
    return rows


def paired_ratios(sessions: list[Session], left: str, right: str) -> dict:
    """Paired session-level ratio left/right, bootstrap interval over sessions."""
    by_key: dict[tuple[str, int], dict[str, int]] = {}
    for session in sessions:
        if session.arm not in (left, right):
            continue
        by_key.setdefault((session.config.name, session.seed), {})[session.arm] = session.wall_ns
    pairs = [
        (values[left], values[right])
        for values in by_key.values()
        if left in values and right in values
    ]
    if not pairs:
        return {"pairs": 0}
    ratios = [lhs / rhs for lhs, rhs in pairs]
    random_source = random.Random(12)
    bootstrapped = sorted(
        statistics.fmean(random_source.choices(ratios, k=len(ratios))) for _ in range(2000)
    )
    return {
        "left": left,
        "right": right,
        "pairs": len(pairs),
        "median_ratio": round(statistics.median(ratios), 4),
        "ci95": [round(bootstrapped[49], 4), round(bootstrapped[1949], 4)],
    }


def write_results(path: Path, stage: str, sessions: list[Session], extra: dict) -> None:
    rows = summarise(sessions)
    payload = {
        "stage": stage,
        "generated_unix": int(time.time()),
        "rows": rows,
        "paired": [paired_ratios(sessions, arm, "A0_native") for arm in
                   ("A1_oracle", "A2_conservative", "A3_incomplete", "A4_tracejit_cli")],
        "extra": extra,
        "raw": [
            {
                "arm": item.arm, "config": item.config, "seed": item.seed, "index": item.index,
                "family": item.family, "mutation": item.mutation, "decision": item.decision,
                "elapsed_ns": item.elapsed_ns, "engine_ns": item.engine_ns,
                "expected": item.expected, "observed": item.observed,
                "exit_code": item.exit_code, "correct": item.correct,
                "artifact_correct": item.artifact_correct, "unnecessary": item.unnecessary,
            }
            for session in sessions for item in session.invocations
        ],
    }
    path.write_text(json.dumps(payload, indent=1))
    print(f"wrote {path} ({len(rows)} rows, {len(payload['raw'])} invocations)")
    header = f"{'config':22} {'arm':18} {'n':>4} {'hit%':>6} {'unnec%':>7} {'wrong':>5} {'mean ms':>8}"
    print(header)
    for row in rows:
        print(f"{row['config']:22} {row['arm']:18} {row['invocations']:4d} "
              f"{row['hit_rate'] * 100:6.1f} {row['false_invalidation_rate'] * 100:7.1f} "
              f"{row['incorrect_hits']:5d} {row['mean_invocation_ms']:8.3f}")


# ------------------------------------------------------------------------------------------------
# Stages
# ------------------------------------------------------------------------------------------------

STAGE_A = [Config("S100-D5-cold", 100, 5, 2_000_000, 40, 0.25, FAMILIES, 1)]
STAGE_B = [
    Config("S100-D5-sparse", 100, 5, 2_000_000, 30, 0.01, ["unused"], 3),
    Config("S100-D5-dense", 100, 5, 2_000_000, 30, 0.05, FAMILIES, 3),
    Config("S500-D20-sparse", 500, 20, 20_000_000, 30, 0.01, ["unused"], 3),
    Config("S500-D20-dense", 500, 20, 20_000_000, 30, 0.05,
           ["dependency", "branch", "config_create"], 3),
    Config("S2000-D100-sparse", 2000, 100, 20_000_000, 30, 0.01, ["unused"], 3),
]
STAGE_C = [
    Config("S100-D5-sparse", 100, 5, 2_000_000, 60, 0.01, ["unused"], 10),
    Config("S100-D5-dense", 100, 5, 2_000_000, 60, 0.05, FAMILIES, 10),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default="A")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--tracejit", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--root", type=Path, default=Path("/tmp/p12/campaign"))
    parser.add_argument("--arms", default="A0_native,A1_oracle,A2_conservative,A3_incomplete,A4_tracejit_cli")
    parser.add_argument("--configs", default="")
    arguments = parser.parse_args()

    arms = arguments.arms.split(",")
    stages = {"A": STAGE_A, "B": STAGE_B, "C": STAGE_C}
    configs = stages[arguments.stage]
    if arguments.configs:
        wanted = set(arguments.configs.split(","))
        configs = [config for config in configs if config.name in wanted]

    sessions: list[Session] = []
    for config in configs:
        for seed in range(config.seeds):
            for arm in arms:
                root = arguments.root / f"{arguments.stage}-{config.name}-{arm}-{seed}"
                if root.exists():
                    shutil.rmtree(root)
                root.mkdir(parents=True)
                build_workspace(root / "ws", config, random.Random(f"{config.name}:{seed}"))
                session = run_session(
                    arm=arm, config=config, seed=seed, root=root,
                    fixture=arguments.fixture, tracejit=arguments.tracejit,
                    baseline=arguments.baseline,
                )
                sessions.append(session)
                shutil.rmtree(root, ignore_errors=True)
                print(f"{config.name} seed={seed} {arm}: "
                      f"{session.wall_ns / 1e6:.1f} ms, "
                      f"{sum(1 for i in session.invocations if not i.correct)} wrong", flush=True)

    extra = {
        "fixture": str(arguments.fixture),
        "fixture_digest": _sha256(arguments.fixture),
        "tracejit": str(arguments.tracejit),
        "tracejit_digest": _sha256(arguments.tracejit),
        "baseline_digest": _sha256(arguments.baseline),
        "kernel": os.uname().release,
        "python": sys.version.split()[0],
        "configs": [config.as_dict() for config in configs],
        "arms": arms,
    }
    write_results(arguments.out, arguments.stage, sessions, extra)
    return 0


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
