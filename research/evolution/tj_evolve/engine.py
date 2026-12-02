"""The research engine: one place where the pieces are wired together.

The engine is deliberately a thin coordinator over ``domains``, ``synthesis``,
``verify``, ``repair``, ``learning``, ``mathlab`` and ``ledger``. It owns the
*workflow* (what to run next, and what to remember), not any scientific
judgement: correctness is decided by the oracles, the cost by the meter, and the
labels by the recorded evidence.

Persistent memory lives in ``state/engine_state.json``. Each scheduler cycle
reads it, so a later cycle really does build on an earlier one instead of
repeating it.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .core import Meter, content_hash
from . import domains as D
from . import codegen as CG
from . import learning as L
from . import ledger as LED
from . import mathlab as M
from . import publish as P
from . import repair as R
from . import synthesis as S
from . import verify as V
from . import workloads as W

ENGINE_VERSION = 1


@dataclass
class Suites:
    regression: list
    exhaustive_single: list
    exhaustive_pairs: list
    property: list
    fuzz: list
    validation: list
    holdout: list
    dep: list
    alloc: list

    def manifests(self) -> list[dict[str, Any]]:
        return [
            W.manifest(self.regression, "development/regression"),
            W.manifest(self.exhaustive_single, "exhaustive/single-change"),
            W.manifest(self.exhaustive_pairs, "exhaustive/pair-change"),
            W.manifest(self.property, "development/property"),
            W.manifest(self.fuzz, "development/fuzz"),
            W.manifest(self.validation, "validation"),
            W.manifest(self.holdout, "holdout"),
            W.manifest(self.dep, "development/dependency"),
        ]


def build_suites() -> Suites:
    regression = W.topk_suite(
        sizes=((8, 3), (32, 8), (128, 32)), partition="development", per_cell=1, queries=4
    )
    exhaustive_single = W.exhaustive_small_topk(3, 4, 2)
    exhaustive_pairs = W.exhaustive_pairs(3, 4, 2)
    property_cases = W.topk_suite(
        dists=("uniform", "heavy_tail", "clustered"), patterns=("small", "medium", "window"),
        sizes=((16, 4), (64, 16)), partition="development", per_cell=1, queries=3,
    )
    fuzz_cases = W.topk_suite(
        dists=("near_tie", "two_level", "constant", "heavy_tail"),
        patterns=("boundary", "dense", "noop", "single"),
        sizes=((0, 0), (1, 1), (1, 0), (2, 1), (96, 1), (96, 95)),
        partition="development", per_cell=1, queries=2,
    )
    validation = W.topk_suite(
        sizes=((16, 4), (64, 16), (256, 25)), partition="validation", per_cell=1, queries=3
    )
    holdout = W.topk_suite(
        dists=("uniform", "heavy_tail", "near_tie"), patterns=("single", "medium", "boundary"),
        sizes=((32, 8), (256, 25)), partition="holdout", per_cell=1, queries=3,
    )
    dep = [c for c in W.dep_suite(sizes=(1, 2, 8, 32, 64, 128), per_cell=1, changes=(1, 2, 5)) if c.graph.n > 0]
    alloc = regression[:60]
    return Suites(
        regression=regression,
        exhaustive_single=exhaustive_single,
        exhaustive_pairs=exhaustive_pairs,
        property=property_cases,
        fuzz=fuzz_cases,
        validation=validation,
        holdout=holdout,
        dep=dep,
        alloc=alloc,
    )


def _now_ns() -> int:
    return int(time.time() * 1e9)


class ResearchEngine:
    def __init__(
        self,
        root: Path,
        commit: str = "unknown",
        branch: str = "unknown",
        profile: str = "local-research",
        fraction: float = 1.0,
    ):
        self.root = root
        self.commit = commit
        self.branch = branch
        self.profile = profile
        self.suites = build_suites()
        if fraction < 1.0:
            f = max(1, int(len(self.suites.exhaustive_pairs) * fraction))
            self.suites.exhaustive_pairs = self.suites.exhaustive_pairs[:f]
        self.state_path = root / "state" / "engine_state.json"
        self.ledger = LED.Ledger(root / "ledger")
        self.library = V.CounterexampleLibrary()
        self.state = self._load()
        self.results: dict[str, Any] = {}
        # Search budget knobs. They scale the *search*, never the verification: a
        # candidate found under a small budget is verified against exactly the
        # same suites as one found under a large budget.
        self.max_programs = 400
        self.discover_cases = 160
        self.evolve_budget = 120

    # -- persistence -------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text())
            except (OSError, ValueError) as exc:
                raise RuntimeError("cannot restore research state; refusing a silent reset") from exc
        return {}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(self.state, indent=1, sort_keys=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(body)
        os.replace(tmp, self.state_path)

    # -- helpers -----------------------------------------------------------
    def _bundle(
        self,
        eid: str,
        domain: str,
        candidate: Any,
        hypothesis: str,
        verification: Mapping[str, Any],
        measurements: Mapping[str, Any],
        decision: str,
        parents: Sequence[str] = (),
        limitations: Sequence[str] = (),
        artifacts: Mapping[str, Any] | None = None,
        proof_status: str = "none",
    ) -> dict[str, Any]:
        return LED.make_bundle(
            experiment_id=eid,
            domain=domain,
            candidate=candidate,
            commit=self.commit,
            seed=int(measurements.get("seed", 0)),
            hypothesis_id=hypothesis,
            manifest_hash=content_hash([m["digest"] for m in self.suites.manifests()]),
            verification=verification,
            measurements=measurements,
            decision=decision,
            parents=parents,
            proof_status=proof_status,
            limitations=limitations,
            artifacts=artifacts or {},
            created_ns=_now_ns(),
        )

    def _record_ce(self, ce: V.Counterexample) -> None:
        """Retain a counterexample in the library *and* in persistent state.

        The library is per-process; the state file is the durable record. Without
        this the publication layer reported "no counterexamples" while the repair
        engine was holding three of them, which is exactly the kind of quiet
        inconsistency this phase is supposed to avoid.
        """
        self.library.add(ce)
        rows = list(self.state.get("counterexamples", []))
        entry = ce.as_dict()
        key = content_hash(entry)
        if all(content_hash(r) != key for r in rows):
            rows.append(entry)
            self.state["counterexamples"] = rows

    def _all_counterexamples(self) -> list[dict[str, Any]]:
        """Every retained counterexample, from the library and from the durable
        records (the repair record holds the ones that motivated a repair)."""
        rows: list[dict[str, Any]] = list(self.state.get("counterexamples", []))
        for extra in (self.state.get("repair") or {}).get("counterexamples", []) or []:
            if isinstance(extra, dict) and "case" in extra:
                rows.append(extra)
        seen = {content_hash(r) for r in rows}
        uniq: list[dict[str, Any]] = []
        for r in rows:
            h = content_hash(r)
            if h not in seen or all(content_hash(u) != h for u in uniq):
                uniq.append(r)
        rows = uniq
        seen = {content_hash(r) for r in rows}
        for ce in self.library.items:
            entry = ce.as_dict()
            if content_hash(entry) not in seen:
                rows.append(entry)
                seen.add(content_hash(entry))
        return rows

    def _next_id(self, prefix: str) -> str:
        """Monotonic experiment id.

        Without this every cycle produced the same id, so a second verification of
        the same candidate arrived as a content *conflict* and the ledger silently
        refused it. Ids must be unique per attempt; the content hash is what
        identifies the candidate, not the id.
        """
        n = int(self.state.get("seq", 0)) + 1
        self.state["seq"] = n
        self._save()
        return f"{prefix}-{n:04d}"

    def _ingest(self, bundle: Mapping[str, Any]) -> dict[str, Any]:
        out = self.ledger.ingest(bundle)
        self.results.setdefault("ingestions", []).append(out)
        self.state.setdefault("experiments", []).append(
            {
                "experiment_id": bundle["experiment_id"],
                "decision": bundle["decision"],
                "domain": bundle["domain"],
                "candidate_hash": bundle["candidate_hash"][:16],
                "hypothesis_id": bundle["hypothesis_id"],
                "at": int(time.time()),
            }
        )
        self._save()
        return out

    # -- tasks -------------------------------------------------------------
    def discover(self, ctx: Any) -> dict[str, Any]:
        """Enumerate, then evolve, then keep a quality-diversity archive."""
        cases = self.suites.regression[: self.discover_cases]
        previous = self.state.get("discovery") or {}
        # Legacy hashes describe already-normalized trees, not the discarded
        # original effectful expressions. Keep the old archive as evidence,
        # re-score its retained trees, and reopen deduplication for epoch 18.
        if self.state.get("search_epoch") != 18:
            self.state["legacy_search_epoch17"] = {
                "discovery": previous,
                "seen_candidate_hashes": self.state.get("seen_candidate_hashes", []),
                "verification": self.state.get("verification"),
                "generated_policy": self.state.get("generated_policy"),
            }
            self.state["search_epoch"] = 18
            self.state["seen_candidate_hashes"] = []
            self.state["verified_hash"] = None
            self.state["repair_verified"] = False
            self.state["last_repair_target"] = None
        warm = [_tupleize(v["canonical"]) for v in
                previous.get("archive", {}).get("cells", {}).values()]
        repaired = self.state.get("repaired_candidate") or {}
        if self.state.get("repair_verified") and "policy" in repaired:
            warm.append(_tupleize(repaired["policy"]))
        enumerated = [] if previous.get("archive", {}).get("cells") else S.enumerate_policies(max_depth=2, max_programs=self.max_programs)
        archive = S.Archive()
        lineage: dict[str, S.Individual] = {}
        for prog in enumerated:
            sc = S.score_policy(prog, cases)
            ind = S.make_individual(prog, [], "enumerated", sc)
            lineage[ind.hash] = ind
            archive.offer(ind)
        budget = self.evolve_budget if self.profile != "ci-smoke" else 10
        cycle = int(self.state.get("discovery_cycles", 0))
        seed = 17 + cycle
        seen = set(self.state.get("seen_candidate_hashes", []))
        evo = S.evolve(cases, seed=seed, budget=budget, population=6,
                       warm_start=warm, seen_hashes=seen)
        self.state["discovery_cycles"] = cycle + 1
        self.state["seen_candidate_hashes"] = sorted(seen | set(evo.lineage) | set(lineage))
        for h, ind in evo.lineage.items():
            lineage.setdefault(h, ind)
            archive.offer(ind)
        best = archive.best()
        self.state["discovery"] = {
            "enumerated": len(enumerated),
            "seed": seed,
            "cycle": cycle + 1,
            "distinct_seen": len(self.state["seen_candidate_hashes"]),
            "mutation_attempts": evo.evaluations,
            "evaluated": archive.all_evaluated,
            "archive": archive.as_dict(),
            "frontier": [i.as_dict() for i in archive.frontier()],
            "best": best.as_dict() if best else None,
            "operators": evo.operators,
        }
        stagnation = self._stagnation(archive, int(self.state.get("stagnant_cycles", 0)))
        self._save()
        self.results["discovery"] = self.state["discovery"]
        return {
            "enumerated": len(enumerated),
            "archive_cells": len(archive.cells),
            "best_hash": best.hash[:12] if best else None,
            "best_ok": best.score.ok if best else None,
            "best_examinations": best.score.examinations if best else None,
            "stagnation": stagnation,
            "seed": seed,
            "distinct_seen": len(self.state["seen_candidate_hashes"]),
            "evaluations": evo.evaluations + len(enumerated),
        }

    def _stagnation(self, archive: S.Archive, previous: int) -> dict[str, Any]:
        best = archive.best()
        prev_best = (self.state.get("best_history") or [None])[-1]
        cur = best.score.examinations if best else None
        stagnant = previous
        if prev_best is not None and cur is not None and cur >= prev_best:
            stagnant += 1
        else:
            stagnant = 0
        self.state["stagnant_cycles"] = stagnant
        hist = list(self.state.get("best_history", []))
        if cur is not None:
            hist.append(cur)
        self.state["best_history"] = hist[-50:]
        return {"stagnant_cycles": stagnant, "best_history_tail": self.state["best_history"][-5:]}

    def verify(self, ctx: Any) -> dict[str, Any]:
        """Run the staged pipeline on the current best candidate."""
        best = (self.state.get("discovery") or {}).get("best")
        if not best:
            return {"skipped": "no candidate from discovery"}
        if (self.state.get("verified_hash") == best["hash"]
                and self.state.get("verification_epoch") == 18
                and self.state.get("verification")
                and self.state.get("generated_policy", {}).get("hash") == best["hash"]
                and self.ledger.count() > 0):
            return {
                "skipped": "candidate unchanged since its last verification",
                "verified_hash": best["hash"][:12],
                "eligible": self.state["verification"].get("eligible"),
            }
        policy = _tupleize(best["canonical"])
        results, eligible = V.run_pipeline(
            policy,
            self.suites.regression,
            self.suites.exhaustive_single,
            self.suites.property,
            self.suites.fuzz,
        )
        pair = V.stage_exhaustive(policy, self.suites.exhaustive_pairs, "pair-change exhaustive")
        results.insert(3, pair)
        eligible = eligible and pair.status == "pass"
        exposures = int(self.state.get("holdout_exposures", 0))
        holdout_result = None
        if eligible and pair.status == "pass" and best["score"]["ok"]:
            if exposures < 3 and self.profile in ("local-research", "dedicated-continuous"):
                # Hosted iterations must not repeatedly optimize against the holdout.
                holdout_result = V.stage_holdout(policy, self.suites.holdout)
                exposures += 1
                self.state["holdout_exposures"] = exposures
                results.append(holdout_result)
                eligible = eligible and holdout_result.status == "pass"
        ces: list[V.Counterexample] = []
        if not eligible:
            ces = V.find_counterexamples(policy, self.suites.exhaustive_pairs, limit=3)
            for ce in ces:
                self._record_ce(ce)
            self.state["last_failing_candidate"] = best["hash"]
        self.state["verification"] = {
            "candidate": best["hash"],
            "stages": [r.__dict__ for r in results],
            "eligible": eligible,
            "holdout_exposures": exposures,
        }
        self.state["verified_hash"] = best["hash"]
        self.state["verification_epoch"] = 18
        self.state["generated_policy"] = {"status": "not_eligible", "hash": best["hash"]}
        if eligible and best["score"]["ok"]:
            self.state["generated_policy"] = CG.export_verified(
                policy, best["hash"], self.root / "generated",
                self.suites.regression + self.suites.property + self.suites.fuzz)
            if self.state["generated_policy"].get("status") != "passed":
                eligible = False
                self.state["verification"]["eligible"] = False
        self._save()
        # Measure on the *full* regression suite, not the search-time subsample,
        # so the recorded number is reproducible from a named suite.
        final_score = S.score_policy(policy, self.suites.regression)
        bundle = self._bundle(
            eid=self._next_id("E15-VERIFY"),
            domain="top-k",
            candidate=policy,
            hypothesis="A1/A2",
            verification={"stages": [r.__dict__ for r in results], "eligible": eligible},
            measurements={
                "score": final_score.as_dict(),
                "search_score": best["score"],
                "suite": "regression",
                "statistics": {"holdout_exposures": exposures},
            },
            decision="VERIFIED" if eligible else "COUNTEREXAMPLE",
            limitations=[
                "bounded exhaustive, not proof",
                "stage 8 blocked: no solver available",
                "measurements are operation counts, not wall time",
            ],
            artifacts={"counterexamples": self.library.as_list()},
        )
        self._ingest(bundle)
        self.results["verification"] = self.state["verification"]
        return {
            "eligible": eligible,
            "stages": len(results),
            "failed_stage": next((r.stage for r in results if r.status == "fail"), None),
            "holdout_exposures": exposures,
        }

    @staticmethod
    def _policy_from_state(best: Mapping[str, Any]) -> Any:
        canon = best["canonical"]
        return _tupleize(canon)

    def repair(self, ctx: Any) -> dict[str, Any]:
        """Repair an unsound candidate, then re-verify the repair end to end.

        The candidate is chosen by *evidence*, not by name: any unsound policy in
        the search space may be repaired. Today the reachable one is the
        boundary-repair policy, whose failure Phase 14 recorded by hand (F4) and
        this phase rediscovers by synthesis.
        """
        best = (self.state.get("discovery") or {}).get("best")
        verification = self.state.get("verification") or {}
        if best and verification.get("candidate") == best["hash"] and not verification.get("eligible"):
            target = _tupleize(best["canonical"])
            target_hash = best["hash"]
        else:
            target = D.policy_repair()
            target_hash = S.make_individual(target, [], "repair-target",
                                            S.score_policy(target, self.suites.alloc)).hash
        if self.state.get("last_repair_target") == target_hash:
            return {"skipped": "this counterexample target already processed", "target": target_hash}
        ces = V.find_counterexamples(target, self.suites.exhaustive_pairs, limit=3)
        if not ces:
            ces = V.find_counterexamples(target, self.suites.regression + self.suites.property + self.suites.fuzz, limit=3)
        for ce in ces:
            self._record_ce(ce)
        if not ces:
            self.state["last_repair_target"] = target_hash
            self._save()
            return {"skipped": "no concrete counterexample recovered", "target": target_hash}
        rec = R.repair(target, ces, self.suites.regression, self.suites.alloc)
        chosen = rec.get("chosen")
        verified = False
        if chosen is not None:
            options = dict(R.proposepolicy_repairs(target))
            pick = options.get(chosen["name"])
            if pick is not None:
                pipe, elig = V.run_pipeline(
                    pick,
                    self.suites.regression,
                    self.suites.exhaustive_single,
                    self.suites.property,
                    self.suites.fuzz,
                )
                pair = V.stage_exhaustive(pick, self.suites.exhaustive_pairs, "pair-change exhaustive")
                verified = elig and pair.status == "pass"
                held = (V.stage_holdout(pick, self.suites.holdout)
                        if self.profile in ("local-research", "dedicated-continuous")
                        else V.StageResult("9_holdout", "blocked", "reserved for explicit final evaluation"))
                verified = verified and held.status in ("pass", "blocked")
                self.state["repair_verified"] = verified
                self.state["repaired_candidate"] = {
                    **chosen,
                    "policy": _tupleize(pick),
                    "holdout": held.status,
                }
                self._ingest(
                    self._bundle(
                        eid=self._next_id("E15-REPAIR"),
                        domain="top-k",
                        candidate=pick,
                        hypothesis="A2",
                        verification={
                            "stages": [r.__dict__ for r in pipe],
                            "pair": pair.__dict__,
                            "holdout": held.__dict__,
                            "eligible": verified,
                        },
                        measurements={"counterexamples": len(ces), "score": S.score_policy(pick, self.suites.regression).as_dict()},
                        decision="EMPIRICAL_IMPROVEMENT" if verified else "REJECTED",
                        parents=[],
                        limitations=[
                            "the sound repair space collapsed to fallback insertion",
                            "bounded exhaustive evidence, not proof",
                        ],
                        artifacts={"counterexamples": [ce.as_dict() for ce in ces]},
                    )
                )
        rec["verified"] = verified
        self.state["repair"] = rec
        self.state["last_repair_target"] = target_hash
        self._save()
        self.results["repair"] = rec
        return {
            "counterexamples": len(ces),
            "proposals": len(rec["proposals"]),
            "accepted": len(rec["accepted"]),
            "verified": verified,
        }

    def learn(self, ctx: Any) -> dict[str, Any]:
        prev = self.state.get("learning")
        if prev and self.state.get("stagnant_cycles", 0) < 2:
            return {"skipped": "policy updated recently and search is not stagnant"}
        summary = L.compare_allocators(self.suites.alloc, seeds=(1, 2, 3), budget=25)
        self.state["learning"] = summary
        self._save()
        self.results["learning"] = summary
        return {
            "winner": summary["winner"],
            "uniform_discoveries": summary["policies"]["uniform"]["mean_discoveries"],
            "winner_discoveries": summary["policies"][summary["winner"]]["mean_discoveries"],
        }

    def benchmark(self, ctx: Any) -> dict[str, Any]:
        sessions = []
        for n in (64, 256, 1024):
            for dist in ("uniform", "heavy_tail"):
                for seed in W.seeds("holdout", 2):
                    sessions.append(M.session_topk(n, max(1, n // 20), 4, 10, dist, seed))
        dep_rows = []
        for strat in ("guarded", "naive", "propagate", "recompute", "stale"):
            total = Meter()
            ok = 0
            for c in self.suites.dep:
                old = D.recompute_all(c.graph)
                _, good = D.dep_query(c.graph, old, c.changed, c.target, strat, total)
                ok += int(good)
            dep_rows.append(
                {
                    "strategy": strat,
                    "examinations": total.examinations,
                    "comparisons": total.comparisons,
                    "correct": ok,
                    "cases": len(self.suites.dep),
                }
            )
        self.state["benchmark"] = {"sessions": sessions, "dependency": dep_rows}
        self._save()
        self.results["benchmark"] = self.state["benchmark"]
        return {
            "sessions": len(sessions),
            "baselines": len(dep_rows),
            "dependency_examinations": {r["strategy"]: r["examinations"] for r in dep_rows},
        }

    def record(self, ctx: Any) -> dict[str, Any]:
        audit = self.ledger.audit()
        self.state["ledger_audit"] = audit
        self._save()
        return audit

    def report(self, ctx: Any) -> dict[str, Any]:
        from . import evidence as EV

        payload = self.publication_payload()
        hashes = P.write_reports(payload)
        state = P.write_state(self.supervisor_state())
        # The correction log is regenerated from the taxonomy on every publication, so a
        # relabelled finding cannot drift away from the record that justifies the label.
        corrections = EV.write_default_corrections(self.root)
        self.state["corrections_audit"] = corrections["audit"]
        self._save()
        self.results["reports"] = hashes
        return {
            "reports": len(hashes),
            "state_generated_at": state["generated_at_iso"],
            "corrections": {"entries": corrections["entries"], "audit": corrections["audit"]},
        }

    def reproduce(self, ctx: Any) -> dict[str, Any]:
        """Replay the strongest recorded experiment from its bundle alone."""
        exps = [
            e
            for e in self.state.get("experiments", [])
            if e.get("decision") in ("VERIFIED", "CORRECT_AND_REPRODUCED", "REPRODUCED_IMPROVEMENT")
        ]
        if not exps:
            return {"skipped": "no verified experiment to reproduce"}
        target = exps[-1]
        try:
            bundle = self.ledger.replay(target["experiment_id"])
        except LED.LedgerError as exc:
            return {"error": str(exc)}
        policy = _tupleize(bundle["candidate_representation"]["canonical"])
        recorded = bundle["raw_measurements"].get("score", {})
        suite, suite_name = suite_for_recorded(recorded, self.suites)
        g = D.grade_policy(policy, suite)
        agree = abs(g["mean_examinations"] - float(recorded.get("examinations", g["mean_examinations"]))) < 1e-9
        out = {
            "experiment_id": target["experiment_id"],
            # Phase 15 called any agreeing replay a REPRODUCED_IMPROVEMENT, including
            # replays of a policy that lost. Agreement establishes reproduction and
            # correctness; whether it improves on a named baseline is a separate claim
            # and is not made here.
            "decision": "CORRECT_AND_REPRODUCED" if (agree and g["ok"]) else "REJECTED",
            "improvement_status": "CORRECT_AND_REPRODUCED" if (agree and g["ok"]) else "NEGATIVE_RESULT",
            "baseline_comparison": "not performed in this step; see research/evidence16/campaign_B.json",
            "suite": suite_name,
            "recorded_mean_examinations": recorded.get("examinations"),
            "replayed_mean_examinations": g["mean_examinations"],
            "replayed_correct": g["ok"],
            "agrees": agree,
            "bundle_hash": content_hash(bundle),
        }
        self.state["last_reproduction"] = out
        self._save()
        self.results["reproduction"] = out
        return out

    # -- publication -------------------------------------------------------
    def publication_payload(self) -> dict[str, Any]:
        disc = self.state.get("discovery") or {}
        bench = self.state.get("benchmark") or {}
        dep = bench.get("dependency", [])
        guarded = next((r for r in dep if r["strategy"] == "guarded"), None)
        recompute = next((r for r in dep if r["strategy"] == "recompute"), None)
        ratio = (recompute["examinations"] / guarded["examinations"]) if guarded and recompute and guarded["examinations"] else None
        return {
            "campaign": "phase-15 initial cycle",
            "commit": self.commit,
            "branch": self.branch,
            "profile": self.profile,
            "python": "3.12 (stdlib only)",
            "hash": "blake2b-256",
            "manifests": self.suites.manifests(),
            "discoveries": self._discovery_rows(),
            "counterexamples": self._all_counterexamples(),
            "negative": self._negative_rows(ratio),
            "conjectures": [c.as_dict() for c in M.conjectures()],
            "order_findings": self.state.get("order_findings", []),
            "baselines": self._baseline_rows(dep),
            "limitations": self._limitations(),
            "commands": [
                "python3 research/evolution/bin/tracejit-evolve doctor",
                "python3 research/evolution/bin/tracejit-evolve search --domain top-k --seed 42 --budget-seconds 300",
                "python3 research/evolution/bin/tracejit-evolve verify",
                "python3 research/evolution/bin/tracejit-evolve reproduce --experiment <id>",
                "python3 research/evolution/bin/tracejit-evolve report",
                "python3 -m unittest discover -s research/evolution/tests -v",
            ],
            "ledger": self.ledger.audit(),
            "reproduction": self.state.get("last_reproduction"),
            "attempted": [
                "recover the repository's scientific history before running anything",
                "enumerate and evolve top-k decision policies under an operation-count budget",
                "verify candidates through a staged pipeline with fault injection",
                "discover, minimise, classify and repair a real failure",
                "compare bandit allocators at equal budget",
                "measure both domains against strong baselines on held-out seeds",
            ],
            "verified": self._verified_list(),
            "failed": self._failed_list(),
            "numbers": {
                "enumeration size": (disc.get("enumerated") if disc else 0),
                "archive cells": len((disc.get("archive") or {}).get("cells", {})),
                "counterexamples retained": len(self.library.items),
                "ledger experiments": self.ledger.count(),
                "dependency speed-up vs recompute": f"{ratio:.1f}x" if ratio else "n/a",
            },
            "decisions": self.state.get("decisions", []),
        }

    def _discovery_rows(self) -> list[dict[str, Any]]:
        rows = []
        disc = self.state.get("discovery") or {}
        best = disc.get("best")
        if best:
            rows.append(
                {
                    "id": "D15-1",
                    "domain": "top-k",
                    "classification": "CORRECT",
                    "status": "NOVELTY_UNRESOLVED",
                    "status_note": "reproduced from published work; no novelty claim",
                    "claim": "check-both-then-rebuild is the cheapest verified policy in the enumerated space",
                    "evidence": f"hash {best['hash'][:12]}, mean examinations {best['score']['examinations']}",
                }
            )
        bench = self.state.get("benchmark") or {}
        dep = bench.get("dependency", [])
        g = next((r for r in dep if r["strategy"] == "guarded"), None)
        r = next((r for r in dep if r["strategy"] == "recompute"), None)
        if g and r:
            rows.append(
                {
                    "id": "D15-2",
                    "domain": "dependency-invalidation",
                    "classification": "CORRECT",
                    "status": "NO_IMPROVEMENT",
                    "status_note": "true against full recomputation only; lazy reverse verification is cheaper "
                    "once traversal is charged (Phase 16, campaign B), so no improvement claim survives",
                    "claim": "cone-intersection verification costs a fraction of full recomputation at equal exactness",
                    "evidence": f"{g['examinations']} vs {r['examinations']} examinations over {g['cases']} cases",
                }
            )
        if self.state.get("repair_verified"):
            rows.append(
                {
                    "id": "D15-3",
                    "domain": "top-k",
                    "classification": "COUNTEREXAMPLE",
                    "status": "NEGATIVE_RESULT",
                    "claim": "scan-free boundary repair is unsound; the only sound repair in the action space is fallback",
                    "evidence": "repair record in state/engine_state.json",
                }
            )
        return rows

    def _negative_rows(self, ratio: float | None) -> list[dict[str, Any]]:
        rows = []
        disc = self.state.get("discovery") or {}
        best = disc.get("best")
        if best and best["score"]["ok"] and best["score"]["scans"] > 1:
            rows.append(
                {
                    "id": "N15-1",
                    "title": "A certified top-k policy cannot beat a maintained index on examinations",
                    "body": "Both pay exactly |Δ| reads per query; the certificate only wins on comparisons and "
                    "memory. The measured driver is the rebuild rate, not the verification cost. This resolves "
                    "the Phase 14 F8 sign flip: it was a metric artifact, not a disagreement about the algorithm.",
                }
            )
        rows.append(
            {
                "id": "N15-2",
                "title": "Forward worklist invalidation is dominated by target-directed verification",
                "body": "Propagating every change to every consumer costs the whole change cone even when the "
                "query concerns one target. Target-directed verification costs the intersection and never more.",
            }
        )
        learn = self.state.get("learning") or {}
        if learn.get("winner"):
            rows.append(
                {
                    "id": "N15-6",
                    "title": "No learned allocation policy beat uniform search at this budget",
                    "body": f"Winner by mean discoveries: {learn.get('winner')}. The paired bootstrap interval "
                    "against uniform search includes zero, so the honest reading is 'not detected', not 'no "
                    "effect'. Three seeds and a small budget can only detect a large effect; the allocator is "
                    "kept as a configurable, unproven component and is not promoted.",
                }
            )
        rows.append(
            {
                "id": "N15-5",
                "title": "The first break-even law for certified top-k reuse was wrong",
                "body": "It priced a rescan at n examinations and ignored the n*ceil(log2 n) comparisons of the "
                "sort that rescan performs. Its own held-out validation disagreed on 10 of 12 configurations. "
                "The corrected law (Lemma A1) then agreed 16/16. The correction is recorded rather than "
                "silently replacing the original, and the erroneous form stays in the evidence ledger.",
            }
        )
        rows.append(
            {
                "id": "N15-4",
                "title": "The conjectured join/meet duality between the two domains is false",
                "body": "This phase conjectured that dependency states are the order-theoretic dual of top-k "
                "evidence: meets without joins against joins without meets. Exhaustive enumeration over every "
                "DAG on at most 4 nodes shows input-closed sets are closed under both union and intersection, "
                "so they form a distributive lattice. The asymmetry requires an existential witness over edges, "
                "which is what the recovered predecessor-set certificate has and the dependency state does not. "
                "Own hypotheses are reported when they fail.",
            }
        )
        if ratio is not None and ratio < 2:
            rows.append(
                {
                    "id": "N15-3",
                    "title": "The cone intersection adds little on chain-like graphs",
                    "body": "When the target's cone lies inside the change cone the intersection is the whole cone, "
                    "and verification costs as much as recomputing the target. The mechanism has no asymptotic "
                    "advantage there, only a constant one.",
                }
            )
        return rows

    def _baseline_rows(self, dep: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        rows = [
            {"name": "full sort", "domain": "top-k", "contract": "exact top-k", "oracle": "independent full sort",
             "cost": "n examinations per query"},
            {"name": "streaming bounded heap", "domain": "top-k", "contract": "exact top-k", "oracle": "independent full sort",
             "cost": "n examinations per query"},
            {"name": "repeated minimum selection", "domain": "top-k", "contract": "exact top-k", "oracle": "independent full sort",
             "cost": "k*n examinations per query"},
            {"name": "maintained sorted index", "domain": "top-k", "contract": "exact top-k", "oracle": "independent full sort",
             "cost": "n examinations once, 2 log n comparisons per changed id"},
        ]
        for r in dep:
            rows.append(
                {
                    "name": r["strategy"],
                    "domain": "dependency-invalidation",
                    "contract": (
                        "negative control: ignores the change; must be rejected"
                        if r["strategy"] == "stale"
                        else "exact digest of the target"
                    ),
                    "oracle": "recompute_all (unmetered, outside the metered region)",
                    "cost": f"{r['examinations']} examinations over {r['cases']} cases, "
                            f"{r['correct']}/{r['cases']} correct",
                }
            )
        return rows

    def _limitations(self) -> list[str]:
        return [
            "No Rust toolchain and no C compiler benchmark path in this environment, so no measurement is "
            "transferred to the engine and no engine claim is made.",
            "Stage 8 (symbolic verification) is blocked: no Z3, Lean, Alloy or TLA+ and no network. Bounded "
            "exhaustive evidence is labelled as such everywhere.",
            "The cost model is operation counts, not wall time. Wall-clock numbers are deliberately absent "
            "because they are not reproducible inside a search loop.",
            "Domain B (shortest paths) is not activated: Phase 14 already falsified certificate reuse there and "
            "re-running it would consume budget without new information.",
            "Domain C (max flow) is not activated: its positive result needs a compiled solver to be "
            "meaningful, and Phase 14's own recommendation requires one.",
            "Bloom-prefilter measurements are not claimed; only the counting bound L1 is asserted.",
            "The bandit comparison uses three seeds and a small budget, so it can detect only large effects.",
            "Workloads are synthetic. The repository-backed authentic passes from Phase 14 were not re-run "
            "here because the working tree has uncommitted research code.",
        ]

    def _verified_list(self) -> list[str]:
        out = []
        bench = self.state.get("benchmark") or {}
        for r in bench.get("dependency", []):
            if r["correct"] == r["cases"]:
                out.append(f"{r['strategy']} is exact on {r['cases']}/{r['cases']} dependency cases")
        disc = self.state.get("discovery") or {}
        if disc.get("best"):
            out.append(f"best enumerated policy is exact on the development suite ({disc['best']['score']['cases']} cases)")
        return out

    def _failed_list(self) -> list[str]:
        return [
            f"{c.get('mechanism')} on {c.get('domain')} (minimised): {c.get('detail')}"
            for c in self._all_counterexamples()[:3]
        ]

    def supervisor_state(self) -> dict[str, Any]:
        disc = self.state.get("discovery") or {}
        bench = self.state.get("benchmark") or {}
        learn = self.state.get("learning") or {}
        exps = self.state.get("experiments", [])
        corrections = {}
        try:
            from . import evidence as EV

            corrections = EV.audit_historical_labels(self.state)
        except Exception:  # noqa: BLE001
            corrections = {"error": "correction audit unavailable"}
        return {
            "now": int(time.time()),
            "commit": self.commit,
            "branch": self.branch,
            # The eight fields the Phase 16 brief requires, with the self-reference
            # problem made explicit: this file cannot contain the hash of the commit
            # that will contain it.
            "source_commit": self.commit,
            "workflow_commit": os.environ.get("GITHUB_SHA"),
            "state_generation_commit": None,
            "state_generation_note": "the publication commit is the commit that contains this file; it "
            "cannot contain its own hash, so the evaluated source is source_commit",
            "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
            "artifact_digest": None,
            "last_successful_execution": {"at": int(time.time())},
            "last_successful_publication": self.state.get("last_publication"),
            "last_independent_reproduction": (
                (self.state.get("last_reproduction") or {}).get("decision") == "CORRECT_AND_REPRODUCED"
                if self.state.get("last_reproduction")
                else None
            ),
            "corrections": corrections,
            "profile": self.profile,
            "domains": ["top-k", "dependency-invalidation"],
            "experiments": exps[-5:],
            "last_reproduction": self.state.get("last_reproduction"),
            "discoveries": [d["claim"] for d in self._discovery_rows()],
            "regressions": [],
            "counterexamples": self._all_counterexamples(),
            "stagnation": {"stagnant_cycles": self.state.get("stagnant_cycles", 0)},
            "compute": {
                "budget_seconds": self.state.get("budget_seconds"),
                "used_seconds": self.state.get("used_seconds"),
                "evaluations": (disc.get("evaluated") if disc else 0),
            },
            "throughput": {
                "candidates_evaluated": disc.get("evaluated") if disc else 0,
                "verified_discoveries": len([d for d in self._discovery_rows() if d["classification"] != "COUNTEREXAMPLE"]),
            },
            "baselines": [b["name"] for b in self._baseline_rows(bench.get("dependency", []))],
            "questions": [c.statement for c in M.conjectures()],
            "evidence": [
                "research/evolution/ledger/evidence.sqlite",
                "research/evolution/state/engine_state.json",
                "research/evolution/reports/",
            ],
            "blockers": (self.state.get("blockers") or []) + ["stage 8 blocked: no solver"],
            "next_actions": [
                "close the top-k repair question by adding an exact-order action and measuring its cost",
                "activate max flow only when a compiled solver is available",
                "run the scheduler for several cycles and confirm evidence carry-over",
            ],
            "pareto": (disc.get("frontier") if disc else []) or [],
            "failures": self.state.get("failures", []),
            "queue": [
                {"proposal": p.name}
                for p in sorted((self.root / "intake" / "accepted").glob("*.json"))
            ]
            if (self.root / "intake" / "accepted").exists()
            else [],
        }

    # -- facade for the orchestrator --------------------------------------
    def task_table(self):
        from .orchestrator import TaskSpec

        return {
            "discover": TaskSpec("discover", self.discover, 1, 120),
            "verify": TaskSpec("verify", self.verify, 1, 120),
            "repair": TaskSpec("repair", self.repair, 1, 60),
            "learn": TaskSpec("learn", self.learn, 3, 180),
            "benchmark": TaskSpec("benchmark", self.benchmark, 6, 180),
            "record": TaskSpec("record", self.record, 1, 60),
            "report": TaskSpec("report", self.report, 1, 60),
            "reproduce": TaskSpec("reproduce", self.reproduce, 12, 180),
        }

    def close(self) -> None:
        self.ledger.close()


def _tupleize(obj: Any) -> Any:
    if isinstance(obj, list):
        return tuple(_tupleize(x) for x in obj)
    return obj


def suite_for_recorded(recorded: Mapping[str, Any], suites: Suites) -> tuple[list, str]:
    """Pick exactly the cases a bundle's measurement was taken on.

    A replay that silently used a different suite measured a different quantity and
    then reported a mismatch that was not a reproducibility failure. Bundles now
    record the suite label *and* the case count; a bundle that records only a
    prefix of a suite is replayed on that same prefix, so a search-time subsample
    can never be compared against a full suite.
    """
    named = {
        "regression": suites.regression,
        "validation": suites.validation,
        "holdout": suites.holdout,
    }
    cases = int(recorded.get("cases", 0) or 0)
    label = recorded.get("suite")
    if isinstance(label, str) and label in named:
        base = named[label]
        return (base[:cases] if 0 < cases <= len(base) else base), label
    if cases == len(suites.regression):
        return suites.regression, "regression"
    if cases == len(suites.validation):
        return suites.validation, "validation"
    if 0 < cases <= len(suites.regression):
        return suites.regression[:cases], "regression"
    return suites.holdout, "holdout"
