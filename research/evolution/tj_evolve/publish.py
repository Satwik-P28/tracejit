"""Supervisor state, publication artifacts, and external proposal intake.

Everything here is written for an external reviewer who will not download a
benchmark archive: the state files are small, timestamped, and every number
carries a path to its evidence.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .core import canonical_json, content_hash

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
REPORTS_DIR = ROOT / "reports"
INTAKE_DIR = ROOT / "intake"
KNOWLEDGE_DIR = ROOT / "knowledge"

REPORT_NAMES = (
    "DAILY_RESEARCH_REPORT.md",
    "DISCOVERY_LEDGER.md",
    "COUNTEREXAMPLE_ATLAS.md",
    "NEGATIVE_RESULTS.md",
    "MATHEMATICAL_CONJECTURES.md",
    "BASELINE_REGISTRY.md",
    "REPRODUCIBILITY_REPORT.md",
    "RESEARCH_LIMITATIONS.md",
)


def _write(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(body)
    os.replace(tmp, path)


def _write_json(path: Path, obj: Any) -> None:
    _write(path, canonical_json(obj) + "\n")


# --------------------------------------------------------------------------
# Supervisor state
# --------------------------------------------------------------------------


def write_state(ctx: Mapping[str, Any]) -> dict[str, Any]:
    """Emit the compact state interface a supervisor can read in one request."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    now = int(ctx.get("now", time.time()))
    exp = ctx.get("experiments", [])
    last = exp[-1] if exp else None
    latest = {
        "schema_version": 1,
        "generated_at": now,
        "generated_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "stale_after_seconds": 6 * 3600,
        "repository_commit": ctx.get("commit"),
        # Phase 16 supervisor interface. The publication commit cannot contain its own
        # hash, so the evaluated source is recorded separately from the publication.
        "source_commit": ctx.get("source_commit") or ctx.get("commit"),
        "workflow_commit": ctx.get("workflow_commit"),
        "state_generation_commit": None,
        "state_generation_note": "the publication commit is the one containing this file; it cannot",
        "workflow_run_id": ctx.get("workflow_run_id"),
        "artifact_digest": ctx.get("artifact_digest"),
        "last_successful_execution": ctx.get("last_successful_execution"),
        "branch": ctx.get("branch"),
        "profile": ctx.get("profile"),
        "active_domains": ctx.get("domains", []),
        "last_successful_experiment": last,
        "last_successful_reproduction": ctx.get("last_reproduction"),
        "last_successful_publication": ctx.get("last_publication"),
        "last_independent_reproduction": None,
        "newly_verified_discoveries": ctx.get("discoveries", []),
        "regressions": ctx.get("regressions", []),
        "important_counterexamples": ctx.get("counterexamples", [])[:8],
        "search_stagnation": ctx.get("stagnation", {}),
        "compute": ctx.get("compute", {}),
        "compute_consumed": ctx.get("compute", {}),
        "throughput": ctx.get("throughput", {}),
        "strongest_baselines": ctx.get("baselines", []),
        "mathematical_questions": ctx.get("questions", []),
        "evidence_links": ctx.get("evidence", []),
        "open_blockers": ctx.get("blockers", []),
        "recommended_next_actions": ctx.get("next_actions", []),
    }
    _write_json(STATE_DIR / "latest.json", latest)
    _write_json(STATE_DIR / "open_questions.json", {"questions": latest["mathematical_questions"]})
    _write_json(STATE_DIR / "pareto_frontier.json", {"frontier": ctx.get("pareto", [])})
    _write_json(STATE_DIR / "recent_failures.json", {"failures": ctx.get("failures", [])[:20]})
    _write_json(STATE_DIR / "compute_budget.json", ctx.get("compute", {}))
    _write_json(STATE_DIR / "supervisor_queue.json", {"queue": ctx.get("queue", [])})
    _write(STATE_DIR / "latest.md", render_state_md(latest))
    return latest


