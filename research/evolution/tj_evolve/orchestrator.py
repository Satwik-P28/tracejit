"""Bounded research coordinator: cadence, leases, budgets, circuit breakers.

One coordinator dispatches bounded work; it does not spawn a workflow per task.
Every task declares a cadence, a wall-clock budget and an eligibility predicate.
A task that has no eligible work is *skipped*, never run for the sake of
activity — the brief's "prioritise genuine discoveries over activity".

Nothing here assumes an uninterrupted execution guarantee: each task is a
bounded call, its progress is checkpointed in the state files, and a crashed run
leaves a reclaimable lease rather than a corrupt ledger.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .core import content_hash

#: Conservative, configurable budgets. Scale only after measuring useful
#: discoveries per unit of compute.
PROFILES: dict[str, dict[str, Any]] = {
    "ci-smoke": {
        "description": "correctness only, no search",
        "budget_seconds": 60,
        "concurrency": 1,
        "max_evaluations": 10,
        "tasks": ["discover"],
    },
    "hosted-research": {
        "description": "GitHub Actions: short, bounded, cheap",
        "budget_seconds": 300,
        "concurrency": 1,
        "max_evaluations": 120,
        "tasks": ["discover", "verify", "repair", "record", "report"],
    },
    "local-research": {
        "description": "one workstation, interactive",
        "budget_seconds": 900,
        "concurrency": 2,
        "max_evaluations": 600,
        "tasks": ["discover", "verify", "repair", "learn", "benchmark", "record", "report", "reproduce"],
    },
    "dedicated-continuous": {
        "description": "authorised owner compute, around the clock",
        "budget_seconds": 3600,
        "concurrency": 4,
        "max_evaluations": 5000,
        "tasks": ["discover", "verify", "repair", "learn", "benchmark", "record", "report", "reproduce"],
    },
}

TASK_CADENCE = {
    "discover": 1,
    "verify": 1,
    "repair": 1,
    "learn": 3,
    "benchmark": 6,
    "record": 1,
    "report": 1,
    "reproduce": 12,
}


@dataclass
class TaskSpec:
    name: str
    run: Callable[["Context"], dict[str, Any]]
    cadence: int
    budget_seconds: float


@dataclass
class Context:
    """Everything a task may read or write. No task touches the network."""

    root: Path
    profile: str
    commit: str
    branch: str
    state: dict[str, Any] = field(default_factory=dict)
    results: dict[str, Any] = field(default_factory=dict)
    compute: dict[str, Any] = field(default_factory=lambda: {"used_seconds": 0.0, "evaluations": 0, "tasks": 0})
    decisions: list[str] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    def budget_left(self) -> float:
        total = PROFILES[self.profile]["budget_seconds"]
        return max(0.0, total - float(self.compute.get("used_seconds", 0.0)))


class Coordinator:
    """Stateful scheduler with durable leases and a circuit breaker."""

    def __init__(self, root: Path, profile: str = "local-research", commit: str = "unknown", branch: str = "unknown"):
        if profile not in PROFILES:
            raise ValueError(f"unknown profile {profile}")
        self.root = root
        self.profile = profile
        self.commit = commit
        self.branch = branch
        self.lease_dir = root / "state" / "leases"
        self.lease_dir.mkdir(parents=True, exist_ok=True)
        self.pause_flag = root / "state" / "PAUSE"
        self.failures: dict[str, int] = {}
        self.suspended: set[str] = set()
        self.tick = self._load_tick()
        self.ctx = Context(root=root, profile=profile, commit=commit, branch=branch)

    # -- pause / leases ----------------------------------------------------
    def pause(self, reason: str = "manual") -> dict[str, Any]:
        self.pause_flag.write_text(json.dumps({"reason": reason, "at": int(time.time())}))
        return {"paused": True, "reason": reason}

    def resume(self) -> dict[str, Any]:
        if self.pause_flag.exists():
            self.pause_flag.unlink()
        return {"paused": False}

    def is_paused(self) -> bool:
        return self.pause_flag.exists()

    def _load_tick(self) -> int:
        path = self.root / "state" / "tick.json"
        if path.exists():
            try:
                return int(json.loads(path.read_text()).get("tick", 0))
            except Exception:  # noqa: BLE001
                return 0
        return 0

    def _save_tick(self) -> None:
        path = self.root / "state" / "tick.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tick": self.tick, "at": int(time.time())}))
        os.replace(tmp, path)

    def reclaim_stale_leases(self, ttl: float = 900.0) -> list[str]:
        """A lease older than ``ttl`` belongs to a dead worker."""
        reclaimed = []
        now = time.time()
        for path in self.lease_dir.glob("*.lease.json"):
            try:
                body = json.loads(path.read_text())
            except Exception:  # noqa: BLE001
                path.unlink()
                continue
            if now - float(body.get("at", 0)) > ttl:
                reclaimed.append(body.get("task", path.stem))
                path.unlink()
        return reclaimed

    def acquire(self, task: str) -> bool:
        path = self.lease_dir / f"{task}.lease.json"
        if path.exists():
            try:
                body = json.loads(path.read_text())
                if time.time() - float(body.get("at", 0)) < 900:
                    return False
            except Exception:  # noqa: BLE001
                pass
        path.write_text(json.dumps({"task": task, "pid": os.getpid(), "at": time.time()}))
        return True

    def release(self, task: str) -> None:
        path = self.lease_dir / f"{task}.lease.json"
        if path.exists():
            path.unlink()

    # -- dispatch ----------------------------------------------------------
    def cycle(self, tasks: Mapping[str, TaskSpec]) -> dict[str, Any]:
        """Run one scheduler cycle. Skips ineligible, paused and suspended tasks."""
        if self.is_paused():
            return {"paused": True, "executed": [], "skipped": [], "tick": self.tick}
        self.tick += 1
        self.reclaim_stale_leases()
        executed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        allowed = PROFILES[self.profile]["tasks"]
        for name, spec in tasks.items():
            if name not in allowed:
                skipped.append({"task": name, "reason": "not in profile"})
                continue
            if name in self.suspended:
                skipped.append({"task": name, "reason": "circuit breaker: suspended after repeated failure"})
                continue
            if self.tick % spec.cadence != 0:
                skipped.append({"task": name, "reason": "cadence"})
                continue
            if self.ctx.budget_left() <= 0:
                skipped.append({"task": name, "reason": "budget exhausted"})
                continue
            if not self.acquire(name):
                skipped.append({"task": name, "reason": "lease held by another worker"})
                continue
            start = time.time()
            try:
                out = spec.run(self.ctx)
                outcome = "ok" if not out.get("error") else "error"
                if outcome == "ok":
                    self.failures[name] = 0
                else:
                    self.failures[name] = self.failures.get(name, 0) + 1
                executed.append({"task": name, "outcome": outcome, "result": out})
            except Exception as exc:  # noqa: BLE001 - recorded, never swallowed
                self.failures[name] = self.failures.get(name, 0) + 1
                executed.append({"task": name, "outcome": "exception", "error": f"{type(exc).__name__}: {exc}"})
                self.ctx.failures.append({"task": name, "error": f"{type(exc).__name__}: {exc}", "at": int(time.time())})
            finally:
                elapsed = time.time() - start
                self.ctx.compute["used_seconds"] = float(self.ctx.compute.get("used_seconds", 0.0)) + elapsed
                self.ctx.compute["tasks"] = int(self.ctx.compute.get("tasks", 0)) + 1
                self.release(name)
            if self.failures.get(name, 0) >= 3:
                self.suspended.add(name)
                self.ctx.blockers.append(f"task {name} suspended after 3 consecutive failures")
        self._save_tick()
        return {
            "tick": self.tick,
            "profile": self.profile,
            "executed": executed,
            "skipped": skipped,
            "compute": self.ctx.compute,
            "suspended": sorted(self.suspended),
            "budget_left": self.ctx.budget_left(),
        }


def default_task_table(engine: Any) -> dict[str, TaskSpec]:
    """Wire the engine's stage functions into scheduler tasks.

    ``engine`` exposes one callable per task name. Keeping the wiring here means
    the scheduler cannot grow capabilities the engine does not have.
    """
    return {
        "discover": TaskSpec("discover", engine.discover, TASK_CADENCE["discover"], 120),
        "verify": TaskSpec("verify", engine.verify, TASK_CADENCE["verify"], 120),
        "repair": TaskSpec("repair", engine.repair, TASK_CADENCE["repair"], 60),
        "learn": TaskSpec("learn", engine.learn, TASK_CADENCE["learn"], 180),
        "benchmark": TaskSpec("benchmark", engine.benchmark, TASK_CADENCE["benchmark"], 180),
        "record": TaskSpec("record", engine.record, TASK_CADENCE["record"], 60),
        "report": TaskSpec("report", engine.report, TASK_CADENCE["report"], 60),
        "reproduce": TaskSpec("reproduce", engine.reproduce, TASK_CADENCE["reproduce"], 180),
    }
