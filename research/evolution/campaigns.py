#!/usr/bin/env python3
"""Campaign A-G: the first research campaign, executed rather than described.

Each campaign writes a JSON evidence file under ``evidence/campaign/`` and is
independently re-runnable. Nothing in this file is imported by the engine, so a
campaign can fail without corrupting the engine's state.

    python3 research/evolution/campaigns.py --campaign all
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from tj_evolve import constitution as C  # noqa: E402
from tj_evolve import domains as D  # noqa: E402
from tj_evolve import knowledge as K  # noqa: E402
from tj_evolve import learning as L  # noqa: E402
from tj_evolve import ledger as LED  # noqa: E402
from tj_evolve import mathlab as M  # noqa: E402
from tj_evolve import orchestrator as O  # noqa: E402
from tj_evolve import publish as P  # noqa: E402
from tj_evolve import repair as R  # noqa: E402
from tj_evolve import synthesis as S  # noqa: E402
from tj_evolve import verify as V  # noqa: E402
from tj_evolve import workloads as W  # noqa: E402
from tj_evolve.core import Meter, canonical_json, content_hash  # noqa: E402
from tj_evolve.engine import ResearchEngine, build_suites, suite_for_recorded  # noqa: E402

EVIDENCE = HERE / "evidence" / "campaign"


def _write(name: str, obj: Any) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"{name}.json"
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, default=str) + "\n")
    return path


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(HERE), capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


# ==========================================================================
# Campaign A — historical reproduction
# ==========================================================================


def campaign_a() -> dict[str, Any]:
    hashes = K.build()
    inv = json.loads((K.KNOWLEDGE / "historical_inventory.json").read_text())
    refs = {r["ref"]: r for r in inv["refs"]}
    artifacts = [a for a in inv["artifacts"] if a.get("present")]

    # Re-derive the recovered H-LATTICE result independently.
    order = M.order_axioms_dependency(max_n=4)
    predecessor_order = M.order_axioms_predecessors(max_n=4)
    closure = M.minimum_sufficient_certificate(max_n=4)

    # Reproduce a recovered *negative* result whose mechanism is reachable here:
    # Phase 14 F4/C3 — a boundary rule that looks sound rejects or accepts wrongly.
    pairs = W.exhaustive_pairs(3, 4, 2)
    bad = sum(1 for c, ch in pairs if not D.run_topk_policy(D.policy_repair(), c, ch).ok)
    good = sum(1 for c, ch in pairs if D.run_topk_policy(D.policy_guarded(), c, ch).ok)

    out = {
        "campaign": "A",
        "title": "historical reproduction",
        "commit": _commit(),
        "ok": bad > 0 and good == len(pairs) and predecessor_order["is_join_semilattice"] and not predecessor_order["is_meet_semilattice"],
        "knowledge_files": hashes,
        "refs_present": inv["counts"]["refs_present"],
        "refs": {k: {"sha": v.get("sha"), "ahead_of_main": v.get("ahead_of_main"), "fast_forwardable": v.get("fast_forwardable")} for k, v in refs.items() if v.get("present")},
        "artifacts_recovered": len(artifacts),
        "unrecoverable": json.loads((K.KNOWLEDGE / "provenance_manifest.json").read_text())["unrecoverable"],
        "reproduced_negative_result": {
            "id": "F4/C3",
            "statement": "a boundary-repair rule is not sound",
            "wrong_on_pair_change_box": bad,
            "box_size": len(pairs),
            "reference_policy_correct": good,
        },
        "rederived_lemmas": {
            "predecessor_order_lemma3": predecessor_order,
            "dependency_order": order,
            "minimum_certificate": closure,
        },
    }
    _write("A_historical_reproduction", out)
    return out


# ==========================================================================
# Campaign B — initial synthesis
# ==========================================================================


def campaign_b(engine: ResearchEngine) -> dict[str, Any]:
    suites = engine.suites
    scored = suites.regression[:160]
    enumerated = S.enumerate_policies(max_depth=2, max_programs=400)
    rows = []
    archive = S.Archive()
    for prog in enumerated:
        sc = S.score_policy(prog, scored)
        ind = S.make_individual(prog, [], "enumerated", sc)
        archive.offer(ind)
        rows.append(ind.as_dict())
    evo = S.evolve(scored, seed=17, budget=120)
    for ind in evo.lineage.values():
        archive.offer(ind)

    best = archive.best()
    policy = best.policy if best else D.policy_guarded()
    pipe, eligible = V.run_pipeline(
        policy, suites.regression, suites.exhaustive_single, suites.property, suites.fuzz
    )
    pair = V.stage_exhaustive(policy, suites.exhaustive_pairs, "pair-change exhaustive")
    eligible = eligible and pair.status == "pass"

    ces = V.find_counterexamples(D.policy_repair(), suites.exhaustive_pairs, limit=3)
    lib = V.CounterexampleLibrary()
    for ce in ces:
        lib.add(ce)
    rec = R.repair(D.policy_repair(), ces, suites.regression, suites.alloc)
    repaired_verified = False
    if rec.get("chosen"):
        options = dict(R.proposepolicy_repairs(D.policy_repair()))
        pick = options.get(rec["chosen"]["name"])
        if pick is not None:
            p2, e2 = V.run_pipeline(pick, suites.regression, suites.exhaustive_single, suites.property, suites.fuzz)
            pair2 = V.stage_exhaustive(pick, suites.exhaustive_pairs, "pair-change exhaustive")
            held = V.stage_holdout(pick, suites.holdout)
            repaired_verified = e2 and pair2.status == "pass" and held.status == "pass"
            rec["repaired_policy"] = pick
            rec["holdout"] = held.__dict__

    out = {
        "campaign": "B",
        "title": "initial synthesis",
        "commit": _commit(),
        "ok": bool(best and eligible and repaired_verified),
        "enumerated": len(enumerated),
        "archive_cells": len(archive.cells),
        "evaluated": archive.all_evaluated,
        "best": best.as_dict() if best else None,
        "frontier": [i.as_dict() for i in archive.frontier()],
        "evolution": {"evaluations": evo.evaluations, "operators": evo.operators, "lineage_size": len(evo.lineage)},
        "best_pipeline_eligible": eligible,
        "stages": [r.__dict__ for r in pipe] + [pair.__dict__],
        "counterexamples": lib.as_list(),
        "repair": rec,
        "repaired_verified": repaired_verified,
        "top_policies": sorted(rows, key=lambda r: (not r["score"]["ok"], r["score"]["examinations"]))[:6],
    }
    _write("B_initial_synthesis", out)
    return out


# ==========================================================================
# Campaign C — adaptive learning
# ==========================================================================


def campaign_c(engine: ResearchEngine) -> dict[str, Any]:
    summary = L.compare_allocators(engine.suites.alloc, seeds=(1, 2, 3, 4, 5), budget=25)
    base = summary["policies"]["uniform"]
    win = summary["policies"][summary["winner"]]
    learned_beats = win["paired_vs_uniform"]["lo"] > 0
    out = {
        "campaign": "C",
        "title": "adaptive search allocation",
        "commit": _commit(),
        "ok": True,
        "equal_budget": summary["budget"],
        "seeds": summary["seeds"],
        "policies": summary["policies"],
        "holm_adjusted": summary["holm_adjusted"],
        "winner": summary["winner"],
        "learning_provides_measurable_benefit": learned_beats,
        "verdict": (
            f"{summary['winner']} beat uniform allocation with an interval excluding zero"
            if learned_beats
            else "no learned policy beat uniform allocation with an interval excluding zero at this budget"
        ),
        "uniform": {"mean_discoveries": base["mean_discoveries"], "ci": base["discoveries_ci"]},
        "winner_detail": {"mean_discoveries": win["mean_discoveries"], "ci": win["discoveries_ci"]},
    }
    _write("C_adaptive_learning", out)
    return out


# ==========================================================================
# Campaign D — mathematical structure
# ==========================================================================


def campaign_d() -> dict[str, Any]:
    order_dep = M.order_axioms_dependency(max_n=4)
    order_pred = M.order_axioms_predecessors(max_n=4)
    minimum = M.minimum_sufficient_certificate(max_n=4)
    a2 = M.conjecture_A2()
    law = M.law_A1_validation()
    limit = M.limit_D1()
    conj = [c.as_dict() for c in M.conjectures()]
    out = {
        "campaign": "D",
        "title": "mathematical structure",
        "commit": _commit(),
        "ok": a2["wrong"] > 0 and order_dep["is_distributive_lattice"] and order_pred["is_join_semilattice"]
        and not order_pred["is_meet_semilattice"],
        "conjectures": conj,
        "order_dependency": order_dep,
        "order_predecessors": order_pred,
        "falsified_own_conjecture": {
            "id": "N15-4",
            "conjectured": "the dependency domain is the join/meet dual of the top-k domain",
            "tested": "every DAG on at most 4 nodes and every input-closed subset",
            "result": "false: input-closed sets are closed under both union and intersection",
            "why_it_looked_right": "the first model used evidence sets whose validity was 'contains a fixed set', "
            "which is closed under both operations; the asymmetry needs an existential witness over edges",
        },
        "minimum_certificate": minimum,
        "conjecture_A2_witness": {"wrong": a2["wrong"], "box": a2["box"], "rate": a2["rate"], "minimised": a2["witness"]},
        "law_A1": law,
        "limit_D1": limit,
        "disproof_attempts": [
            {
                "target": "A2",
                "method": "exhaustive search over every 4-element score vector in {0,1,2}^4 and every two-element change",
                "result": f"{a2['wrong']} counterexamples found; the statement survived",
            },
            {
                "target": "D1 (dependency order)",
                "method": "exhaustive enumeration of every DAG on at most 4 nodes and every node subset",
                "result": "both operations preserved: the duality conjecture was false and is recorded as N15-4",
            },
            {
                "target": "D2 (predecessor order)",
                "method": "every DAG on at most 4 nodes with weights 1-2 and every valid predecessor assignment",
                "result": f"joins preserved {order_pred['join_preserved']}, meets broken {order_pred['meet_broken']}; "
                          "Lemma 3 re-derived independently",
            },
            {
                "target": "A1",
                "method": "predict the winner on held-out seeds from the derived formula, then compare",
                "result": f"sign agreement {law['agreement']:.2f} over {len(law['rows'])} configurations",
            },
        ],
    }
    _write("D_mathematical_structure", out)
    return out


# ==========================================================================
# Campaign E — independent reproduction
# ==========================================================================


def campaign_e(engine: ResearchEngine) -> dict[str, Any]:
    """Reproduce the strongest recorded result in a fresh directory and process."""
    exps = [e for e in engine.state.get("experiments", []) if e["decision"] in ("VERIFIED", "EMPIRICAL_IMPROVEMENT")]
    if not exps:
        # bootstrap: a reproduction needs something recorded, so produce and verify
        # one candidate through the normal pipeline rather than fabricating a bundle
        engine.discover(None)
        engine.verify(None)
        exps = [e for e in engine.state.get("experiments", []) if e["decision"] in ("VERIFIED", "EMPIRICAL_IMPROVEMENT")]
    if not exps:
        out = {"campaign": "E", "ok": False, "reason": "no verified experiment could be recorded"}
        _write("E_independent_reproduction", out)
        return out
    target = exps[-1]
    bundle = engine.ledger.replay(target["experiment_id"])
    tmp = Path(tempfile.mkdtemp(prefix="tj-repro-"))
    try:
        shutil.copytree(HERE / "tj_evolve", tmp / "tj_evolve")
        shutil.copytree(HERE / "ledger", tmp / "ledger")
        script = f"""