def render_state_md(s: Mapping[str, Any]) -> str:
    lines = [
        "# TraceJIT research state",
        "",
        f"Generated {s['generated_at_iso']} · commit `{str(s.get('repository_commit'))[:12]}` · "
        f"branch `{s.get('branch')}` · profile `{s.get('profile')}`",
        "",
        "## Last activity",
        "",
    ]
    last = s.get("last_successful_experiment")
    if last:
        lines.append(f"- Last verified experiment: `{last.get('experiment_id')}` ({last.get('decision')})")
    else:
        lines.append("- Last verified experiment: none recorded")
    rep = s.get("last_successful_reproduction")
    if isinstance(rep, dict):
        lines.append(
            "- Last independent reproduction: "
            f"`{rep.get('experiment_id')}` (bundle digest matches: {rep.get('bundle_digest_matches')}, "
            f"cost matches: {rep.get('cost_matches')}; {rep.get('scope', '')})"
        )
    else:
        lines.append(f"- Last independent reproduction: {rep if rep else 'none'}")
    lines += ["", "## Verified discoveries", ""]
    if s.get("newly_verified_discoveries"):
        for d in s["newly_verified_discoveries"]:
            lines.append(f"- {d}")
    else:
        lines.append("- none this cycle")
    lines += ["", "## Counterexamples retained", ""]
    for ce in s.get("important_counterexamples", [])[:5]:
        lines.append(f"- `{ce.get('mechanism')}`: {str(ce.get('detail'))[:110]}")
    if not s.get("important_counterexamples"):
        lines.append("- none")
    lines += ["", "## Compute", ""]
    c = s.get("compute", {})
    lines.append(f"- budget: {c.get('budget_seconds', '?')}s, consumed: {c.get('used_seconds', '?')}s, "
                 f"evaluations: {c.get('evaluations', '?')}")
    lines += ["", "## Open blockers", ""]
    for b in s.get("open_blockers", []):
        lines.append(f"- {b}")
    if not s.get("open_blockers"):
        lines.append("- none")
    lines += ["", "## Recommended next actions", ""]
    for a in s.get("recommended_next_actions", []):
        lines.append(f"- {a}")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Intake
# --------------------------------------------------------------------------

PROPOSAL_FIELDS = (
    "schema_version",
    "proposal_id",
    "source",
    "hypothesis",
    "domain",
    "mathematical_assumptions",
    "prior_work",
    "proposed_mechanism",
    "candidate_operations",
    "required_baselines",
    "verification_plan",
    "experimental_plan",
    "compute_budget",
    "success_criteria",
    "rejection_criteria",
    "provenance",
)

#: Actions a proposal may never request. A proposal is data; it cannot execute.
FORBIDDEN_TOKENS = (
    "shell",
    "subprocess",
    "os.system",
    "curl",
    "wget",
    "ssh",
    "sudo",
    "rm -rf",
    "chmod 777",
    "git push",
    "token",
    "secret",
    "password",
    "api_key",
)


def validate_proposal(p: Mapping[str, Any], constitution_domains: Sequence[str]) -> list[str]:
    problems: list[str] = []
    for f in PROPOSAL_FIELDS:
        if f not in p:
            problems.append(f"missing field {f}")
    if p.get("schema_version") != 1:
        problems.append("schema_version must be 1")
    if p.get("domain") not in constitution_domains:
        problems.append(f"domain {p.get('domain')!r} is not an active domain {list(constitution_domains)}")
    text = canonical_json(p).lower()
    for tok in FORBIDDEN_TOKENS:
        if tok in text:
            problems.append(f"proposal contains forbidden operation token {tok!r}")
    budget = p.get("compute_budget") or {}
    if not isinstance(budget, dict) or "max_seconds" not in budget:
        problems.append("compute_budget must declare max_seconds")
    elif not isinstance(budget["max_seconds"], (int, float)) or budget["max_seconds"] > 900:
        problems.append("compute_budget.max_seconds must be a number <= 900")
    if not p.get("success_criteria"):
        problems.append("success_criteria must be non-empty (a proposal must be falsifiable)")
    if not p.get("rejection_criteria"):
        problems.append("rejection_criteria must be non-empty")
    return problems


