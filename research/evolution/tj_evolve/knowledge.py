"""Recovery of the repository's existing scientific knowledge.

Nothing here is written from memory. Every record names the exact git revision
it was read from, the artifact path, and a verification status. Anything that
could not be recovered stays ``unverified`` and is listed as such.

The generator is idempotent: running it twice produces byte-identical files
because every list is sorted and every digest is content-derived.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Sequence

from .core import canonical_json, content_hash

ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE = ROOT / "knowledge"


def git(*args: str, cwd: Path | None = None) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=str(cwd or ROOT.parent.parent), capture_output=True, text=True, check=True
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _git_json(args: Sequence[str]) -> Any:
    out = git(*args)
    return json.loads(out) if out and out[0] in "[{" else None


REFS = (
    "main",
    "origin/main",
    "phase12/corrective-gate",
    "phase13/corrective-signals",
    "phase13/integration",
    "phase14/semantic-reuse",
    "research/immutable-generations",
    "fix/public-hidden-channels",
    "v0.3.0-beta.1",
    "v0.2.0-beta.1",
)


def ref_inventory() -> list[dict[str, Any]]:
    rows = []
    main_sha = git("rev-parse", "origin/main")
    for ref in REFS:
        sha = git("rev-parse", "--verify", f"{ref}^{{commit}}")
        if not sha:
            rows.append({"ref": ref, "present": False, "reason": "not readable in this clone"})
            continue
        row = {
            "ref": ref,
            "present": True,
            "sha": sha,
            "subject": git("log", "-1", "--format=%s", sha),
            "committed": git("log", "-1", "--format=%cI", sha),
            "commits": int(git("rev-list", "--count", sha) or 0),
        }
        if main_sha:
            base = git("merge-base", main_sha, sha)
            ahead = git("rev-list", "--count", f"{main_sha}..{sha}")
            behind = git("rev-list", "--count", f"{sha}..{main_sha}")
            row["merge_base"] = base
            row["ahead_of_main"] = int(ahead or 0)
            row["behind_main"] = int(behind or 0)
            row["fast_forwardable"] = base == main_sha
        rows.append(row)
    return rows


PHASE14_ARTIFACTS = (
    "research/evidence/summary.json",
    "research/evidence/holdout.json",
    "research/evidence/scaling.json",
    "research/evidence/authentic.json",
    "research/evidence/pass_A.jsonl",
    "research/evidence/pass_B.jsonl",
    "research/evidence/pass_C.jsonl",
    "research/evidence/pass_D.jsonl",
    "research/FORMAL_RESULTS.md",
    "research/CLAIMS.md",
    "research/HYPOTHESES.json",
    "research/FAILURES.md",
    "research/STATE.md",
    "research/EXPERIMENTS.jsonl",
    "research/LITERATURE.md",
    "research/APPLICATION_MATRIX.md",
    "PHASE14_REPORT.md",
)


def phase14_artifacts() -> list[dict[str, Any]]:
    rows = []
    for path in PHASE14_ARTIFACTS:
        full = ROOT.parent.parent / path
        if not full.exists():
            rows.append({"path": path, "present": False, "status": "missing"})
            continue
        body = full.read_bytes()
        rows.append(
            {
                "path": path,
                "present": True,
                "bytes": len(body),
                "sha256": __import__("hashlib").sha256(body).hexdigest(),
                "source_commit": git("rev-parse", "--verify", f"HEAD:{path}") or "working-tree",
                "status": "recovered",
            }
        )
    return rows


#: Findings recovered from Phase 14, each with its evidence level *as recorded
#: there*. ``reverified_here`` says whether this phase re-derived it.
FINDINGS: list[dict[str, Any]] = [
    {
        "id": "H-SP-SOUND",
        "statement": "A distance vector plus tight-predecessor sets certifies exact shortest paths on strictly positive weights.",
        "source_commit": "15ff7c3",
        "artifact": "research/FORMAL_RESULTS.md#lemma-1",
        "recorded_status": "supported (proved + measured, 4,346 trials, 0 incorrect accepts)",
        "verification": "recovered, not re-run",
        "reverified_here": False,
        "scope": "directed graphs, w(e) > 0, single source",
    },
    {
        "id": "H-SP-DELTA",
        "statement": "Change-local verification of that certificate is equivalent to full verification at cost O(|delta|).",
        "source_commit": "15ff7c3",
        "artifact": "research/FORMAL_RESULTS.md#lemma-2",
        "recorded_status": "supported (proved + measured)",
        "verification": "recovered, not re-run",
        "reverified_here": False,
        "scope": "graphs differing only on the change set",
    },
    {
        "id": "H-SP-ECON",
        "statement": "Certificate reuse beats incremental repair on shortest paths.",
        "source_commit": "15ff7c3",
        "artifact": "research/evidence/holdout.json",
        "recorded_status": "contradicted: incremental repair is 10.7x faster with equal correctness",
        "verification": "recovered negative result",
        "reverified_here": False,
        "scope": "n = 400, 20-query sessions, Python prototypes",
    },
    {
        "id": "H-SELECT",
        "statement": "Selecting which predecessors to keep is a set-cover-like NP-hard problem.",
        "source_commit": "15ff7c3",
        "artifact": "research/FORMAL_RESULTS.md#lemma-4",
        "recorded_status": "contradicted: the objective is separable in |P(v)|",
        "verification": "recovered negative result",
        "reverified_here": False,
        "scope": "uniform random edge deletion model",
    },
    {
        "id": "H-LATTICE",
        "statement": "Certificates form a lattice under a strength order.",
        "source_commit": "15ff7c3",
        "artifact": "research/FORMAL_RESULTS.md#lemma-3",
        "recorded_status": "contradicted: join-semilattice without meets",
        "verification": "re-derived independently in this phase (dependency domain is the dual)",
        "reverified_here": True,
        "scope": "fixed distance vector, predecessor sets",
    },
    {
        "id": "H-TOPK-SOUND",
        "statement": "A sorted top-k with a boundary key and a floor lower bound certifies the exact top-k change-locally.",
        "source_commit": "15ff7c3",
        "artifact": "research/FORMAL_RESULTS.md#lemma-8",
        "recorded_status": "supported (3,998 trials, 0 incorrect accepts, 1 false invalidation)",
        "verification": "re-derived in this phase on a 648-case exhaustive box plus a pair-change box",
        "reverified_here": True,
        "scope": "total tie order, exact top-k",
    },
    {
        "id": "H-TOPK-ECON",
        "statement": "Certificate reuse beats a maintained top-k index.",
        "source_commit": "15ff7c3",
        "artifact": "research/evidence/holdout.json",
        "recorded_status": "preliminary; the sign flipped between two metrics (F8)",
        "verification": "resolved in this phase under a single deterministic metric",
        "reverified_here": True,
        "scope": "n = 10,000-20,000, 1-2 changed ids per query",
    },
    {
        "id": "H-FLOW-ECON",
        "statement": "Certificate reuse beats both full Dinic and a feasible-flow warm start for capacity edits.",
        "source_commit": "15ff7c3",
        "artifact": "research/evidence/holdout.json",
        "recorded_status": "preliminary, synthetic, Python Dinic, n <= 162",
        "verification": "recovered, not re-run (needs a compiled solver to be meaningful)",
        "reverified_here": False,
        "scope": "synthetic bipartite networks only",
    },
    {
        "id": "F4-C3",
        "statement": "A kept id may be accepted whenever its new key stays at or below the old boundary.",
        "source_commit": "15ff7c3",
        "artifact": "research/FAILURES.md#f4",
        "recorded_status": "contradicted by counterexample [0,0,0,2,2], k=2, id 4: 2 -> 1",
        "verification": "same mechanism rediscovered here by synthesis (738/3888 exhaustive pair-change failures)",
        "reverified_here": True,
        "scope": "top-k, boundary and floor rules",
    },
    {
        "id": "H-FORMAL",
        "statement": "The certificate soundness theorems can be machine-checked in this environment.",
        "source_commit": "15ff7c3",
        "artifact": "research/STATE.md",
        "recorded_status": "blocked: no Lean 4, TLA+, Alloy or Z3; no network",
        "verification": "re-confirmed in this phase; still blocked",
        "reverified_here": True,
        "scope": "this environment",
    },
]


SUPERSEDED: list[dict[str, Any]] = [
    {
        "id": "S1",
        "item": "Phase 14 dynamic shortest-path baseline",
        "superseded_by": "tight-descendant cone reset",
        "reason": "28/160 holdout steps wrong: it could not express a distance increase",
        "source_commit": "15ff7c3",
        "artifact": "research/FAILURES.md#f1",
    },
    {
        "id": "S2",
        "item": "Phase 14 warm-started max-flow baseline",
        "superseded_by": "feasibility test with full-solve fallback",
        "reason": "29/160 holdout steps wrong: augmenting from an infeasible flow cannot recover",
        "source_commit": "15ff7c3",
        "artifact": "research/FAILURES.md#f2",
    },
    {
        "id": "S3",
        "item": "Phase 14 first top-k change-local rule",
        "superseded_by": "floor_lb rule",
        "reason": "rejected a valid reuse; 35 false invalidations -> 1",
        "source_commit": "15ff7c3",
        "artifact": "research/FAILURES.md#f4",
    },
    {
        "id": "S4",
        "item": "Phase 14 mutation generator insert/reweight conflation",
        "superseded_by": "inserts target absent arcs only",
        "reason": "mislabelled an increase as an insertion",
        "source_commit": "15ff7c3",
        "artifact": "research/FAILURES.md#f3",
    },
    {
        "id": "S5",
        "item": "Phase AD claim that Firebuild performs unvalidated reuse",
        "superseded_by": "retraction",
        "reason": "Firebuild validates recorded inputs by content hash",
        "source_commit": "abc3198",
        "artifact": "docs/COMPETITIVE_EVIDENCE_AUDIT.md",
    },
]


FAILURE_MODES: list[dict[str, Any]] = [
    {
        "id": "FM1",
        "mechanism": "signal-terminated child reported as success",
        "domain": "engine",
        "first_seen": "phase 13",
        "status": "closed",
        "artifact": "docs/PHASE13_REPORT.md",
        "detector": "typed Termination, 128+signal, never reused",
    },
    {
        "id": "FM2",
        "mechanism": "guard compared uninitialised dirent padding",
        "domain": "engine",
        "first_seen": "phase 12",
        "status": "closed",
        "artifact": "docs/PHASE13_REPORT.md",
        "detector": "kernel-initialised prefix plus returned length",
    },
    {
        "id": "FM3",
        "mechanism": "missing dependency: reuse without the complete dependency set",
        "domain": "dependency-invalidation",
        "first_seen": "phase 11-12",
        "status": "detected by this phase's verifier",
        "artifact": "research/evolution/reports/COUNTEREXAMPLE_ATLAS.md",
        "detector": "independent oracle comparison of digests",
    },
    {
        "id": "FM4",
        "mechanism": "boundary repair without an exact order structure",
        "domain": "top-k",
        "first_seen": "phase 14 (F4)",
        "status": "rediscovered and minimised by this phase",
        "artifact": "research/evolution/reports/COUNTEREXAMPLE_ATLAS.md",
        "detector": "pair-change exhaustive pass plus independent oracle",
    },
    {
        "id": "FM5",
        "mechanism": "validate-to-restore race",
        "domain": "engine",
        "first_seen": "phase 13",
        "status": "open by design, documented",
        "artifact": "docs/TOCTOU_CORRECTNESS_BOUNDARY.md",
        "detector": "measured, 13/20 concurrent insertions produced stale hits",
    },
    {
        "id": "FM6",
        "mechanism": "metric artefact mistaken for a performance result",
        "domain": "methodology",
        "first_seen": "phase 14 (F8)",
        "status": "resolved in this phase",
        "artifact": "research/evolution/reports/NEGATIVE_RESULTS.md",
        "detector": "single deterministic cost model with scans and comparisons separated",
    },
]


UNRESOLVED: list[dict[str, Any]] = [
    {
        "id": "Q1",
        "question": "Does certificate reuse beat a compiled maximum-flow solver at augmentation-dominated scale?",
        "why_unresolved": "no Rust toolchain, no C compiler benchmark path, no network in this environment",
        "how_to_close": "implement the flow certificate in Rust against a C solver at n >= 2,000",
        "priority": "high",
    },
    {
        "id": "Q2",
        "question": "Is there an exact scan-free top-k repair in an augmented action space (e.g. an exact order index inside the certificate)?",
        "why_unresolved": "the current action space cannot express it; Lemma A2 shows it is impossible without an exact structure",
        "how_to_close": "add an exact-order action, then re-run the enumerative search and compare cost against the sorted index",
        "priority": "high",
    },
    {
        "id": "Q3",
        "question": "Do the recovered Phase 14 flow numbers survive a Rust/C reimplementation?",
        "why_unresolved": "the recorded numbers come from a Python Dinic whose cost is setup-dominated",
        "how_to_close": "port both the certificate and the solver, then rerun the held-out sessions",
        "priority": "medium",
    },
    {
        "id": "Q4",
        "question": "The 12,000-mutation shortest-path experiment reported to the principal investigator is not in the repository. Was it ever committed elsewhere?",
        "why_unresolved": "no branch, tag or artifact contains it",
        "how_to_close": "the principal investigator confirms whether the artifact exists outside this repository",
        "priority": "medium",
    },
    {
        "id": "Q5",
        "question": "Does the dependency-domain cone intersection generalise to attributed/branching change sets (adds and deletes, not just edits)?",
        "why_unresolved": "this phase models payload edits only",
        "how_to_close": "extend the workload model with node insertion and deletion, then re-run the exhaustive box",
        "priority": "medium",
    },
]


def build() -> dict[str, str]:
    KNOWLEDGE.mkdir(parents=True, exist_ok=True)
    refs = ref_inventory()
    arts = phase14_artifacts()
    inventory = {
        "schema_version": 1,
        "generated_by": "tj_evolve.knowledge",
        "hash": "blake2b-256",
        "refs": refs,
        "artifacts": arts,
        "counts": {
            "refs_present": sum(1 for r in refs if r.get("present")),
            "artifacts_recovered": sum(1 for a in arts if a.get("present")),
        },
    }
    index = []
    for f in FINDINGS:
        index.append({"kind": "finding", **{k: f[k] for k in ("id", "statement", "source_commit", "artifact", "verification")}})
    for s in SUPERSEDED:
        index.append({"kind": "superseded", "id": s["id"], "statement": s["item"], "source_commit": s["source_commit"], "artifact": s["artifact"], "verification": "superseded"})
    index.sort(key=lambda r: (r["kind"], r["id"]))
    provenance = {
        "schema_version": 1,
        "sources": [
            {"kind": "git", "detail": "rev-parse/merge-base/rev-list over every branch and tag reachable in this clone"},
            {"kind": "artifact", "detail": "committed Phase 14 research records, hashed"},
            {"kind": "conversation", "detail": "phase-15 brief; treated as instruction, never as evidence"},
        ],
        "unrecoverable": [
            {
                "item": "12,000-mutation shortest-path experiment reported to the principal investigator",
                "status": "unverified",
                "reason": "no branch, tag or artifact in this clone contains it; Phase 14 recorded the same absence",
            }
        ],
        "integrity": content_hash({"refs": refs, "artifacts": arts}),
    }
    files: dict[str, str] = {}
    files["historical_inventory.json"] = canonical_json(inventory) + "\n"
    files["experiment_index.jsonl"] = "\n".join(canonical_json(r) for r in index) + "\n"
    files["known_failure_modes.jsonl"] = "\n".join(
        canonical_json(r) for r in sorted(FAILURE_MODES, key=lambda r: r["id"])
    ) + "\n"
    files["provenance_manifest.json"] = canonical_json(provenance) + "\n"
    files["unresolved_questions.json"] = canonical_json({"questions": UNRESOLVED}) + "\n"
    files["verified_findings.md"] = _md_verified()
    files["superseded_findings.md"] = _md_superseded()
    files["unresolved_questions.md"] = _md_unresolved()
    for name, body in files.items():
        (KNOWLEDGE / name).write_text(body)
    return {name: content_hash(body) for name, body in files.items()}


def _md_verified() -> str:
    L = [
        "# Verified findings",
        "",
        "Each row names the revision it was read from. ``re-derived`` means this phase rebuilt the result",
        "independently; ``recovered`` means it was read from the committed record and not re-run.",
        "",
        "| id | statement | revision | verification | scope |",
        "| --- | --- | --- | --- | --- |",
    ]
    for f in FINDINGS:
        L.append(
            f"| {f['id']} | {f['statement']} | `{f['source_commit']}` | {f['verification']} | {f['scope']} |"
        )
    return "\n".join(L) + "\n"


def _md_superseded() -> str:
    L = [
        "# Superseded findings and withdrawn claims",
        "",
        "Kept so that no later phase can quietly re-assert them.",
        "",
        "| id | item | superseded by | reason | artifact |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in SUPERSEDED:
        L.append(f"| {s['id']} | {s['item']} | {s['superseded_by']} | {s['reason']} | `{s['artifact']}` |")
    return "\n".join(L) + "\n"


def _md_unresolved() -> str:
    L = ["# Unresolved questions", ""]
    for q in UNRESOLVED:
        L += [f"## {q['id']} — {q['question']}", "", f"- why unresolved: {q['why_unresolved']}",
              f"- how to close: {q['how_to_close']}", f"- priority: {q['priority']}", ""]
    return "\n".join(L) + "\n"
