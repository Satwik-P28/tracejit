"""Synthetic record helpers for the TJ-E001 static tests.

These helpers construct records in memory. They never execute a workload, a
benchmark or the production binary.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

STUDY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))

from harness.model import (  # noqa: E402
    PRODUCTION_COMPONENTS,
    InvocationRecord,
    TrialRecord,
)
from harness.registry import load_population  # noqa: E402

POPULATION = load_population()
_DIGESTS = {spec_id: POPULATION.fixture_digest(spec_id) for spec_id in POPULATION.ids}
ENVIRONMENT = "a" * 64


def components_for(t_ns: int) -> dict:
    values = {name: 0 for name in PRODUCTION_COMPONENTS}
    values["guard_validation"] = max(0, min(t_ns // 10, 1000))
    return values


def permission() -> dict:
    return {"stdout": 1, "stderr": 1, "exit_status": 1, "entries": 1}


def invocation(spec_id: str, arm: str, n: int, trial: int, index: int, t_ns: int, *,
               contract: Optional[str] = None, outcome: Optional[str] = None,
               reused: bool = False, eligible: Optional[bool] = None,
               oracle_state: str = "PASS", permission_metadata: Optional[dict] = None,
               omit_component: Optional[str] = None) -> InvocationRecord:
    contract = contract or POPULATION.contract_of(spec_id)
    if arm in ("native", "fresh"):
        return InvocationRecord(
            workload_id=spec_id, contract=contract, arm=arm, n=n, trial=trial, index=index,
            outcome="native_reference", t_ns=t_ns, a_ns=0, components_ns={},
            guard_cost_ns=0, reused=reused, eligible=eligible, oracle="PASS",
            permission_metadata=(permission() if permission_metadata is None
                                 else permission_metadata),
            fixture_sha256=_DIGESTS[spec_id], environment_sha256=ENVIRONMENT)
    comps = components_for(t_ns)
    if omit_component:
        comps.pop(omit_component)
    return InvocationRecord(
        workload_id=spec_id, contract=contract, arm=arm, n=n, trial=trial, index=index,
        outcome=outcome or "conservative_refusal", t_ns=t_ns, a_ns=0,
        components_ns=comps, guard_cost_ns=comps.get("guard_validation", 0),
        reused=reused, eligible=eligible if eligible is not None else reused,
        oracle=oracle_state,
        permission_metadata=(permission() if permission_metadata is None
                             else permission_metadata),
        fixture_sha256=_DIGESTS[spec_id], environment_sha256=ENVIRONMENT)


def make_trial(spec_id: str, trial: int = 0, n: int = 10, *, baseline_ns: int = 1_000_000,
               speed: float = 1.0, eligible: Optional[bool] = None,
               outcome: Optional[str] = None, omit_component: Optional[str] = None) -> TrialRecord:
    """One paired trial. Eligible workloads reuse; others conservatively refuse."""
    if eligible is None:
        eligible = speed > 1.0
    baseline_each = max(1, baseline_ns // n)
    controlled_each = max(1, int(baseline_ns / speed) // n)
    if outcome is None:
        outcome = "verified_reuse" if eligible else "conservative_refusal"
    native = tuple(invocation(spec_id, "native", n, trial, index, baseline_each)
                   for index in range(n))
    fresh = tuple(invocation(spec_id, "fresh", n, trial, index, baseline_each)
                  for index in range(n))
    tracejit = tuple(
        invocation(spec_id, "tracejit", n, trial, index, controlled_each,
                   outcome=outcome, reused=(outcome == "verified_reuse"),
                   eligible=eligible, omit_component=omit_component)
        for index in range(n))
    return TrialRecord(
        workload_id=spec_id, contract=POPULATION.contract_of(spec_id), n=n, trial=trial,
        fixture_sha256=_DIGESTS[spec_id], environment_sha256=ENVIRONMENT,
        native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
        native=native, fresh=fresh, tracejit=tracejit)


def make_population_records(*, n: int = 10, trials: int = 10, eligible_speed: float = 5.0,
                            eligible_ids: Optional[Iterable[str]] = None,
                            speeds: Optional[dict] = None) -> List[TrialRecord]:
    """All registered workloads, all registered trials, at one N."""
    if eligible_ids is None:
        eligible_ids = POPULATION.pilot_ids
    eligible = set(eligible_ids)
    records: List[TrialRecord] = []
    for spec_id in POPULATION.ids:
        speed = (speeds or {}).get(spec_id)
        if speed is None:
            speed = eligible_speed if spec_id in eligible else 1.0
        for trial in range(trials):
            records.append(make_trial(spec_id, trial=trial, n=n, speed=speed,
                                      eligible=spec_id in eligible))
    return records


def as_dicts(records: Sequence[TrialRecord]) -> list:
    return [record.to_dict() for record in records]