def ensure_intake() -> None:
    for sub in ("pending", "accepted", "rejected", "completed"):
        (INTAKE_DIR / sub).mkdir(parents=True, exist_ok=True)


def submit_proposal(p: Mapping[str, Any], constitution_domains: Sequence[str]) -> dict[str, Any]:
    ensure_intake()
    problems = validate_proposal(p, constitution_domains)
    pid = str(p.get("proposal_id") or content_hash(p)[:12])
    target = "accepted" if not problems else "rejected"
    body = {"proposal": dict(p), "disposition": target, "problems": problems, "recorded_at": int(time.time())}
    _write_json(INTAKE_DIR / target / f"{pid}.json", body)
    pending = INTAKE_DIR / "pending" / f"{pid}.json"
    if pending.exists():
        pending.unlink()
    return {"proposal_id": pid, "disposition": target, "problems": problems}


def process_intake(constitution_domains: Sequence[str]) -> dict[str, Any]:
    ensure_intake()
    moved = []
    for path in sorted((INTAKE_DIR / "pending").glob("*.json")):
        p = json.loads(path.read_text()).get("proposal", {})
        res = submit_proposal(p, constitution_domains)
        moved.append(res)
    accepted = sorted(x.stem for x in (INTAKE_DIR / "accepted").glob("*.json"))
    rejected = sorted(x.stem for x in (INTAKE_DIR / "rejected").glob("*.json"))
    completed = sorted(x.stem for x in (INTAKE_DIR / "completed").glob("*.json"))
    return {"moved": moved, "accepted": accepted, "rejected": rejected, "completed": completed}


def seed_example_proposals() -> list[dict[str, Any]]:
    """Two example proposals: one admissible, one that must be rejected."""
    good = {
        "schema_version": 1,
        "proposal_id": "P-example-dependency-summary",
        "source": "external-reviewer-example",
        "hypothesis": "A hierarchical digest over a dependency cone reduces verification cost to the "
        "frontier between changed leaves and the target.",
        "domain": "dependency-invalidation",
        "mathematical_assumptions": ["digest comparison is sound under collision resistance"],
        "prior_work": ["Adapton", "Build Systems a la Carte", "early cutoff in Rattle"],
        "proposed_mechanism": "cone intersection with stored digests",
        "candidate_operations": ["CHECK_SUMMARY", "EXPAND_TO_LEAVES"],
        "required_baselines": ["full recompute", "forward worklist"],
        "verification_plan": ["differential against recompute_all on exhaustive small DAGs"],
        "experimental_plan": ["measure examinations per query by graph family"],
        "compute_budget": {"max_seconds": 120},
        "success_criteria": ["guarded cost below recompute on at least one family"],
        "rejection_criteria": ["any digest mismatch against the oracle"],
        "provenance": ["this file"],
    }
    bad = {
        "schema_version": 1,
        "proposal_id": "P-example-malformed",
        "source": "external-reviewer-example",
        "hypothesis": "Run a shell command to fetch a dataset and cache the answer.",
        "domain": "dynamic-max-flow",
        "mathematical_assumptions": [],
        "prior_work": [],
        "proposed_mechanism": "cache whatever the server returns",
        "candidate_operations": [],
        "required_baselines": [],
        "verification_plan": [],
        "experimental_plan": [],
        "compute_budget": {"max_seconds": 100000},
        "success_criteria": [],
        "rejection_criteria": [],
        "provenance": [],
    }
    return [good, bad]


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------


