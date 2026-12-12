"""Registered population, exact coverage and contract enforcement.

Review item E001-B10: the analysis admits exactly the registered population and
the canonical outcome taxonomy. Missing workloads, duplicate records, extra
workloads, wrong contracts, wrong repetition counts and wrong trial counts are
reported, never filled in.

The population is read from ``population.json``. Coverage is computed from raw
``TrialRecord`` objects. Nothing here executes a workload.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .model import CONTRACTS, REPETITIONS, TRIALS, TrialRecord

STUDY_ROOT = Path(__file__).resolve().parent.parent
POPULATION_PATH = STUDY_ROOT / "population.json"
MANIFEST_PATH = STUDY_ROOT / "corpus" / "input-manifest.json"
COMMAND_MAP_PATH = STUDY_ROOT / "corpus" / "command-map.json"
REQUIRED_SCHEDULE_TRIALS = 10


class RegistryError(ValueError):
    """The population or a coverage request violates the frozen registry."""


@dataclass(frozen=True)
class Spec:
    id: str
    family: str
    contract: str
    pilot: bool
    stratum: str


@dataclass(frozen=True)
class CoverageReport:
    scope: str
    complete: bool
    expected_ids: Tuple[str, ...]
    present_ids: Tuple[str, ...]
    missing_ids: Tuple[str, ...]
    unregistered_ids: Tuple[str, ...]
    duplicate_coordinates: Tuple[str, ...]
    missing_coordinates: Tuple[str, ...]
    contract_mismatches: Tuple[str, ...]
    unusable_ids: Tuple[str, ...]
    incorrect_hit_ids: Tuple[str, ...]
    unresolved_ids: Tuple[str, ...]
    trial_count: Optional[int]

    @property
    def problems(self) -> Tuple[str, ...]:
        problems: List[str] = []
        for name in ("missing_ids", "unregistered_ids", "duplicate_coordinates",
                     "missing_coordinates", "contract_mismatches",
                     "unusable_ids", "incorrect_hit_ids", "unresolved_ids"):
            values = getattr(self, name)
            if values:
                problems.append("%s: %s" % (name, ", ".join(values)))
        if self.trial_count is not None and self.trial_count != TRIALS:
            problems.append("trial_count: %d != %d" % (self.trial_count, TRIALS))
        return tuple(problems)


class Population:
    def __init__(self, data: dict, manifest: Optional[dict] = None,
                 command_map: Optional[dict] = None):
        self.data = data
        self.command_map = command_map
        self.revision = data.get("revision")
        self.specs = tuple(
            Spec(id=item["id"], family=item["family"], contract=item["contract"],
                 pilot=bool(item.get("pilot")), stratum=item.get("stratum", ""))
            for item in data["specs"]
        )
        self._by_id = {spec.id: spec for spec in self.specs}
        self.manifest = manifest
        self.validate()

    def validate(self) -> None:
        if len(self.specs) != 200:
            raise RegistryError("population must contain exactly 200 specifications")
        if len(self._by_id) != 200:
            raise RegistryError("duplicate specification id in the population")
        families: Dict[str, int] = {}
        for spec in self.specs:
            families[spec.family] = families.get(spec.family, 0) + 1
            if spec.contract not in CONTRACTS:
                raise RegistryError("%s: unregistered contract %r" % (spec.id, spec.contract))
        if len(families) != 10 or set(families.values()) != {20}:
            raise RegistryError("population must be 10 families of 20")
        pilot = [spec.id for spec in self.specs if spec.pilot]
        declared_pilot = tuple(self.data.get("pilot", {}).get("ids", ()))
        if len(pilot) != 20:
            raise RegistryError("pilot must contain exactly 20 specifications")
        if tuple(pilot) != declared_pilot:
            raise RegistryError("pilot ids disagree with the frozen pilot block")
        extension = tuple(self.data.get("extension", {}).get("ids", ()))
        if len(extension) != 180 or set(extension) & set(pilot):
            raise RegistryError("extension must be the 180 non-pilot specifications")
        if set(extension) | set(pilot) != set(self._by_id):
            raise RegistryError("pilot and extension do not cover the population")

    @property
    def ids(self) -> Tuple[str, ...]:
        return tuple(spec.id for spec in self.specs)

    @property
    def pilot_ids(self) -> Tuple[str, ...]:
        return tuple(spec.id for spec in self.specs if spec.pilot)

    @property
    def extension_ids(self) -> Tuple[str, ...]:
        return tuple(spec.id for spec in self.specs if not spec.pilot)

    def spec(self, spec_id: str) -> Spec:
        try:
            return self._by_id[spec_id]
        except KeyError:
            raise RegistryError("unregistered workload: %s" % spec_id) from None

    def contract_of(self, spec_id: str) -> str:
        return self.spec(spec_id).contract

    def family_of(self, spec_id: str) -> str:
        return self.spec(spec_id).family

    def scope_ids(self, scope: str) -> Tuple[str, ...]:
        if scope == "pilot":
            return self.pilot_ids
        if scope == "full":
            return self.ids
        raise RegistryError("unknown scope: %r" % (scope,))

    def command_argv(self, spec_id: str) -> tuple:
        """The frozen argument tokens. A shell is present only if registered."""
        if self.command_map is None:
            raise RegistryError("command map is not loaded")
        entry = self.command_map.get("commands", {}).get(spec_id)
        if not isinstance(entry, dict):
            raise RegistryError("no frozen command entry for %s" % spec_id)
        argv = entry.get("argv")
        if not isinstance(argv, list) or not argv or not all(
                isinstance(token, str) for token in argv):
            raise RegistryError("%s: frozen argument vector is malformed" % spec_id)
        return list(argv)

    def command_shell(self, spec_id: str) -> bool:
        if self.command_map is None:
            raise RegistryError("command map is not loaded")
        entry = self.command_map["commands"].get(spec_id)
        if not isinstance(entry, dict) or not isinstance(entry.get("shell"), bool):
            raise RegistryError("%s: frozen shell flag is missing" % spec_id)
        return entry["shell"]

    def input_root(self, spec_id: str) -> str:
        """Registered configuration root for one specification's input."""
        if self.manifest is None:
            raise RegistryError("input manifest is not loaded")
        declared = next(item for item in self.data["specs"] if item["id"] == spec_id)["input"]
        key = "%s|%s|%s" % (
            declared["shape"],
            json.dumps(declared.get("params", {}), sort_keys=True, separators=(",", ":")),
            json.dumps(sorted(declared.get("dirs", ())), separators=(",", ":")),
        )
        record = self.manifest["shapes"].get(key)
        if record is None:
            raise RegistryError("no manifest entry for %s" % spec_id)
        return record["root"]

    def fixture_digest(self, spec_id: str) -> str:
        if self.manifest is None:
            raise RegistryError("input manifest is not loaded")
        declared = next(item for item in self.data["specs"] if item["id"] == spec_id)["input"]
        key = "%s|%s|%s" % (
            declared["shape"],
            json.dumps(declared.get("params", {}), sort_keys=True, separators=(",", ":")),
            json.dumps(sorted(declared.get("dirs", ())), separators=(",", ":")),
        )
        record = self.manifest["shapes"].get(key)
        if record is None:
            raise RegistryError("no manifest entry for %s" % spec_id)
        digest = hashlib.sha256()
        for entry in record["files"]:
            digest.update(entry["path"].encode())
            digest.update(b"\0")
            digest.update(entry["kind"].encode())
            digest.update(b"\0")
            digest.update((entry.get("sha256") or "").encode())
            digest.update(b"\n")
        return digest.hexdigest()

    def coverage(self, records: Sequence[TrialRecord], *, scope: str,
                 n: int = 10, expected_trials: int = TRIALS) -> CoverageReport:
        if n not in REPETITIONS:
            raise RegistryError("unregistered repetition count: %r" % (n,))
        expected = self.scope_ids(scope)
        expected_set = set(expected)
        present: List[str] = []
        unregistered: List[str] = []
        duplicates: List[str] = []
        contracts: List[str] = []
        unusable: List[str] = []
        incorrect: List[str] = []
        unresolved: List[str] = []
        coordinates = set()
        per_id: Dict[str, set] = {}
        for record in records:
            if record.n != n:
                continue
            if record.workload_id not in expected_set:
                unregistered.append(record.workload_id)
                continue
            coordinate = (record.workload_id, record.n, record.trial)
            if coordinate in coordinates:
                duplicates.append("%s:n=%d:t=%d" % coordinate)
                continue
            coordinates.add(coordinate)
            per_id.setdefault(record.workload_id, set()).add(record.trial)
            if record.workload_id not in present:
                present.append(record.workload_id)
            if record.contract != self.contract_of(record.workload_id):
                contracts.append(record.workload_id)
            if not record.clean:
                unusable.append(record.workload_id)
            for invocation in record.tracejit:
                if invocation.outcome == "incorrect_hit":
                    incorrect.append(record.workload_id)
                if invocation.oracle == "UNRESOLVED":
                    unresolved.append(record.workload_id)
            if record.trial >= expected_trials:
                duplicates.append("%s:n=%d:t=%d (outside registered trials)"
                                  % (record.workload_id, record.n, record.trial))
        missing = [spec_id for spec_id in expected if spec_id not in per_id]
        missing_coordinates: List[str] = []
        trial_count: Optional[int] = None
        if per_id:
            counts = {len(trials) for trials in per_id.values()}
            trial_count = min(counts) if len(counts) == 1 else None
            for spec_id, trials in sorted(per_id.items()):
                for trial in range(expected_trials):
                    if trial not in trials:
                        missing_coordinates.append("%s:n=%d:t=%d" % (spec_id, n, trial))
        complete = not (missing or unregistered or duplicates or missing_coordinates
                        or contracts or unusable or incorrect or unresolved)
        complete = complete and trial_count == expected_trials and len(per_id) == len(expected)
        return CoverageReport(
            scope=scope,
            complete=complete,
            expected_ids=expected,
            present_ids=tuple(present),
            missing_ids=tuple(missing),
            unregistered_ids=tuple(sorted(set(unregistered))),
            duplicate_coordinates=tuple(duplicates),
            missing_coordinates=tuple(missing_coordinates),
            contract_mismatches=tuple(sorted(set(contracts))),
            unusable_ids=tuple(sorted(set(unusable))),
            incorrect_hit_ids=tuple(sorted(set(incorrect))),
            unresolved_ids=tuple(sorted(set(unresolved))),
            trial_count=trial_count,
        )


def load_population(path: Optional[Path] = None, *, with_manifest: bool = True) -> Population:
    data = json.loads((path or POPULATION_PATH).read_text())
    manifest = None
    command_map = json.loads(COMMAND_MAP_PATH.read_text())
    if with_manifest:
        manifest_path = path.parent / "corpus" / "input-manifest.json" if path else MANIFEST_PATH
        manifest = json.loads(manifest_path.read_text())
    population = Population(data, manifest, command_map)
    missing = set(population.ids) - set(command_map.get("commands", {}))
    if missing:
        raise RegistryError("command map is missing %d specifications" % len(missing))
    for spec_id in population.ids:
        population.command_argv(spec_id)
        population.command_shell(spec_id)
    return population
