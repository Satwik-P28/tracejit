"""Append-only evidence ledger with content-addressed artifacts.

Design, and why:

* **Immutable objects.** Every artifact is stored under the digest of its own
  canonical JSON, so a mutated object cannot masquerade as the original.
* **A trusted reducer, not concurrent writers.** Workers emit self-contained
  bundles; ``ingest`` is the only writer and is idempotent per
  ``experiment_id``. Nothing here relies on concurrent mutation of a shared
  SQLite file, which is what breaks when people push a database through CI
  artifacts.
* **Crash safety.** Objects are written to a temporary file in the same
  directory and atomically renamed; SQLite runs in WAL mode. A crash leaves
  either the old state or the new state, never a torn object.
* **Deterministic replay.** A bundle contains everything needed to re-derive the
  measurements: commit, seeds, workload manifest hash, candidate representation
  and the raw numbers.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .core import canonical_json, content_hash

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
    experiment_id TEXT PRIMARY KEY,
    bundle_hash   TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    parent_ids    TEXT NOT NULL,
    domain        TEXT NOT NULL,
    commit_sha    TEXT NOT NULL,
    seed          INTEGER NOT NULL,
    decision      TEXT NOT NULL,
    created_ns    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    object_hash TEXT PRIMARY KEY,
    size        INTEGER NOT NULL,
    kind        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_log (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    outcome      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiments_domain ON experiments(domain);
"""

REQUIRED_FIELDS = (
    "experiment_id",
    "parent_experiment_ids",
    "candidate_hash",
    "candidate_representation",
    "repository_commit",
    "hypothesis_id",
    "domain",
    "workload_manifest_hash",
    "random_seed",
    "environment",
    "verification_results",
    "proof_status",
    "raw_measurements",
    "decision",
    "limitations",
)


class LedgerError(Exception):
    pass


@dataclass
class EvidenceStore:
    """Content-addressed object store on disk."""

    root: Path
    written: int = 0

    def __post_init__(self) -> None:
        (self.root / "objects").mkdir(parents=True, exist_ok=True)

    def put(self, obj: Any, kind: str = "json") -> str:
        body = canonical_json(obj).encode("utf-8")
        h = content_hash(obj)
        path = self.root / "objects" / h[:2] / f"{h}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            return h
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(body)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        self.written += 1
        return h

    def get(self, h: str) -> Any:
        path = self.root / "objects" / h[:2] / f"{h}.json"
        if not path.exists():
            raise LedgerError(f"missing object {h[:12]}")
        obj = json.loads(path.read_text())
        if content_hash(obj) != h:
            raise LedgerError(f"corrupt object {h[:12]}: content address mismatch")
        return obj

    def verify(self) -> dict[str, Any]:
        bad: list[str] = []
        count = 0
        for path in sorted((self.root / "objects").rglob("*.json")):
            count += 1
            h = path.stem
            try:
                obj = json.loads(path.read_text())
            except json.JSONDecodeError:
                bad.append(f"{h[:12]}: unparsable")
                continue
            if content_hash(obj) != h:
                bad.append(f"{h[:12]}: digest mismatch")
        return {"objects": count, "corrupt": bad, "ok": not bad}