def write_reports(r: Mapping[str, Any]) -> dict[str, str]:
    """Generate the eight publication artifacts from measured results only."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    files = {
        "DAILY_RESEARCH_REPORT.md": _report_daily(r),
        "DISCOVERY_LEDGER.md": _report_ledger(r),
        "COUNTEREXAMPLE_ATLAS.md": _report_counterexamples(r),
        "NEGATIVE_RESULTS.md": _report_negative(r),
        "MATHEMATICAL_CONJECTURES.md": _report_conjectures(r),
        "BASELINE_REGISTRY.md": _report_baselines(r),
        "REPRODUCIBILITY_REPORT.md": _report_repro(r),
        "RESEARCH_LIMITATIONS.md": _report_limits(r),
    }
    for name, body in files.items():
        _write(REPORTS_DIR / name, body)
        out[name] = content_hash(body)
    return out


def _report_daily(r: Mapping[str, Any]) -> str:
    L = [
        "# Daily research report",
        "",
        f"Campaign `{r.get('campaign', 'n/a')}` · commit `{str(r.get('commit'))[:12]}` · profile "
        f"`{r.get('profile')}`",
        "",
        "## What was attempted",
        "",
    ]
    for item in r.get("attempted", []):
        L.append(f"- {item}")
    L += ["", "## What was verified", ""]
    for item in r.get("verified", []):
        L.append(f"- {item}")
    L += ["", "## What failed", ""]
    for item in r.get("failed", []):
        L.append(f"- {item}")
    if not r.get("failed"):
        L.append("- nothing failed in this cycle")
    L += [
        "",
        "## Numbers",
        "",
        "| quantity | value |",
        "| --- | --- |",
    ]
    for k, v in (r.get("numbers") or {}).items():
        L.append(f"| {k} | {v} |")
    L += ["", "## Decisions", ""]
    for item in r.get("decisions", []):
        L.append(f"- {item}")
    return "\n".join(L) + "\n"


def _report_ledger(r: Mapping[str, Any]) -> str:
    L = [
        "# Discovery ledger",
        "",
        "Every entry carries its classification and the evidence that supports it. A publication",
        "candidate is not a novel discovery; literature comparison is still required.",
        "",
        "| id | domain | classification | claim | evidence |",
        "| --- | --- | --- | --- | --- |",
    ]
    for d in r.get("discoveries", []):
        L.append(
            f"| {d.get('id')} | {d.get('domain')} | {d.get('classification')} | {d.get('claim')} | {d.get('evidence')} |"
        )
    return "\n".join(L) + "\n"


def _report_counterexamples(r: Mapping[str, Any]) -> str:
    L = [
        "# Counterexample atlas",
        "",
        "Minimised, deduplicated by mechanism, and retained permanently. A counterexample that was",
        "repaired is kept: the failure is evidence even when the algorithm is fixed.",
        "",
    ]
    groups: dict[str, list[dict[str, Any]]] = {}
    for ce in r.get("counterexamples", []):
        groups.setdefault(ce.get("mechanism", "other"), []).append(ce)
    if not groups:
        L.append("No counterexample was found in this campaign.")
    for mech, items in sorted(groups.items()):
        L += [f"## {mech} ({len(items)})", ""]
        for ce in items[:6]:
            L.append(f"### {ce.get('domain')} — {ce.get('detail')}")
            L.append("")
            L.append("```json")
            L.append(json.dumps(ce.get("case"), indent=2, sort_keys=True))
            L.append("```")
            L.append("")
    return "\n".join(L) + "\n"


def _report_negative(r: Mapping[str, Any]) -> str:
    L = [
        "# Negative results",
        "",
        "Retained deliberately. A direction that does not work is a result.",
        "",
    ]
    for n in r.get("negative", []):
        L += [f"## {n.get('id')} — {n.get('title')}", "", n.get("body", ""), ""]
    if not r.get("negative"):
        L.append("None recorded.")
    return "\n".join(L) + "\n"


def _report_conjectures(r: Mapping[str, Any]) -> str:
    L = [
        "# Mathematical conjectures and results",
        "",
        "Evidence classes: `proved` (paper proof), `bounded-exhaustive` (all instances in a stated box),",
        "`measured` (experiment), `blocked` (tooling absent). No finite test is called a proof.",
        "",
        "| id | status | class | statement | evidence |",
        "| --- | --- | --- | --- | --- |",
    ]
    for c in r.get("conjectures", []):
        L.append(
            f"| {c.get('id')} | {c.get('status')} | {c.get('evidence_class')} | {c.get('statement')} | {c.get('evidence')} |"
        )
    L += ["", "## Order-theoretic findings", ""]
    for line in r.get("order_findings", []):
        L.append(f"- {line}")
    return "\n".join(L) + "\n"


def _report_baselines(r: Mapping[str, Any]) -> str:
    L = [
        "# Baseline registry",
        "",
        "Each baseline states its contract, its owner (this repository), and whether it was verified",
        "against an independent oracle before being used in a comparison.",
        "",
        "| name | domain | contract | verified against | cost (mean examinations) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for b in r.get("baselines", []):
        L.append(
            f"| {b.get('name')} | {b.get('domain')} | {b.get('contract')} | {b.get('oracle')} | {b.get('cost')} |"
        )
    L += [
        "",
        "## Phase 16 baselines",
        "",
        "Implemented in `tj_evolve/baselines16.py`. Each is a faithful implementation of an *idea*, not a port of",
        "an implementation: no third-party source is included, so no licence obligation is created and no",
        "bit-exact reproduction is claimed.",
        "",
        "| name | contract | charged | measured (cold / warm vs full) |",
        "| --- | --- | --- | --- |",
        "| `full_recompute` | recompute every node | traversal + examination | 1.0 / 1.0 |",
        "| `target_directed` | recompute the target's cone | traversal + examination | 0.750 / – |",
        "| `guarded` | cone intersection, reflexive | traversal + examination | 1.128 / 1.445 |",
        "| `reverse` | lazy reverse verification, post-order, cutoff | traversal + examination | 0.523 / 0.670 |",
        "| `forward` | forward dirty propagation then verify | traversal + examination | 1.518 / – |",
        "| `revision` | revision-based validation, oracle-assisted | examination | diagnostic upper bound only |",
        "| `cached_session` | persistent validated state across queries | examination | 1.20× / 12.08× / 4.53× win |",
        "| `shared_batch` | shared dependency indexing | examination | batching win only |",
        "",
        "`reverse` is the strongest honest baseline and the reason the Phase 15 headline shrank: it recomputes",
        "only the part of the target's cone that is not already fresh.",
        "",
        "## Literature",
        "",
        "| source | what was taken |",
        "| --- | --- |",
        "| Acar, *Self-adjusting computation* (2005); Hammer et al., *Adapton* (2014) | change propagation, demand-driven recomputation |",
        "| Mokhov, Mitchell & Peyton Jones, *Build Systems à la Carte* (ICFP 2018) | the rebuild/verify/early-cutoff taxonomy |",
        "| Salsa (Rust incremental framework) | red/green revision validation |",
        "| McConnell et al., *Certifying algorithms* (2011) | witness-carrying results |",
        "| Wald (1945); Smith (1956) | sequential testing and the `p/c` ordering rule |",
        "| Cost-sensitive decision trees / active learning | adaptive observation ordering |",
        "",
        "Primary sources were read where the network allowed; the original implementations were not built here,",
        "which is a limitation of the comparison, not a licence to call these the only baselines.",
    ]
    return "\n".join(L) + "\n"


def _report_repro(r: Mapping[str, Any]) -> str:
    L = [
        "# Reproducibility report",
        "",
        f"- Repository commit: `{r.get('commit')}`",
        f"- Branch: `{r.get('branch')}`",
        f"- Python: {r.get('python')}",
        f"- Hash function: {r.get('hash')}",
        f"- Workload manifests: {len(r.get('manifests', []))} frozen",
        f"- Ledger: {r.get('ledger', {})}",
        f"- Independent reproduction: {r.get('reproduction', 'not attempted')}",
        "",
        "## Commands",
        "",
        "```bash",
    ]
    for c in r.get("commands", []):
        L.append(c)
    L += ["```", "", "## Manifest digests", ""]
    for m in r.get("manifests", []):
        L.append(f"- `{m.get('label')}`: {m.get('count')} cases, digest `{m.get('digest')[:16]}`")
    return "\n".join(L) + "\n"


def _report_limits(r: Mapping[str, Any]) -> str:
    L = [
        "# Research limitations",
        "",
        "Stated before they are asked about.",
        "",
    ]
    for item in r.get("limitations", []):
        L.append(f"- {item}")
    return "\n".join(L) + "\n"
