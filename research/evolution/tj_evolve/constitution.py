"""The scientific constitution, and the audit that enforces it.

Protected components are hashed into ``constitution/protected_manifest.json``.
``audit()`` recomputes every hash and reports any change. A change is not
forbidden outright — it requires a *separately reviewed* amendment recorded in
``constitution/AMENDMENTS.jsonl`` with a reviewer, a reason and the new digest.
The engine itself may never write an amendment.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .core import canonical_json, content_hash

ROOT = Path(__file__).resolve().parent.parent
CONSTITUTION = ROOT / "constitution"

#: Components the discovery engine may not change. Each is hashed by path.
PROTECTED = (
    "tj_evolve/domains.py",          # oracles and the fail-closed host
    "tj_evolve/core.py",             # IR typing, bounds and the cost meter
    "tj_evolve/verify.py",           # the staged pipeline and fault injection
    "tj_evolve/workloads.py",        # frozen partitions and generators
    "tj_evolve/mathlab.py",          # order axioms and derived laws
)

PROTECTED_PRINCIPLES = (
    "Correctness definitions are fixed.",
    "Independent verification implementations are fixed.",
    "Frozen acceptance tests are fixed.",
    "Held-out evaluation datasets and their seed ranges are fixed.",
    "Benchmark accounting rules (what counts as an examination, a comparison, a scan) are fixed.",
    "Security boundaries and the host's ACCEPT guard are fixed.",
    "Historical experimental records are append-only.",
    "Promotion criteria and release requirements are fixed.",
)

CHANGEABLE = (
    "candidate algorithms and mathematical expressions",
    "search policies, mutation probabilities and portfolios",
    "resource allocation and evaluation ordering",
    "experimental hypotheses",
    "optimization parameters",
    "candidate-specific auxiliary data structures",
)


def manifest() -> dict[str, Any]:
    rows = []
    for rel in PROTECTED:
        path = ROOT / rel
        if path.exists():
            rows.append({"path": rel, "sha256": __import__("hashlib").sha256(path.read_bytes()).hexdigest()})
        else:
            rows.append({"path": rel, "sha256": None, "status": "missing"})
    return {
        "schema_version": 1,
        "protected": rows,
        "principles": list(PROTECTED_PRINCIPLES),
        "changeable": list(CHANGEABLE),
        "integrity": content_hash(rows),
        "amendment_policy": "a protected change requires an entry in AMENDMENTS.jsonl naming a human reviewer; "
                            "the engine cannot write one",
    }


def write_manifest() -> dict[str, Any]:
    CONSTITUTION.mkdir(parents=True, exist_ok=True)
    m = manifest()
    (CONSTITUTION / "protected_manifest.json").write_text(canonical_json(m) + "\n")
    return m


def amendments() -> list[dict[str, Any]]:
    path = CONSTITUTION / "AMENDMENTS.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def audit() -> dict[str, Any]:
    """Recompute hashes; a mismatch without a reviewed amendment is a failure."""
    path = CONSTITUTION / "protected_manifest.json"
    if not path.exists():
        return {"ok": False, "reason": "no protected manifest; run `init`"}
    recorded = json.loads(path.read_text())
    current = manifest()
    by_path = {r["path"]: r["sha256"] for r in current["protected"]}
    diffs = []
    for row in recorded["protected"]:
        if by_path.get(row["path"]) != row["sha256"]:
            diffs.append(row["path"])
    amended = {a.get("path") for a in amendments() if a.get("reviewer")}
    unamended = [d for d in diffs if d not in amended]
    return {
        "ok": not unamended,
        "changed": diffs,
        "unamended": unamended,
        "amended": sorted(a for a in amended if a),
        "protected_count": len(recorded["protected"]),
        "principles": recorded["principles"],
    }