@dataclass
class Ledger:
    root: Path
    store: EvidenceStore = field(init=False)
    db_path: Path = field(init=False)

    def __post_init__(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = EvidenceStore(self.root / "store")
        self.db_path = self.root / "evidence.sqlite"
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # -- validation --------------------------------------------------------
    @staticmethod
    def validate(bundle: Mapping[str, Any]) -> list[str]:
        problems = [f"missing field {f}" for f in REQUIRED_FIELDS if f not in bundle]
        if bundle.get("schema_version") != SCHEMA_VERSION:
            problems.append(f"schema_version must be {SCHEMA_VERSION}")
        return problems

    # -- ingestion ---------------------------------------------------------
    def ingest(self, bundle: Mapping[str, Any]) -> dict[str, Any]:
        """Idempotent. Returns an outcome record; never partially applies."""
        problems = self.validate(bundle)
        if problems:
            self._log(bundle.get("experiment_id", "?"), "invalid", "rejected")
            return {"experiment_id": bundle.get("experiment_id"), "outcome": "rejected", "problems": problems}
        eid = str(bundle["experiment_id"])
        payload_hash = content_hash({k: v for k, v in bundle.items() if k != "ingested_ns"})
        row = self._conn.execute(
            "SELECT payload_hash, bundle_hash FROM experiments WHERE experiment_id = ?", (eid,)
        ).fetchone()
        if row is not None:
            if row[0] == payload_hash:
                self._log(eid, payload_hash, "duplicate")
                return {"experiment_id": eid, "outcome": "duplicate", "payload_hash": payload_hash}
            self._log(eid, payload_hash, "conflict")
            return {
                "experiment_id": eid,
                "outcome": "conflict",
                "problems": ["the same experiment_id already exists with different content; history is never overwritten"],
            }
        bundle_hash = self.store.put(bundle, "experiment-bundle")
        for name, obj in (bundle.get("artifacts") or {}).items():
            self.store.put(obj, name)
        self._conn.execute(
            "INSERT INTO experiments VALUES (?,?,?,?,?,?,?,?,?)",
            (
                eid,
                bundle_hash,
                payload_hash,
                canonical_json(list(bundle.get("parent_experiment_ids") or [])),
                str(bundle.get("domain")),
                str(bundle.get("repository_commit")),
                int(bundle.get("random_seed") or 0),
                str(bundle.get("decision")),
                int(bundle.get("created_ns") or 0),
            ),
        )
        self._conn.commit()
        self._log(eid, payload_hash, "accepted")
        return {"experiment_id": eid, "outcome": "accepted", "payload_hash": payload_hash, "bundle_hash": bundle_hash}

    def _log(self, eid: str, payload_hash: str, outcome: str) -> None:
        self._conn.execute(
            "INSERT INTO ingest_log (experiment_id, payload_hash, outcome) VALUES (?,?,?)",
            (str(eid), payload_hash, outcome),
        )
        self._conn.commit()

    # -- replay ------------------------------------------------------------
    def replay(self, experiment_id: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT bundle_hash, payload_hash FROM experiments WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()
        if row is None:
            raise LedgerError(f"unknown experiment {experiment_id}")
        bundle = self.store.get(row[0])
        if content_hash({k: v for k, v in bundle.items() if k != "ingested_ns"}) != row[1]:
            raise LedgerError(f"bundle for {experiment_id} does not match its recorded payload hash")
        return bundle

    def decisions(self) -> dict[str, int]:
        rows = self._conn.execute("SELECT decision, COUNT(*) FROM experiments GROUP BY decision").fetchall()
        return {d: c for d, c in rows}

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM experiments").fetchone()[0])

    def log(self) -> list[tuple[str, str]]:
        return list(self._conn.execute("SELECT experiment_id, outcome FROM ingest_log ORDER BY seq"))

    def audit(self) -> dict[str, Any]:
        store_report = self.store.verify()
        orphans: list[str] = []
        for (bh,) in self._conn.execute("SELECT bundle_hash FROM experiments").fetchall():
            if not (self.store.root / "objects" / bh[:2] / f"{bh}.json").exists():
                orphans.append(bh[:12])
        return {
            "objects": store_report["objects"],
            "corrupt": store_report["corrupt"],
            "missing_bundles": orphans,
            "experiments": self.count(),
            "decisions": self.decisions(),
            "ok": store_report["ok"] and not orphans,
        }

    def recover(self) -> dict[str, Any]:
        """Repair what a crash can leave behind, without rewriting history."""
        self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._conn.commit()
        removed = 0
        for path in (self.store.root / "objects").rglob("*.tmp"):
            path.unlink()
            removed += 1
        # an ingest_log row without an experiments row is an interrupted ingest
        interrupted = self._conn.execute(
            "SELECT l.experiment_id FROM ingest_log l LEFT JOIN experiments e "
            "ON e.experiment_id = l.experiment_id WHERE e.experiment_id IS NULL AND l.outcome='accepted'"
        ).fetchall()
        return {
            "temp_files_removed": removed,
            "interrupted_ingests": [r[0] for r in interrupted],
            "note": "an interrupted ingest is re-ingestable; the ledger never half-applies a bundle that has a row",
        }

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass


def make_bundle(
    *,
    experiment_id: str,
    domain: str,
    candidate: Any,
    commit: str,
    seed: int,
    hypothesis_id: str,
    manifest_hash: str,
    verification: Mapping[str, Any],
    measurements: Mapping[str, Any],
    decision: str,
    parents: Sequence[str] = (),
    proof_status: str = "none",
    limitations: Sequence[str] = (),
    artifacts: Mapping[str, Any] | None = None,
    created_ns: int = 0,
) -> dict[str, Any]:
    """Build a bundle satisfying the recorded schema."""
    return {
        "schema_version": SCHEMA_VERSION,
        "experiment_id": experiment_id,
        "parent_experiment_ids": list(parents),
        "candidate_hash": content_hash({"ir": "tj-ir/1", "canonical": candidate}),
        "candidate_representation": {"ir": "tj-ir/1", "canonical": candidate},
        "repository_commit": commit,
        "baseline_commit": commit,
        "hypothesis_id": hypothesis_id,
        "domain": domain,
        "workload_manifest_hash": manifest_hash,
        "random_seed": seed,
        "compiler": "python3.12 (stdlib only)",
        "environment": {
            "python": "3.12",
            "hash": "blake2b-256 (blake3 unavailable here)",
            "cpu": os.cpu_count(),
            "os": "linux",
        },
        "verification_results": dict(verification),
        "proof_status": proof_status,
        "counterexample_hashes": verification.get("counterexample_hashes", []),
        "raw_measurements": dict(measurements),
        "statistical_summary": measurements.get("statistics", {}),
        "compute_consumed": measurements.get("compute", {}),
        "decision": decision,
        "limitations": list(limitations),
        "artifact_hashes": {k: content_hash(v) for k, v in (artifacts or {}).items()},
        "artifacts": dict(artifacts or {}),
        "created_ns": created_ns,
    }