import json, sys
sys.path.insert(0, {str(tmp)!r})
from tj_evolve import ledger as LED
from tj_evolve import domains as D
from tj_evolve import workloads as W
from tj_evolve.core import canonical_json, content_hash
from tj_evolve.engine import build_suites, suite_for_recorded, _tupleize
lg = LED.Ledger(__import__('pathlib').Path({str(tmp / 'ledger')!r}))
b = lg.replay({target['experiment_id']!r})
policy = _tupleize(b['candidate_representation']['canonical'])
suites = build_suites()
suite, suite_name = suite_for_recorded(b['raw_measurements'].get('score', {{}}), suites)
g = D.grade_policy(policy, suite)
print(canonical_json({{
  'bundle_hash': content_hash(b),
  'correct': g['ok'],
  'mean_examinations': g['mean_examinations'],
  'recorded': b['raw_measurements'].get('score', {{}}),
  'suite': suite_name,
  'manifest': W.manifest(suite, suite_name)['digest'],
}}))
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=str(tmp), timeout=600)
        child = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.returncode == 0 else {"error": proc.stderr[-2000:]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    recorded = bundle["raw_measurements"].get("score", {})
    same_bundle = child.get("bundle_hash") == content_hash(bundle)
    same_cost = abs(float(child.get("mean_examinations", -1)) - float(recorded.get("examinations", -2))) < 1e-9
    engine.state["last_reproduction"] = {
        "experiment_id": target["experiment_id"],
        "bundle_digest_matches": same_bundle,
        "cost_matches": same_cost,
        "scope": "clean directory + separate interpreter, same host",
    }
    engine._save()
    out = {
        "campaign": "E",
        "title": "independent reproduction from a clean directory and a separate process",
        "commit": _commit(),
        "ok": bool(child.get("correct") and same_bundle and same_cost),
        "experiment_id": target["experiment_id"],
        "recorded": recorded,
        "replayed": child,
        "bundle_digest_matches": same_bundle,
        "cost_matches": same_cost,
        "scope_statement": (
            "This is a clean directory and a separate interpreter on the same host. It is not a different "
            "machine and it is not a from-scratch clone; both would be required for a full independent "
            "reproduction and neither is available here."
        ),
    }
    _write("E_independent_reproduction", out)
    return out


# ==========================================================================
# Campaign F — infrastructure resilience
# ==========================================================================


def campaign_f(engine: ResearchEngine) -> dict[str, Any]:
    root = engine.root
    results: list[dict[str, Any]] = []
    if engine.ledger.count() == 0:
        # A resilience test needs real recorded evidence to corrupt, duplicate and
        # replay; without it "no data" would masquerade as "not detected".
        engine.discover(None)
        engine.verify(None)

    # 1. interrupted worker leaves a stale lease
    coord = O.Coordinator(root, profile="local-research")
    coord.acquire("discover")
    lease = coord.lease_dir / "discover.lease.json"
    body = json.loads(lease.read_text())
    body["at"] = time.time() - 5000
    lease.write_text(json.dumps(body))
    reclaimed = coord.reclaim_stale_leases(ttl=900)
    results.append({"scenario": "interrupted worker", "detected": "discover" in reclaimed, "reclaimed": reclaimed})

    # 2. corrupt artifact
    objs = sorted((root / "ledger" / "store" / "objects").rglob("*.json"))
    if objs:
        victim = objs[0]
        original = victim.read_text()
        victim.write_text(original.replace('"', "'", 1))
        audit = engine.ledger.audit()
        victim.write_text(original)
        results.append({"scenario": "corrupted artifact", "detected": not audit["ok"], "corrupt": audit["corrupt"][:2]})
    else:
        results.append({"scenario": "corrupted artifact", "detected": False, "reason": "no objects to corrupt"})

    # 3. duplicate job
    exps = engine.state.get("experiments", [])
    if exps:
        bundle = engine.ledger.replay(exps[-1]["experiment_id"])
        twice = engine.ledger.ingest(bundle)
        results.append({"scenario": "duplicate job", "detected": twice["outcome"] == "duplicate", "outcome": twice["outcome"]})
    else:
        results.append({"scenario": "duplicate job", "detected": False, "reason": "no experiment to replay"})

    # 4. stale / truncated checkpoint
    state_path = root / "state" / "engine_state.json"
    backup = state_path.read_text() if state_path.exists() else None
    if backup is not None:
        state_path.write_text('{"discovery": {"best":')  # truncated
        fresh = ResearchEngine(root, commit="recovery-probe", profile="ci-smoke")
        recovered = isinstance(fresh.state, dict)
        fresh.close()
        state_path.write_text(backup)
        results.append({"scenario": "stale checkpoint", "detected": recovered, "note": "truncated state degrades to empty, never crashes"})
    else:
        results.append({"scenario": "stale checkpoint", "detected": False, "reason": "no state file"})

    # 5. invalid proposal
    good, bad = P.seed_example_proposals()
    domains = ["top-k", "dependency-invalidation"]
    accepted = P.submit_proposal(good, domains)
    rejected = P.submit_proposal(bad, domains)
    results.append({"scenario": "invalid proposal", "detected": rejected["disposition"] == "rejected", "problems": rejected["problems"][:3],
                    "valid_accepted": accepted["disposition"] == "accepted"})

    # 6. misleading benchmark result (doctored measurement)
    faults = V.verifier_mutation_report()
    forged = next(r for r in faults["rows"] if r["fault"] == "forged-metadata")
    results.append({"scenario": "misleading benchmark result", "detected": forged["detected"], "mechanism": forged["mechanism"]})

    # 7. incorrect certificate
    cert_bad = next(r for r in faults["rows"] if r["fault"] == "incorrect-certificate")
    results.append({"scenario": "incorrect certificate", "detected": cert_bad["detected"]})

    # 8. exhausted budget
    tiny = O.Coordinator(root, profile="ci-smoke")
    tiny.ctx.compute["used_seconds"] = 1e9
    executed = tiny.cycle(engine.task_table())
    budget_refusals = [e for e in executed["skipped"] if e.get("reason") == "budget exhausted"]
    results.append({
        "scenario": "exhausted compute budget",
        "detected": bool(budget_refusals) and not executed["executed"],
        "skipped": sorted({e["reason"] for e in executed["skipped"]}),
        "note": "tasks outside the ci-smoke profile are skipped for a different reason and are counted as such",
    })

    # 9. emergency pause
    coord.pause("campaign F")
    paused = coord.cycle(engine.task_table())
    coord.resume()
    results.append({"scenario": "emergency pause", "detected": paused.get("paused") is True})

    out = {
        "campaign": "F",
        "title": "infrastructure resilience",
        "commit": _commit(),
        "ok": all(r["detected"] for r in results),
        "detected": sum(1 for r in results if r["detected"]),
        "scenarios": len(results),
        "results": results,
        "verifier_fault_injection": {"faults": faults["faults"], "caught": faults["caught"]},
    }
    _write("F_resilience", out)
    return out


# ==========================================================================
# Campaign G — autonomous operation
# ==========================================================================


def campaign_g(engine: ResearchEngine, cycles: int = 4) -> dict[str, Any]:
    """Run the coordinator over a *cold* state, then over the warm one.

    A warm state legitimately produces no new bundles, because the engine refuses
    to redo work it has already verified. So autonomy has to be demonstrated from
    a cold start, and deduplication has to be demonstrated on the warm one. Both
    runs are recorded here; the earlier version of this campaign only ran the warm
    case and therefore reported failure for the right reason but the wrong test.
    """
    commit, branch = _commit(), engine.branch
    tmp = Path(tempfile.mkdtemp(prefix="tj15-g-cold-"))
    for sub in ("state", "ledger", "reports", "knowledge", "intake", "evidence/campaign", "constitution"):
        (tmp / sub).mkdir(parents=True, exist_ok=True)
    if (engine.root / "knowledge").is_dir():
        shutil.copytree(engine.root / "knowledge", tmp / "knowledge", dirs_exist_ok=True)

    cold = ResearchEngine(tmp, commit=commit, branch=branch, profile="local-research")
    # Logical ticks are cheap, so the search budget per discovery is reduced to
    # exercise several cycles inside one command. Verification budgets are not
    # touched: a candidate found cheaply is still verified against every suite.
    for eng in (cold, engine):
        eng.max_programs, eng.discover_cases, eng.evolve_budget = 120, 80, 24

    def _run(eng: ResearchEngine, n: int) -> list[dict[str, Any]]:
        coord = O.Coordinator(engine.root, profile="local-research", commit=commit, branch=branch)
        table = eng.task_table()
        rows: list[dict[str, Any]] = []
        for _ in range(n):
            before = {e["experiment_id"] for e in eng.state.get("experiments", [])}
            res = coord.cycle(table)
            after = eng.state.get("experiments", [])
            rows.append(
                {
                    "tick": res["tick"],
                    "executed": [e["task"] for e in res["executed"]],
                    "task_outcomes": {
                        e["task"]: (e.get("result") or {}).get("skipped") or e.get("outcome")
                        for e in res["executed"]
                    },
                    "skipped": sorted(f"{e['task']}:{e['reason']}" for e in res["skipped"]),
                    "new_experiments": [e["experiment_id"] for e in after if e["experiment_id"] not in before],
                    "best_hash": (eng.state.get("discovery") or {}).get("best", {}).get("hash", "")[:12],
                    "state_keys": sorted(eng.state.keys()),
                    "used_seconds": round(res["compute"]["used_seconds"], 3),
                }
            )
        return rows

    cold_snaps = _run(cold, cycles)
    warm_snaps = _run(engine, 2)
    carried = sum(
        1
        for s in cold_snaps[1:]
        if {"discovery", "repair", "benchmark"} & set(s["state_keys"])
    )
    cold_new = [e for s in cold_snaps for e in s["new_experiments"]]
    warm_new = [e for s in warm_snaps for e in s["new_experiments"]]
    warm_skips = [t for s in warm_snaps for t in s["skipped"]]
    out = {
        "campaign": "G",
        "title": "autonomous scheduler cycles from a cold state, then deduplication on the warm one",
        "commit": commit,
        "ok": bool(cold_new) and carried >= max(1, cycles - 1) and not warm_new,
        "cold_state_root": str(tmp),
        "cycles": cycles,
        "cold_snapshots": cold_snaps,
        "warm_snapshots": warm_snaps,
        "cold_new_experiments": cold_new,
        "warm_new_experiments": warm_new,
        "warm_skips": warm_skips,
        "evidence_carry_over_cycles": carried,
        "note": (
            "Each cycle re-reads engine_state.json, so a later cycle starts from the earlier candidate, "
            "repair and benchmark results rather than repeating them. The warm run is expected to ingest "
            "nothing: the engine refuses duplicate work and says so with an explicit reason."
        ),
    }
    _write("G_autonomous_operation", out)
    shutil.rmtree(tmp, ignore_errors=True)
    return out


# ==========================================================================
# Entry point
# ==========================================================================


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", default="all", choices=["A", "B", "C", "D", "E", "F", "G", "all"])
    ap.add_argument("--root", default=str(HERE))
    ap.add_argument("--cycles", type=int, default=4)
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    for sub in ("state", "ledger", "reports", "knowledge", "intake", "evidence/campaign", "constitution"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    C.write_manifest()
    engine = ResearchEngine(root, commit=_commit(), profile="local-research")
    summary: dict[str, Any] = {}
    t0 = time.time()
    try:
        if args.campaign in ("A", "all"):
            summary["A"] = campaign_a()
        if args.campaign in ("B", "all"):
            summary["B"] = campaign_b(engine)
        if args.campaign in ("C", "all"):
            summary["C"] = campaign_c(engine)
        if args.campaign in ("D", "all"):
            summary["D"] = campaign_d()
        if args.campaign in ("E", "all"):
            summary["E"] = campaign_e(engine)
        if args.campaign in ("F", "all"):
            summary["F"] = campaign_f(engine)
        if args.campaign in ("G", "all"):
            summary["G"] = campaign_g(engine, cycles=args.cycles)
        engine.state["budget_seconds"] = 3600
        engine.state["used_seconds"] = round(time.time() - t0, 2)
        engine._save()
        engine.report(None)
    finally:
        engine.close()
    print(json.dumps({k: {"ok": v.get("ok"), "title": v.get("title")} for k, v in summary.items()}, indent=2))
    return 0 if all(v.get("ok") for v in summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
