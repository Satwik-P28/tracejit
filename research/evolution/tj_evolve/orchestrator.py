"""Bounded research coordinator: cadence, atomic leases, budgets, circuit breakers.

Phase 15's coordinator had five defects that made "continuous operation" a claim
rather than a property. Each is fixed here, and each fix is tested in
``tests/test_phase16.py``:

1. ``acquire`` was check-then-write, so two coordinators could both believe they
   held the same task. It is now an ``O_CREAT|O_EXCL`` create, which is atomic on
   every POSIX filesystem, and reclaim is an atomic ``rename`` so exactly one
   reclaimer can win a stale lease.
2. A lease had no owner, so a slow worker could release a fresh worker's lease.
   Leases now carry an owner token, a fencing counter and a heartbeat; release
   requires the token to match and a stale-owner release is refused *and recorded*.
3. The circuit breaker lived in memory, so a crash reset it and the next run
   retried a task that had already failed three times. It is now persisted in
   ``state/circuit_breaker.json`` with a cooldown and a half-open probe.
4. ``budget_seconds`` was a declared field, not a deadline. Tasks now run under a
   real ``SIGALRM`` deadline (when available) and elapsed time is measured with
   ``time.monotonic()``, which does not move when the wall clock does.
5. The budget was per-process. It is now cumulative across executions in
   ``state/compute_ledger.json``, and every skipped task is logged with its
   reason in ``state/skip_log.jsonl`` so a scheduler's inactivity is auditable.

Nothing here assumes an uninterrupted execution guarantee: each task is a bounded
call, progress is checkpointed in the state files, and a crashed run leaves a
reclaimable lease rather than a corrupt ledger.
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .core import content_hash

#: Conservative, configurable budgets. Scale only after measuring useful discoveries
#: per unit of compute. The three hosted profiles exist because Phase 15 excluded
#: learning, benchmarking and reproduction from the hosted profile entirely, which made
#: those tasks impossible to run in CI at all.
PROFILES: dict[str, dict[str, Any]] = {
    "ci-smoke": {
        "description": "correctness only, no search",
        "budget_seconds": 60,
        "concurrency": 1,
        "max_evaluations": 10,
        "tasks": ["discover"],
    },
    "hosted-discovery": {
        "description": "GitHub Actions: short bounded discovery batch",
        "budget_seconds": 240,
        "concurrency": 1,
        "max_evaluations": 150,
        "tasks": ["discover", "verify", "repair", "record"],
    },
    "hosted-learning": {
        "description": "GitHub Actions: learning stage inside a ~30 minute window",
        "budget_seconds": 1500,
        "concurrency": 1,
        "max_evaluations": 2000,
        "tasks": ["learn", "record"],
    },
    "hosted-synthesis": {
        "description": "GitHub Actions: scientific synthesis inside a ~3 hour window",
        "budget_seconds": 9000,
        "concurrency": 1,
        "max_evaluations": 2000,
        "tasks": ["report", "record", "reproduce", "benchmark"],
    },
    "hosted-research": {
        "description": "compatibility alias for the Phase 15 hosted profile",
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

LEASE_TTL = 900.0
HEARTBEAT_INTERVAL = 60.0
CIRCUIT_THRESHOLD = 3
CIRCUIT_COOLDOWN = 1800.0


class TaskTimeout(Exception):
    """Raised when a task exceeds its deadline."""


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
    compute: dict[str, Any] = field(
        default_factory=lambda: {"used_seconds": 0.0, "cpu_seconds": 0.0, "evaluations": 0, "tasks": 0}
    )
    decisions: list[str] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    def budget_left(self) -> float:
        total = PROFILES[self.profile]["budget_seconds"]
        return max(0.0, total - float(self.compute.get("used_seconds", 0.0)))


# --------------------------------------------------------------------------
# Durable, atomic helpers
# --------------------------------------------------------------------------


def _atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(payload)
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:  # noqa: BLE001 - a corrupt file must not stop the scheduler
        return default


class Deadline:
    """A real time limit for one task.

    ``SIGALRM`` is only available on the main thread of a POSIX process, so when it is
    unavailable the deadline degrades to an *after-the-fact* check and says so in
    ``enforced`` — pretending to interrupt a thread would be worse than admitting the
    limit is advisory.
    """

    def __init__(self, seconds: float):
        self.seconds = max(1.0, float(seconds))
        self.start = 0.0
        self.enforced = False
        self._previous: Any = None

    def __enter__(self) -> "Deadline":
        self.start = time.monotonic()
        usable = (
            hasattr(signal, "setitimer")
            and hasattr(signal, "SIGALRM")
            and threading.current_thread() is threading.main_thread()
        )
        if usable:
            def _raise(signum, frame):  # noqa: ANN001 - signal handler signature
                raise TaskTimeout(f"task exceeded {self.seconds:.0f}s")

            self._previous = signal.signal(signal.SIGALRM, _raise)
            signal.setitimer(signal.ITIMER_REAL, self.seconds)
            self.enforced = True
        return self

    def elapsed(self) -> float:
        return time.monotonic() - self.start

    def expired(self) -> bool:
        return self.elapsed() > self.seconds

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self.enforced:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, self._previous or signal.SIG_DFL)
        return False


@dataclass
class Lease:
    """A durable claim on one task, with a fencing counter and a heartbeat."""

    path: Path
    task: str
    owner: str
    fencing: int
    started_at: float
    ttl: float
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)
    released: bool = False

    @property
    def expires_at(self) -> float:
        return self.started_at + self.ttl

    def heartbeat(self) -> None:
        body = _read_json(self.path, {})
        if body.get("owner") != self.owner:
            # Another worker reclaimed this lease; a heartbeat from the old owner must
            # not resurrect it, and must not silently overwrite the new owner's file.
            return
        body["heartbeat_at"] = time.time()
        body["fencing"] = self.fencing
        _atomic_write(self.path, json.dumps(body, sort_keys=True))

    def start_heartbeat(self, interval: float = HEARTBEAT_INTERVAL) -> None:
        def loop() -> None:
            while not self._stop.wait(interval):
                try:
                    self.heartbeat()
                except Exception:  # noqa: BLE001 - a heartbeat failure is not fatal
                    return

        self._thread = threading.Thread(target=loop, name=f"lease-heartbeat-{self.task}", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


class LeaseManager:
    """Atomic acquisition, reclaimed exactly once, released only by the owner."""

    def __init__(self, directory: Path, ttl: float = LEASE_TTL):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl

    def _path(self, task: str) -> Path:
        return self.directory / f"{task}.lease.json"

    def _fencing(self, task: str) -> int:
        counter = self.directory / f"{task}.fencing"
        try:
            value = int(counter.read_text().strip() or "0")
        except Exception:  # noqa: BLE001
            value = 0
        value += 1
        _atomic_write(counter, str(value))
        return value

    def acquire(self, task: str, owner: str | None = None, ttl: float | None = None) -> Lease | None:
        """Atomically create the lease, or return ``None`` if a live one exists."""
        owner = owner or f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
        ttl = ttl or self.ttl
        path = self._path(task)
        payload = json.dumps(
            {
                "task": task,
                "owner": owner,
                "pid": os.getpid(),
                "fencing": self._fencing(task),
                "started_at": time.time(),
                "heartbeat_at": time.time(),
                "ttl": ttl,
            },
            sort_keys=True,
        )
        for _ in range(3):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                existing = _read_json(path, {})
                if not self._is_stale(existing):
                    return None
                if not self._reclaim(path):
                    # Someone else reclaimed it first, or it vanished: retry the create.
                    continue
                continue
            with os.fdopen(fd, "w") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            body = _read_json(path, {})
            return Lease(
                path=path,
                task=task,
                owner=owner,
                fencing=int(body.get("fencing", 0)) if body.get("owner") == owner else 0,
                started_at=float(body.get("started_at", time.time())),
                ttl=ttl,
            )
        return None

    def _is_stale(self, body: Mapping[str, Any]) -> bool:
        if not body:
            return True
        # ``at`` is the Phase 15 field name; a lease written before this rewrite must
        # still be judged stale by the same rule.
        heartbeat = float(body.get("heartbeat_at") or body.get("started_at") or body.get("at") or 0)
        ttl = float(body.get("ttl") or self.ttl)
        return (time.time() - heartbeat) > ttl

    def _reclaim(self, path: Path) -> bool:
        """Atomically move a stale lease aside. Exactly one caller can win the rename."""
        target = path.with_name(f".{path.name}.stale.{uuid.uuid4().hex}")
        try:
            os.rename(path, target)
        except FileNotFoundError:
            return False
        except OSError:
            return False
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        return True

    def release(self, lease: Lease) -> bool:
        """Release only with the matching owner token. A stale owner cannot release."""
        body = _read_json(lease.path, {})
        if body.get("owner") != lease.owner:
            lease.released = False
            return False
        try:
            lease.path.unlink()
        except FileNotFoundError:
            lease.released = False
            return False
        lease.released = True
        return True

    def reclaim_expired(self, ttl: float | None = None) -> list[str]:
        reclaimed: list[str] = []
        for path in sorted(self.directory.glob("*.lease.json")):
            body = _read_json(path, {})
            limit = ttl or float(body.get("ttl") or self.ttl)
            # ``at`` is the Phase 15 field name; a lease written before this rewrite
            # must still be judged stale by the same rule.
            heartbeat = float(body.get("heartbeat_at") or body.get("started_at") or body.get("at") or 0)
            if (time.time() - heartbeat) > limit and self._reclaim(path):
                reclaimed.append(str(body.get("task", path.stem)))
        return reclaimed

    def inspect(self) -> list[dict[str, Any]]:
        out = []
        for path in sorted(self.directory.glob("*.lease.json")):
            body = _read_json(path, {})
            body["stale"] = self._is_stale(body)
            out.append(body)
        return out


# --------------------------------------------------------------------------
# Persisted circuit breaker and cumulative budget
# --------------------------------------------------------------------------


class CircuitBreaker:
    """Open/half-open/closed, persisted so a crash cannot reset a failing task."""

    def __init__(self, path: Path, threshold: int = CIRCUIT_THRESHOLD, cooldown: float = CIRCUIT_COOLDOWN):
        self.path = path
        self.threshold = threshold
        self.cooldown = cooldown
        self.state: dict[str, dict[str, Any]] = _read_json(path, {}) or {}

    def _save(self) -> None:
        _atomic_write(self.path, json.dumps(self.state, sort_keys=True, indent=1))

    def allow(self, task: str) -> tuple[bool, str]:
        entry = self.state.get(task)
        if not entry:
            return True, "closed"
        if entry.get("failures", 0) < self.threshold:
            return True, "closed"
        opened = float(entry.get("opened_at", 0))
        if (time.time() - opened) < self.cooldown:
            return False, f"open until {time.strftime('%H:%M:%SZ', time.gmtime(opened + self.cooldown))}"
        return True, "half-open probe"

    def success(self, task: str) -> None:
        if task in self.state:
            self.state[task] = {"failures": 0, "opened_at": 0, "state": "closed"}
            self._save()

    def failure(self, task: str, error: str = "") -> None:
        entry = self.state.setdefault(task, {"failures": 0, "opened_at": 0, "state": "closed"})
        entry["failures"] = int(entry.get("failures", 0)) + 1
        entry["last_error"] = error
        if entry["failures"] >= self.threshold:
            entry["opened_at"] = time.time()
            entry["state"] = "open"
        self._save()


class BudgetLedger:
    """Cumulative compute accounting across executions.

    A per-process budget is not a budget: a scheduler that restarts every five minutes
    would never exhaust it. Totals are keyed by profile and persisted, and the daily
    window is explicit so a scheduled job cannot quietly spend a week's allowance.
    """

    def __init__(self, path: Path, daily_seconds: float | None = None, daily_evaluations: int | None = None):
        self.path = path
        self.daily_seconds = daily_seconds
        self.daily_evaluations = daily_evaluations
        self.data: dict[str, Any] = _read_json(path, {"profiles": {}, "days": {}}) or {"profiles": {}, "days": {}}
        self.data.setdefault("profiles", {})
        self.data.setdefault("days", {})

    @staticmethod
    def _today() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def remaining(self, profile: str) -> dict[str, float]:
        window = self.data["days"].setdefault(self._today(), {"used_seconds": 0.0, "evaluations": 0})
        limit = PROFILES[profile]["budget_seconds"]
        used = float(window.get("used_seconds", 0.0))
        return {
            "run_seconds": limit,
            "daily_remaining": max(0.0, (self.daily_seconds or limit * 4) - used),
            "daily_used": used,
            "evaluations_remaining": max(
                0.0, (self.daily_evaluations or PROFILES[profile]["max_evaluations"] * 4) - window.get("evaluations", 0)
            ),
        }

    def spend(
        self,
        profile: str,
        *,
        wall_seconds: float,
        cpu_seconds: float,
        evaluations: int,
        memory_peak_kb: int = 0,
        artifact_bytes: int = 0,
        retries: int = 0,
    ) -> dict[str, Any]:
        window = self.data["days"].setdefault(self._today(), {"used_seconds": 0.0, "evaluations": 0})
        window["used_seconds"] = float(window.get("used_seconds", 0.0)) + wall_seconds
        window["evaluations"] = int(window.get("evaluations", 0)) + int(evaluations)
        prof = self.data["profiles"].setdefault(
            profile,
            {"wall_seconds": 0.0, "cpu_seconds": 0.0, "evaluations": 0, "runs": 0, "memory_peak_kb": 0,
             "artifact_bytes": 0, "retries": 0},
        )
        prof["wall_seconds"] = float(prof.get("wall_seconds", 0.0)) + wall_seconds
        prof["cpu_seconds"] = float(prof.get("cpu_seconds", 0.0)) + cpu_seconds
        prof["evaluations"] = int(prof.get("evaluations", 0)) + int(evaluations)
        prof["runs"] = int(prof.get("runs", 0)) + 1
        prof["memory_peak_kb"] = max(int(prof.get("memory_peak_kb", 0)), int(memory_peak_kb))
        prof["artifact_bytes"] = int(prof.get("artifact_bytes", 0)) + int(artifact_bytes)
        prof["retries"] = int(prof.get("retries", 0)) + int(retries)
        self.data["updated_at"] = time.time()
        _atomic_write(self.path, json.dumps(self.data, sort_keys=True, indent=1))
        return window

    def exhausted(self, profile: str) -> tuple[bool, str]:
        rem = self.remaining(profile)
        if rem["daily_remaining"] <= 0:
            return True, "daily compute budget exhausted"
        if rem["evaluations_remaining"] <= 0:
            return True, "daily evaluation budget exhausted"
        return False, ""


# --------------------------------------------------------------------------
# Coordinator
# --------------------------------------------------------------------------


class Coordinator:
    """Stateful scheduler with durable leases, a persisted breaker and a real budget."""

    def __init__(
        self,
        root: Path,
        profile: str = "local-research",
        commit: str = "unknown",
        branch: str = "unknown",
        daily_seconds: float | None = None,
        daily_evaluations: int | None = None,
    ):
        if profile not in PROFILES:
            raise ValueError(f"unknown profile {profile}")
        self.root = root
        self.profile = profile
        self.commit = commit
        self.branch = branch
        self.lease_dir = root / "state" / "leases"
        self.leases = LeaseManager(self.lease_dir)
        self.pause_flag = root / "state" / "PAUSE"
        self.breaker = CircuitBreaker(root / "state" / "circuit_breaker.json")
        self.ledger = BudgetLedger(root / "state" / "compute_ledger.json", daily_seconds, daily_evaluations)
        self.skip_log = root / "state" / "skip_log.jsonl"
        self.tick = self._load_tick()
        self.ctx = Context(root=root, profile=profile, commit=commit, branch=branch)
        self.owner = f"{os.getpid()}-{uuid.uuid4().hex[:12]}"

    # -- pause / tick ------------------------------------------------------
    def pause(self, reason: str = "manual") -> dict[str, Any]:
        _atomic_write(self.pause_flag, json.dumps({"reason": reason, "at": int(time.time())}))
        return {"paused": True, "reason": reason}

    def resume(self) -> dict[str, Any]:
        if self.pause_flag.exists():
            self.pause_flag.unlink()
        return {"paused": False}

    def is_paused(self) -> bool:
        return self.pause_flag.exists()

    def _load_tick(self) -> int:
        return int(_read_json(self.root / "state" / "tick.json", {}).get("tick", 0))

    def _save_tick(self) -> None:
        _atomic_write(self.root / "state" / "tick.json", json.dumps({"tick": self.tick, "at": int(time.time())}))

    # -- leases (compatibility wrappers) -----------------------------------
    def acquire(self, task: str) -> bool:
        """Phase 15 signature. Prefer ``leases.acquire`` when the lease is needed."""
        lease = self.leases.acquire(task, owner=self.owner)
        return lease is not None

    def release(self, task: str) -> bool:
        path = self.leases._path(task)
        body = _read_json(path, {})
        if body.get("owner") != self.owner:
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def reclaim_stale_leases(self, ttl: float = LEASE_TTL) -> list[str]:
        return self.leases.reclaim_expired(ttl=ttl)

    # -- dispatch ----------------------------------------------------------
    def _skip(self, task: str, reason: str) -> None:
        """Record every skip, because unexplained inactivity is indistinguishable from failure."""
        try:
            with self.skip_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"tick": self.tick, "task": task, "reason": reason, "at": time.time()}) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def cycle(self, tasks: Mapping[str, TaskSpec]) -> dict[str, Any]:
        """Run one scheduler cycle. Skips ineligible, paused, open-breaker and over-budget tasks."""
        if self.is_paused():
            for name in tasks:
                self._skip(name, "laboratory paused")
            return {"paused": True, "executed": [], "skipped": [], "suspended": [], "tick": self.tick}
        self.tick += 1
        self.leases.reclaim_expired()
        executed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        suspended: list[str] = []
        allowed = PROFILES[self.profile]["tasks"]
        for name, spec in tasks.items():
            def skip(reason: str) -> None:
                skipped.append({"task": name, "reason": reason})
                self._skip(name, reason)

            if name not in allowed:
                skip("not in profile")
                continue
            ok, breaker_state = self.breaker.allow(name)
            if not ok:
                suspended.append(name)
                skip(f"circuit breaker: {breaker_state}")
                continue
            if self.tick % spec.cadence != 0:
                skip("cadence")
                continue
            exhausted, why = self.ledger.exhausted(self.profile)
            if exhausted:
                skip(why)
                continue
            if self.ctx.budget_left() <= 0:
                skip("run budget exhausted")
                continue
            lease = self.leases.acquire(name, owner=self.owner)
            if lease is None:
                skip("lease held by another worker")
                continue
            lease.start_heartbeat(min(HEARTBEAT_INTERVAL, spec.budget_seconds / 3))
            wall0 = time.monotonic()
            cpu0 = time.process_time()
            evaluations = 0
            try:
                with Deadline(spec.budget_seconds) as deadline:
                    out = spec.run(self.ctx) or {}
                elapsed = time.monotonic() - wall0
                if out.get("error"):
                    self.breaker.failure(name, str(out.get("error")))
                    executed.append({"task": name, "outcome": "error", "result": out})
                elif deadline.expired() and deadline.enforced is False:
                    # Advisory mode: the task overran and we only learn now.
                    self.breaker.failure(name, "overran an unenforced deadline")
                    executed.append({"task": name, "outcome": "timeout-advisory", "result": out, "elapsed": elapsed})
                else:
                    self.breaker.success(name)
                    executed.append({"task": name, "outcome": "ok", "result": out, "deadline_enforced": deadline.enforced})
                evaluations = int(out.get("evaluations", 0) or 0)
            except TaskTimeout as exc:
                self.breaker.failure(name, str(exc))
                executed.append({"task": name, "outcome": "timeout", "error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - recorded, never swallowed
                self.breaker.failure(name, f"{type(exc).__name__}: {exc}")
                executed.append({"task": name, "outcome": "exception", "error": f"{type(exc).__name__}: {exc}"})
                self.ctx.failures.append(
                    {"task": name, "error": f"{type(exc).__name__}: {exc}", "at": int(time.time())}
                )
            finally:
                wall = time.monotonic() - wall0
                cpu = time.process_time() - cpu0
                self.ctx.compute["used_seconds"] = float(self.ctx.compute.get("used_seconds", 0.0)) + wall
                self.ctx.compute["cpu_seconds"] = float(self.ctx.compute.get("cpu_seconds", 0.0)) + cpu
                self.ctx.compute["evaluations"] = int(self.ctx.compute.get("evaluations", 0)) + evaluations
                self.ctx.compute["tasks"] = int(self.ctx.compute.get("tasks", 0)) + 1
                self.ledger.spend(
                    self.profile,
                    wall_seconds=wall,
                    cpu_seconds=cpu,
                    evaluations=evaluations,
                    memory_peak_kb=_peak_rss_kb(),
                )
                if not self.leases.release(lease):
                    executed.append({"task": name, "outcome": "lease-lost", "note": "another worker reclaimed this task"})
                lease.close()
        self._save_tick()
        return {
            "tick": self.tick,
            "profile": self.profile,
            "executed": executed,
            "skipped": skipped,
            "suspended": suspended,
            "compute": self.ctx.compute,
            "budget_left": self.ctx.budget_left(),
            "circuit_breaker": dict(self.breaker.state),
            "ledger": self.ledger.remaining(self.profile),
            "owner": self.owner,
        }


def _peak_rss_kb() -> int:
    try:
        import resource

        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except Exception:  # noqa: BLE001
        return 0


def default_task_table(engine: Any) -> dict[str, TaskSpec]:
    """Wire the engine's stage functions into scheduler tasks.

    ``engine`` exposes one callable per task name. Keeping the wiring here means the
    scheduler cannot grow capabilities the engine does not have.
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
