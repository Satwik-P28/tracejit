"""Frozen measurement runner skeleton for TJ-E001 revision 1.2.0.

The parameters below are registered before execution and cannot be changed by
the caller after results are seen. This revision never executes a workload:
`execute_workload` raises NotImplementedError until independent clearance.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

TRIALS = 10
GUARD_PROFILE_TRIALS = 32
RANDOMISATION_SEED = 20261209
ARMS: Tuple[str, ...] = ("native", "tracejit")
ORDERING = (
    "paired: for each (workload, N, trial) the two arm orders are drawn by a "
    "SHA-256-seeded shuffle from RANDOMISATION_SEED, workload id, N and trial"
)
PER_INVOCATION_TIMEOUT_S = 300
PER_SEQUENCE_TIMEOUT_S = 3600
TOTAL_RUN_TIMEOUT_S = 86400
MAX_RETRIES = 1
RETRY_POLICY = "one retry of a failed invocation; every failed attempt is retained"
CACHE_STATE = "fresh empty cache root per arm and per trial; no shared records"
ARM_ISOLATION = "separate TMPDIR, cache root and sandbox copy per arm and trial"
ESTIMATOR = (
    "paired cumulative cost per (workload, N); population S_net is the ratio of "
    "total baseline cost to total observed cost; uncertainty by paired bootstrap "
    "over workloads with 10000 resamples, 95% percentile interval"
)
BOOTSTRAP_RESAMPLES = 10000
CLEARANCE_FLAG = "E001_PILOT_CLEARED"
REQUIRED_CLEARANCE_TOKEN = "tj-e001:v1.2.0:pilot-cleared"
CLEARANCE_STATES = ("pilot_only", "full")


class ClearanceError(RuntimeError):
    """Workload execution was attempted without the registered clearance."""


class InvalidSchedule(ValueError):
    pass


@dataclass(frozen=True)
class TrialPlan:
    workload_id: str
    n: int
    trial: int
    arms: Tuple[str, ...]


def validate_clearance(token: Optional[str]) -> None:
    if token is None:
        raise ClearanceError("no clearance token: workload execution is not authorised")
    if token != REQUIRED_CLEARANCE_TOKEN:
        raise ClearanceError("clearance token does not match the registered value")


def _arm_order(workload_id: str, n: int, trial: int) -> Tuple[str, ...]:
    seed = "%d:%s:%d:%d" % (RANDOMISATION_SEED, workload_id, n, trial)
    digest = hashlib.sha256(seed.encode()).digest()
    rng = random.Random(int.from_bytes(digest, "big"))
    arms = list(ARMS)
    rng.shuffle(arms)
    return tuple(arms)


def plan(
    workload_ids: Iterable[str],
    repetitions: Sequence[int],
    *,
    guard_profile_ids: Iterable[str] = (),
) -> List[TrialPlan]:
    """Frozen, deterministic schedule. Same inputs give the same schedule."""
    ids = list(workload_ids)
    if len(set(ids)) != len(ids):
        raise InvalidSchedule("duplicate workload id")
    guard = set(guard_profile_ids)
    if not guard <= set(ids):
        raise InvalidSchedule("guard-profile id is not in the workload set")
    schedule: List[TrialPlan] = []
    for workload_id in ids:
        trials = GUARD_PROFILE_TRIALS if workload_id in guard else TRIALS
        for n in repetitions:
            if n not in (1, 2, 5, 10, 100):
                raise InvalidSchedule("unregistered repetition count: %r" % (n,))
            for trial in range(trials):
                schedule.append(
                    TrialPlan(
                        workload_id=workload_id,
                        n=n,
                        trial=trial,
                        arms=_arm_order(workload_id, n, trial),
                    )
                )
    return schedule


def execute_workload(*args, **kwargs):
    """Deliberately unimplemented: workloads await independent clearance."""
    raise NotImplementedError(
        "workload execution awaits independent clearance; revision 1.2.0 is "
        "a frozen skeleton and must not run any workload"
    )
