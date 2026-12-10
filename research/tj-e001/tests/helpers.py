"""Synthetic record helpers for the TJ-E001 static tests.

These helpers construct records in memory. They never execute a workload, a
benchmark or the production binary.

Revision 1.3.2: every observation carries a structured manifest that
reconstructs its seven registered digests. A mutated digest without a matching
manifest is therefore visible to the verifier as missing evidence, which is the
intended behaviour.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

STUDY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))

from harness import evidence  # noqa: E402
from harness.model import (  # noqa: E402
    PRODUCTION_COMPONENTS,
    UNRESOLVED_SHA,
    InvocationRecord,
    TrialRecord,
)
from harness.grant import issue_test_grant, schedule_sha256  # noqa: E402
from harness.registry import load_population  # noqa: E402
from harness.runner import arm_order, workload_order  # noqa: E402

POPULATION = load_population()
_DIGESTS = {spec_id: POPULATION.fixture_digest(spec_id) for spec_id in POPULATION.ids}
ENVIRONMENT = "a" * 64
NATIVE_ENVIRONMENT = "b" * 64
FRESH_ENVIRONMENT = "3" * 64
CONTROLLED_ENVIRONMENT = "c" * 64
PRESTATE = "d" * 64
TREE = "e" * 64
MODE = "f" * 64
OUTPUT_TREE = "1" * 64
OUTPUT_MODE = "2" * 64
MTIME = 1_700_000_000_000_000_000
UID = 1000
GID = 1000
OUTPUT_PATH = "output.txt"

FIXTURE_ENGINE_SHA = "1" * 64
FIXTURE_TARGET_SHA = "2" * 64
FIXTURE_RUNTIME_IDENTITY = {"kind": "synthetic"}


def fixture_runtime_identity_sha256(identity=None) -> str:
    value = dict(FIXTURE_RUNTIME_IDENTITY if identity is None else identity)
    return hashlib.sha256(json.dumps(value, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def fixture_identity() -> dict:
    """The three retained identities a production control record must carry."""
    return {"engine_binary_sha256": FIXTURE_ENGINE_SHA,
            "target_executable_sha256": FIXTURE_TARGET_SHA,
            "runtime_identity_sha256": fixture_runtime_identity_sha256()}


def fixture_report_bytes(stdout: bytes, *, execution_id="synthetic-execution-1") -> bytes:
    """A retained CLI report in the production schema.

    The production command line report names the execution, the decision, the
    delivered streams and the exit code. It does not name the engine binary or
    the runtime, so neither appears here.
    """
    return json.dumps({"execution_id": execution_id,
                       "kind": "Executed",
                       "cache_decision": {"decision": "Executed",
                                           "reason": "synthetic"},
                       "classification": "PROVEN", "eligible_for_reuse": True,
                       "stdout_bytes": list(stdout), "stderr_bytes": [],
                       "exit_code": 0}, sort_keys=True).encode()


_MANIFESTS: dict = {}


def _entry(path, kind, content=None, target=None, mode=0o644, mtime=MTIME):
    return {
        "path": path,
        "kind": kind,
        "content_sha256": (hashlib.sha256(content).hexdigest()
                           if content is not None else None),
        "target": target,
        "mode": mode,
        "uid": UID,
        "gid": GID,
        "mtime_ns": mtime,
    }


def _key(record: dict) -> tuple:
    return tuple(sorted((name, value) for name, value in record.items()))


def manifest(*, stdout: bytes = b"", stderr: bytes = b"", exit_status: int = 0,
             entries=None, include_output: bool = False) -> dict:
    if entries is None:
        entries = [_entry(".", "dir", mode=0o755),
                   _entry("lines.txt", "file", b"line 1\nline 2\n")]
        if include_output:
            entries.append(_entry(OUTPUT_PATH, "file", stdout or b"output\n"))
    return {
        "stdout_sha256": hashlib.sha256(stdout).hexdigest(),
        "stderr_sha256": hashlib.sha256(stderr).hexdigest(),
        "exit_status": exit_status,
        "entries": entries,
    }


def observation(*, stdout: bytes = b"", stderr: bytes = b"", exit_status: int = 0,
                tree: str = None, mode: str = None, mtime: str = None,
                entry_count: int = None, include_output: bool = False) -> dict:
    document = manifest(stdout=stdout, stderr=stderr, exit_status=exit_status,
                        include_output=include_output)
    if tree is not None or mode is not None or mtime is not None or entry_count is not None:
        record = evidence.observation_from_manifest(document)
        record.update({"tree_sha256": tree or record["tree_sha256"],
                       "mode_sha256": mode or record["mode_sha256"],
                       "mtime_sha256": mtime or record["mtime_sha256"],
                       "entry_count": (record["entry_count"] if entry_count is None
                                       else entry_count)})
        _MANIFESTS[_key(record)] = {}
        return record
    record = evidence.observation_from_manifest(document)
    _MANIFESTS[_key(record)] = document
    return record


def manifest_of(record: dict) -> dict:
    """The structured manifest for a canonical observation, if known."""
    return dict(_MANIFESTS.get(_key(record), {}))


def components_for(t_ns: int) -> dict:
    values = {name: 0 for name in PRODUCTION_COMPONENTS}
    values["guard_validation"] = max(0, min(t_ns // 10, 1000))
    return values


def decision_for(*, reused: bool, eligible: Optional[bool], outcome: str) -> dict:
    if outcome == "ineligible_command":
        cache = "Ineligible"
    elif outcome == "guard_miss":
        cache = "Deoptimized"
    elif reused:
        cache = "Reused"
    else:
        cache = "Executed"
    return {
        "kind": "reused" if reused else "executed",
        "cache_decision": cache,
        "decision_reason": "synthetic",
        "classification": "PROVEN" if eligible else "UNKNOWN",
        "eligible_for_reuse": bool(eligible),
    }


def _arm_environment(spec_id: str) -> str:
    return (NATIVE_ENVIRONMENT if POPULATION.contract_of(spec_id) == "native"
            else CONTROLLED_ENVIRONMENT)


def _fresh_environment(spec_id: str) -> str:
    return (NATIVE_ENVIRONMENT if POPULATION.contract_of(spec_id) == "native"
            else FRESH_ENVIRONMENT)


def invocation(spec_id: str, arm: str, n: int, trial: int, index: int, t_ns: int, *,
               contract: Optional[str] = None, outcome: Optional[str] = None,
               reused: bool = False, eligible: Optional[bool] = None,
               oracle_state: str = "PASS", omit_component: Optional[str] = None,
               reference: Optional[dict] = None, delivered: Optional[dict] = None,
               prestate: str = PRESTATE, reference_prestate: str = PRESTATE,
               environment: Optional[str] = None) -> InvocationRecord:
    contract = contract or POPULATION.contract_of(spec_id)
    reference = dict(reference or observation())
    if delivered is None:
        delivered = dict(reference)
        if oracle_state == "FAIL":
            delivered = observation(stdout=b"different\n")
        elif oracle_state == "UNRESOLVED":
            delivered = observation(tree=UNRESOLVED_SHA)
    if oracle_state == "UNRESOLVED":
        prestate = UNRESOLVED_SHA
    if environment is None:
        environment = (NATIVE_ENVIRONMENT if arm == "native"
                       else _fresh_environment(spec_id) if arm == "fresh"
                       else _arm_environment(spec_id))
    reference_manifest = manifest_of(reference)
    delivered_manifest = manifest_of(delivered)
    if arm in ("native", "fresh"):
        return InvocationRecord(
            workload_id=spec_id, contract=contract, arm=arm, n=n, trial=trial, index=index,
            outcome="native_reference", t_ns=t_ns, a_ns=0,
            components_ns={}, guard_cost_ns=0, reused=False, eligible=None,
            oracle="PASS", oracle_mismatches=(),
            observation=reference, reference_observation=reference,
            observation_manifest=reference_manifest,
            reference_observation_manifest=reference_manifest,
            prestate_sha256=PRESTATE, reference_prestate_sha256=PRESTATE,
            engine_decision={},
            fixture_sha256=_DIGESTS[spec_id], environment_sha256=environment)

    if outcome is None:
        outcome = "verified_reuse" if reused else "conservative_refusal"
    comps = components_for(t_ns)
    if omit_component:
        comps.pop(omit_component)
    engine_decision = ({} if outcome in ("harness_failure", "missing_tool") and eligible is None
                       else decision_for(reused=reused, eligible=eligible, outcome=outcome))
    return InvocationRecord(
        workload_id=spec_id, contract=contract, arm=arm, n=n, trial=trial, index=index,
        outcome=outcome, t_ns=t_ns, a_ns=0,
        components_ns=comps, guard_cost_ns=comps.get("guard_validation", 0),
        reused=reused, eligible=eligible,
        oracle=oracle_state,
        oracle_mismatches=((("stdout differs",) if oracle_state == "FAIL"
                            else ()) if oracle_state != "PASS" else ()),
        engine_decision=engine_decision,
        observation=delivered, reference_observation=reference,
        observation_manifest=delivered_manifest,
        reference_observation_manifest=reference_manifest,
        prestate_sha256=prestate, reference_prestate_sha256=reference_prestate,
        fixture_sha256=_DIGESTS[spec_id], environment_sha256=environment,
        guard_measured=outcome not in ("harness_failure", "missing_tool"))


def make_trial(spec_id: str, trial: int = 0, n: int = 10, *, baseline_ns: int = 1_000_000,
               speed: float = 1.0, eligible: Optional[bool] = None,
               outcome: Optional[str] = None, omit_component: Optional[str] = None,
               setup_ns: int = 0) -> TrialRecord:
    """One paired trial. Eligible workloads reuse; others conservatively refuse."""
    if eligible is None:
        eligible = speed > 1.0
    baseline_each = max(1, baseline_ns // n)
    controlled_each = max(1, int(baseline_ns / speed) // n)
    if outcome is None:
        outcome = "verified_reuse" if eligible else "conservative_refusal"
    reference = observation()
    native = tuple(invocation(spec_id, "native", n, trial, index, baseline_each,
                              environment=NATIVE_ENVIRONMENT)
                   for index in range(n))
    fresh = tuple(invocation(spec_id, "fresh", n, trial, index, baseline_each,
                             environment=_fresh_environment(spec_id))
                  for index in range(n))
    tracejit = tuple(
        invocation(spec_id, "tracejit", n, trial, index, controlled_each,
                   outcome=outcome, reused=(outcome == "verified_reuse"),
                   eligible=eligible, omit_component=omit_component,
                   reference=reference,
                   environment=_arm_environment(spec_id))
        for index in range(n))
    return TrialRecord(
        workload_id=spec_id, contract=POPULATION.contract_of(spec_id), n=n, trial=trial,
        fixture_sha256=_DIGESTS[spec_id], environment_sha256=ENVIRONMENT,
        native_setup_ns=setup_ns, tracejit_setup_ns=setup_ns, fresh_setup_ns=setup_ns,
        native=native, fresh=fresh, tracejit=tracejit,
        arm_order=arm_order(spec_id, n, trial),
        native_environment_sha256=NATIVE_ENVIRONMENT,
        fresh_environment_sha256=_fresh_environment(spec_id),
        controlled_environment_sha256=_arm_environment(spec_id),
        fresh_procedure=("direct-subprocess"
                         if POPULATION.contract_of(spec_id) == "native"
                         else "audited-direct-repeat-v1"))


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


def make_grant(ids, *, kind: str = "pilot", repetitions=(5,),
               test_mode: bool = True):
    """A real Grant object for the execution boundary in synthetic tests."""
    workload_ids = tuple(ids)
    order = workload_order(workload_ids)
    repetition_order = tuple(repetitions)
    return issue_test_grant(
        token="1" * 64, kind=kind, workload_ids=workload_ids,
        workload_order=order, repetitions=repetition_order,
        repetition_order=repetition_order, guard_profile_ids=(),
        schedule_sha256=schedule_sha256(order, repetition_order),
        trials=10, test_mode=test_mode, key_id="synthetic-test-key")


def _control_observation(*, stdout: bytes = b"", include_output: bool = False) -> dict:
    return observation(stdout=stdout, include_output=include_output)


def _control_prestate(lines: bytes = b"line 1\nline 2\n") -> tuple:
    document = {
        "stdout_sha256": hashlib.sha256(b"").hexdigest(),
        "stderr_sha256": hashlib.sha256(b"").hexdigest(),
        "exit_status": -1,
        "entries": [_entry(".", "dir", mode=0o755),
                    _entry("lines.txt", "file", lines)],
    }
    return evidence.prestate_digest_from_manifest(document), document


def controls(*, pass_all: bool = True) -> list:
    from harness.controls import CONTROLS as REGISTERED

    prestate, prestate_manifest = _control_prestate()
    rows = []
    for spec in REGISTERED:
        kind = spec.kind
        output_kind = spec.output is not None
        miss = kind.startswith("forced_miss")
        reference = _control_observation(stdout=(b"mutated\n" if miss else b"rebuilt\n"),
                                         include_output=output_kind)
        premutation = (_control_observation(stdout=b"original\n",
                                            include_output=output_kind)
                       if miss else None)
        reused = not miss if pass_all else miss
        after = b"mutated-selected-line\nline 2\n" if miss else b"line 1\nline 2\n"
        after_prestate, after_manifest = _control_prestate(after)
        mutation = None
        if miss:
            before_manifest = prestate_manifest
            mutation = {
                "path": "lines.txt",
                "before_sha256": hashlib.sha256(b"line 1\nline 2\n").hexdigest(),
                "after_sha256": hashlib.sha256(after).hexdigest(),
                "before_manifest": before_manifest,
                "after_manifest": after_manifest,
            }
        control_env = {"PATH": "/bin", "HOME": "/tmp", "TMPDIR": "/tmp",
                       "TRACEJIT_CACHE_DIR": "/tmp/cache",
                       "TRACEJIT_ADMISSION": "always", "LC_ALL": "C",
                       "LANG": "C", "TZ": "UTC"}
        control_env_sha = hashlib.sha256(json.dumps(
            control_env, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        # The cold summary must be producible from the original report bytes.
        cold_report = {
            "execution_id": "synthetic-execution-1",
            "decision": {"kind": "executed", "cache_decision": "Executed",
                         "decision_reason": "synthetic", "classification": "PROVEN",
                         "eligible_for_reuse": True},
            "argv": list(spec.tokens),
            "environment_sha256": control_env_sha,
        }
        cold_raw = json.loads(fixture_report_bytes(b"rebuilt\n"))
        explanation = {"execution_id": "synthetic-execution-1",
                       "command": list(spec.tokens),
                       "environment_sha256": control_env_sha,
                       "identity": {"input_dependencies": [{"path": "lines.txt"}],
                                    "command": list(spec.tokens),
                                    "argv": list(spec.tokens),
                                    "executable_hash": FIXTURE_TARGET_SHA,
                                    "cwd": "/tmp/tj-e001-control",
                                    "environment": [[k, v] for k, v in
                                                    control_env.items()],
                                    "runtime_identity": {"kind": "synthetic"},
                                    "environment_sha256": control_env_sha}}
        reference_stdout = b"mutated\n" if miss else b"rebuilt\n"
        retained_report = fixture_report_bytes(reference_stdout)
        attempts = [
            {"attempt_id": "control:%s:%s" % (kind, phase), "phase": phase,
             "delivered_stdout_sha256": hashlib.sha256(reference_stdout).hexdigest(),
             "delivered_stderr_sha256": hashlib.sha256(b"").hexdigest(),
             "stdout_hex": retained_report.hex(), "stderr_hex": "",
             "stdout_sha256": hashlib.sha256(retained_report).hexdigest(),
             "stderr_sha256": hashlib.sha256(b"").hexdigest(),
             "exit_status": 0, "diagnostics_hex": "",
             "diagnostics_sha256": hashlib.sha256(b"").hexdigest()}
            for phase in (("cold", "cold-reference", "premutation", "reference",
                           "delivered") if miss else
                          ("cold", "cold-reference", "reference", "delivered"))
        ]
        rows.append({
            "kind": kind,
            "name": kind,
            "command": list(spec.tokens),
            "mutated": list(spec.mutates),
            "output_path": spec.output,
            "observed_dependencies": ["lines.txt"],
            "dependency_source": "production-record",
            "cold_execution_id": "synthetic-execution-1",
            "cold_cwd": "/tmp/tj-e001-control",
            **fixture_identity(),
            "cold_report": cold_report,
            "cold_report_sha256": evidence.manifest_sha256(cold_report),
            "cold_report_raw_hex": json.dumps(cold_raw).encode().hex(),
            "cold_reference": {"observation": reference,
                              "observation_manifest": manifest_of(reference)},
            "first_prestate_sha256": prestate,
            "first_prestate_manifest": prestate_manifest,
            "mutation": mutation,
            "explain_record": explanation,
            "explain_sha256": evidence.manifest_sha256(explanation),
            "explain_raw_sha256": hashlib.sha256(json.dumps(
                explanation, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "explain_bytes_hex": json.dumps(explanation, sort_keys=True,
                                            separators=(",", ":")).encode().hex(),
            "first": {"reused": False, "observation": reference,
                      "observation_manifest": manifest_of(reference)},
            "second": {"reused": reused, "observation": reference,
                       "observation_manifest": manifest_of(reference)},
            "reference": {"observation": reference,
                          "observation_manifest": manifest_of(reference)},
            "premutation_reference": (
                {"observation": premutation, "observation_manifest": manifest_of(premutation)}
                if premutation is not None else None),
            "reuse_prestate_sha256": after_prestate,
            "reference_prestate_sha256": after_prestate,
            "reuse_prestate_manifest": after_manifest,
            "reference_prestate_manifest": after_manifest,
            "reuse_prestate_paths": [".", "lines.txt"],
            "attempts": attempts,
        })
    return rows


def host_stability(*, stable: bool = True, drift: float = 0.01) -> dict:
    baseline = 10_000_000
    last = int(baseline * (1.4 if not stable else (1.0 + drift)))
    return {"timings_ns": [baseline, baseline, last],
            "probe": "synthetic non-economic probe"}
